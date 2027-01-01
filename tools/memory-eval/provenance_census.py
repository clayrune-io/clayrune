"""Provenance census: how much of a memory vault is a volatile claim (MC-916 U0).

`docs/MEMORY_PROVENANCE_SPEC.md` labels a memory statement that asserts a
present state of the system ("abc123 is local only", "scribe_enabled=true",
"the server needs a restart") because it can stop being true without anyone
editing the note. Before anything is labelled, this tool answers two
questions the spec leaves to measurement (section 15, row U0):

  * how many units and sentences of each corpus the classifier flags, by
    claim class (section 1.3's table, recounted with a real lexicon);
  * whether the classifier is precise enough to put a label on what it flags:
    a seeded sample of flagged sentences is written as a grading sheet, a
    person fills it in, and `--score` reports precision against the gate.

It also prints section 10's listing: the volatile lines of the curated
`MEMORY.md` index, which no read-time renderer can reach.

    python tools/memory-eval/provenance_census.py                 # the census table
    python tools/memory-eval/provenance_census.py --index         # curated-index listing
    python tools/memory-eval/provenance_census.py --sample 50 --seed 916 \
        --unflagged 30 --sheet <path>                             # draw a grading sheet
    python tools/memory-eval/provenance_census.py --score <path>  # precision from a filled sheet

READ-ONLY. Nothing is written into the memory directory, and an output path
inside it is refused. No model is called. A grading sheet, a JSON report and
the index listing quote the operator's memory: keep them out of any commit
(the default output directory, `data/memory-eval/`, is gitignored).

The classifier is `mc/memory_claims.py` (U1): this tool imports it and holds
no rule of its own. That module's hash is stamped on every sheet, so a
precision figure names the exact classifier it was measured on.

Never imports `server` (see _harness.py).
"""
import argparse
import ast
import hashlib
import json
import random
import re
import sys
from pathlib import Path
from typing import Iterable, List, NamedTuple, Optional, Sequence

# The classifier is `mc/memory_claims.py` (U1): one copy of the lexicon, the
# one the server will run. This file reads the vault, counts, draws and scores.
_REPO = Path(__file__).resolve().parent.parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from mc import memory_claims  # noqa: E402
from mc.memory_claims import (  # noqa: E402,F401  (re-exported: the tests and sheets use these names)
    CLASSES, Rule, classify, config_rules, primary_class, split_sentences)


GRADING_RULE = ('A flagged sentence is correct if it asserts a present state of '
                'this system that could have changed since.')
GATE = 0.9
CLASS_FLOOR = 5          # sample at least this many claims of each class
CONTEXT_CAP = 1500       # characters of unit context on a grading sheet

INDEX_FILE = 'MEMORY.md'
ARCHIVE_FILE = 'MEMORY_ARCHIVE.md'
SESSION_LOG_FILE = 'SESSION_LOG.md'
CORPORA = ('archive', 'session_log', 'index', 'topic', 'mint', 'position')
CORPUS_LABEL = {
    'archive': '`MEMORY_ARCHIVE.md` entries',
    'session_log': '`SESSION_LOG.md` entries',
    'index': '`MEMORY.md` index bullets',
    'topic': 'topic notes (non-mint, non-position)',
    'mint': '`mint_*` notes',
    'position': '`position_*` notes',
}


def lexicon_hash() -> str:
    """sha256 of the classifier module, rules and sentence splitter both, so a
    sheet names what it measured. Read as text: the same commit hashes the
    same under either line ending."""
    src = Path(memory_claims.__file__).read_text(encoding='utf-8')
    return hashlib.sha256(src.encode('utf-8')).hexdigest()[:16]


# ── config-key registry, read from source without importing it ──────────────

def _string_constants(nodes) -> List[str]:
    return [n.value for n in nodes
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def config_keys_from_source(repo_root: Path) -> List[str]:
    """Config keys the server knows: the editable-key set plus the defaults
    dict. Parsed, not imported, so no blueprint or `server` is loaded. A
    missing or unparsable file contributes nothing."""
    keys: set = set()
    for rel, name in (('mc/blueprints/settings_routes.py', '_CONFIG_EDITABLE_KEYS'),
                      ('server.py', 'defaults')):
        path = repo_root / rel
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except (OSError, SyntaxError) as e:
            print(f'[provenance-census] config keys: could not read {rel}: {e}',
                  file=sys.stderr)
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == name for t in node.targets)):
                continue
            if isinstance(node.value, (ast.Set, ast.List, ast.Tuple)):
                keys.update(_string_constants(node.value.elts))
            elif isinstance(node.value, ast.Dict):
                keys.update(_string_constants(k for k in node.value.keys if k is not None))
    return sorted(keys)


# ── reading the vault ───────────────────────────────────────────────────────

class Unit(NamedTuple):
    corpus: str
    name: str          # file name; plus the ordinal of an entry or the line of a bullet
    date: str
    text: str          # what is classified
    context: str       # what a grader reads
    line: int          # 1-based line in the file (index and entry corpora)


_ENTRY_START = re.compile(r'^- \[')
_ENTRY = re.compile(
    r'^- \[(?P<date>\d{4}-\d{2}-\d{2})[^\]]*\]\s*'
    r'(?:\*\*(?P<title>.*?)\*\*\s*(?:_\([^)]*\)_\s*)?(?:\u2014|\u2013|-)\s+)?(?P<body>.*)$', re.S)
_ISO_DATE = re.compile(r'\b(\d{4}-\d{2}-\d{2})')
_FM_KEY = re.compile(r'^([A-Za-z_]+):\s*(.*)$')
# Frontmatter values that are the note's own statements. `expires_when` is a
# condition and `triggers` a keyword list: neither is a claim.
_FM_CLAIM_KEYS = ('description', 'subject', 'position', 'reason')


def _read(path: Path) -> str:
    return path.read_bytes().decode('utf-8', errors='replace')


def _entries(path: Path, corpus: str) -> List[Unit]:
    """`- [date] **task** _(status)_ — summary` entries. A line that does not
    open an entry continues the one above it. The bold task title is the
    prompt that started the session, not a claim, so it is not classified."""
    units: List[Unit] = []
    current: List[str] = []
    start = 0

    def flush():
        if not current:
            return
        raw = '\n'.join(current)
        m = _ENTRY.match(raw)
        date = m.group('date') if m else ''
        body = m.group('body') if m else raw[2:]
        if m and m.group('title') is None and body.startswith('**') and '**' not in body[2:]:
            body = ''      # a title cut at its first line break: all prompt, no summary
        units.append(Unit(corpus, f'{path.name}#{len(units) + 1}', date, body,
                          raw[:CONTEXT_CAP], start))

    for n, line in enumerate(_read(path).splitlines(), 1):
        if _ENTRY_START.match(line):
            flush()
            current, start = [line], n
        elif current and not line.startswith(('## ', '<!--')):
            current.append(line)
    flush()
    return units


def _index_bullets(path: Path) -> List[Unit]:
    units = []
    for n, line in enumerate(_read(path).splitlines(), 1):
        if line.startswith('- '):
            m = _ISO_DATE.search(line)
            units.append(Unit('index', f'{path.name}:L{n}', m.group(1) if m else '',
                              line[2:], line, n))
    return units


def _note(path: Path, corpus: str) -> Unit:
    raw = _read(path)
    front, body = '', raw
    if raw.startswith('---'):
        end = raw.find('\n---', 3)
        if end != -1:
            front, body = raw[3:end], raw[end + 4:]
    claims = []
    for line in front.splitlines():
        m = _FM_KEY.match(line)
        if m and m.group(1) in _FM_CLAIM_KEYS:
            claims.append(m.group(2).strip().strip('"\'').replace('\\"', '"'))
    # A mint's description is a cut-off copy of its own body.
    if corpus == 'mint' and body.strip():
        claims = []
    date = _ISO_DATE.search(front)
    text = '\n'.join(claims + [body])
    return Unit(corpus, path.name, date.group(1) if date else '', text,
                text.strip()[:CONTEXT_CAP], 0)


def read_vault(memory_dir: Path) -> List[Unit]:
    """Every unit of every corpus, in a fixed order. Opens files for reading
    only."""
    memory_dir = Path(memory_dir)
    if not memory_dir.is_dir():
        raise SystemExit(f'no memory directory at {memory_dir}. Nothing was measured.')
    units: List[Unit] = []
    if (memory_dir / ARCHIVE_FILE).is_file():
        units += _entries(memory_dir / ARCHIVE_FILE, 'archive')
    if (memory_dir / SESSION_LOG_FILE).is_file():
        units += _entries(memory_dir / SESSION_LOG_FILE, 'session_log')
    if (memory_dir / INDEX_FILE).is_file():
        units += _index_bullets(memory_dir / INDEX_FILE)
    reserved = {INDEX_FILE, ARCHIVE_FILE, SESSION_LOG_FILE}
    for path in sorted(memory_dir.glob('*.md'), key=lambda p: p.name):
        if path.name in reserved:
            continue
        corpus = ('mint' if path.name.startswith('mint_')
                  else 'position' if path.name.startswith('position_') else 'topic')
        units.append(_note(path, corpus))
    return units


# ── census ──────────────────────────────────────────────────────────────────

class Claim(NamedTuple):
    id: str
    corpus: str
    unit: str
    date: str
    line: int
    sentence: str
    context: str
    cls: Optional[str]          # primary class, None when unflagged
    classes: tuple
    rules: tuple


def _claim_id(corpus: str, sentence: str) -> str:
    return hashlib.sha1(f'{corpus}\0{sentence}'.encode('utf-8')).hexdigest()[:12]


def claims_of(units: Sequence[Unit], key_rules: Sequence[Rule]) -> List[Claim]:
    out = []
    for u in units:
        for s in split_sentences(u.text):
            hits = classify(s, key_rules)
            classes = tuple(c for c in CLASSES if any(h.cls == c for h in hits))
            out.append(Claim(_claim_id(u.corpus, s), u.corpus, u.name, u.date, u.line,
                             s, u.context, primary_class(hits), classes,
                             tuple(f'{h.cls}.{h.rule}' for h in hits)))
    return out


def census(units: Sequence[Unit], claims: Sequence[Claim]) -> dict:
    """Counts only: no memory text. Unit-level matches spec 1.3's table (a
    unit counts once if any sentence is flagged); sentence-level is new. A
    sentence or unit in two classes is counted under both."""
    rows = {}
    for corpus in CORPORA:
        mine = [c for c in claims if c.corpus == corpus]
        flagged = [c for c in mine if c.cls]
        units_in = {u.name for u in units if u.corpus == corpus}
        rows[corpus] = {
            'units': len(units_in),
            'units_flagged': len({c.unit for c in flagged}),
            'sentences': len(mine),
            'sentences_flagged': len(flagged),
            'units_by_class': {k: len({c.unit for c in flagged if k in c.classes})
                               for k in CLASSES},
            'sentences_by_class': {k: sum(1 for c in flagged if k in c.classes)
                                   for k in CLASSES},
        }
    return rows


def _share(part: int, whole: int) -> str:
    return f'{100 * part / whole:.0f}%' if whole else 'n/a'


def render_census(rows: dict) -> str:
    out = ['| corpus | units | flagged volatile | share | sentences | flagged | share |',
           '| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for corpus in CORPORA:
        r = rows[corpus]
        out.append(f"| {CORPUS_LABEL[corpus]} | {r['units']:,} | {r['units_flagged']:,} | "
                   f"{_share(r['units_flagged'], r['units'])} | {r['sentences']:,} | "
                   f"{r['sentences_flagged']:,} | "
                   f"{_share(r['sentences_flagged'], r['sentences'])} |")
    for level, key in (('units', 'units_by_class'), ('sentences', 'sentences_by_class')):
        out += ['', f'Flagged {level} by claim class (one in two classes counts in both):', '',
                '| corpus | ' + ' | '.join(CLASSES) + ' |',
                '| --- | ' + ' | '.join('---:' for _ in CLASSES) + ' |']
        for corpus in CORPORA:
            out.append(f'| {CORPUS_LABEL[corpus]} | '
                       + ' | '.join(f'{rows[corpus][key][k]:,}' for k in CLASSES) + ' |')
    return '\n'.join(out)


# ── the curated-index listing (spec section 10) ─────────────────────────────

def index_listing(claims: Sequence[Claim]) -> List[dict]:
    """Volatile lines of the always-loaded index, for a person to fix."""
    lines: dict = {}
    for c in claims:
        if c.corpus != 'index' or not c.cls:
            continue
        row = lines.setdefault(c.line, {'line': c.line, 'classes': [], 'rules': [],
                                        'text': c.context})
        row['classes'] += [k for k in c.classes if k not in row['classes']]
        row['rules'] += [r for r in c.rules if r not in row['rules']]
    return [lines[n] for n in sorted(lines)]


def render_index_listing(listing: Sequence[dict], bullets: int) -> str:
    out = [f'{len(listing)} of {bullets} index bullets carry a volatile claim. '
           'Nothing rewrites them: a person checks each against the live source.']
    for row in listing:
        out.append(f"L{row['line']} [{', '.join(row['classes'])}] {row['text']}")
    return '\n'.join(out)


# ── the grading sheet ───────────────────────────────────────────────────────

def _norm(sentence: str) -> str:
    return re.sub(r'\s+', ' ', sentence).strip().casefold()


def _unique(claims: Iterable[Claim], excluded: set) -> List[Claim]:
    """One claim per distinct sentence (the archive holds the same summary as
    a live entry and again as its reconciled one), minus `excluded`. A
    sentence that holds an excluded one, or is a part of one, is left out
    too: a splitter change cuts the same graded text at different points."""
    seen = set(excluded)
    graded = sorted(excluded)
    out = []
    for c in claims:
        k = _norm(c.sentence)
        if k in seen or any(g in k or k in g for g in graded):
            continue
        seen.add(k)
        out.append(c)
    return out


def _allocate(pool_sizes: dict, n: int, floor: int) -> dict:
    """How many to draw per class: `floor` each where the class has that many,
    the rest in proportion to what is left (largest remainder)."""
    take = {k: min(floor, size) for k, size in pool_sizes.items()}
    while sum(take.values()) > n:                       # n smaller than the floors
        k = max(take, key=lambda c: (take[c], c))
        take[k] -= 1
    left = n - sum(take.values())
    spare = {k: pool_sizes[k] - take[k] for k in pool_sizes}
    total = sum(spare.values())
    if left <= 0 or total <= 0:
        return take
    left = min(left, total)
    quota = {k: left * spare[k] / total for k in spare}
    for k in quota:
        take[k] += int(quota[k])
    rest = left - sum(int(q) for q in quota.values())
    for k in sorted(quota, key=lambda c: (-(quota[c] - int(quota[c])), c)):
        if rest <= 0:
            break
        if take[k] < pool_sizes[k]:
            take[k] += 1
            rest -= 1
    return take


def excluded_keys(sheet_paths: Iterable[Path]) -> set:
    """Sentences on earlier sheets. A lexicon revised against a graded sample
    must be measured on claims that sample did not contain."""
    keys = set()
    for p in sheet_paths:
        sheet = json.loads(Path(p).read_text(encoding='utf-8'))
        for row in sheet.get('claims', []) + sheet.get('unflagged', []):
            keys.add(_norm(row['sentence']))
    return keys


def draw_sheet(claims: Sequence[Claim], n: int, seed: int, unflagged_n: int = 0,
               floor: int = CLASS_FLOOR, excluded: Optional[set] = None) -> dict:
    """A grading sheet: `n` flagged claims stratified by class, and
    `unflagged_n` unflagged sentences for the recall read. Same vault, same
    lexicon, same arguments: byte-identical sheet."""
    excluded = excluded or set()
    rng = random.Random(seed)
    flagged = _unique((c for c in claims if c.cls), excluded)
    pools = {k: sorted((c for c in flagged if c.cls == k), key=lambda c: c.id)
             for k in CLASSES}
    take = _allocate({k: len(v) for k, v in pools.items()}, n, floor)
    picked: List[Claim] = []
    for k in CLASSES:
        picked += rng.sample(pools[k], take[k])
    rng.shuffle(picked)            # a grader should not see one class in a run

    plain = sorted(_unique((c for c in claims if not c.cls), excluded),
                   key=lambda c: c.id)
    unflagged = rng.sample(plain, min(unflagged_n, len(plain)))

    def row(c: Claim, flagged_row: bool) -> dict:
        r: dict = {'id': c.id, 'corpus': c.corpus, 'unit': c.unit, 'date': c.date}
        if flagged_row:
            r.update({'class': c.cls, 'rules': list(c.rules)})
        r.update({'sentence': c.sentence, 'context': c.context, 'grade': None, 'note': ''})
        return r

    return {
        'meta': {
            'tool': 'provenance_census', 'lexicon': lexicon_hash(), 'seed': seed,
            'grading_rule': GRADING_RULE,
            'grades': {'claims': ['correct', 'incorrect'],
                       'unflagged': ['volatile', 'durable']},
            'population': {k: len(v) for k, v in pools.items()},
            'allocation': take,
            'excluded_sentences': len(excluded),
        },
        'claims': [row(c, True) for c in picked],
        'unflagged': [row(c, False) for c in unflagged],
    }


# ── scoring ─────────────────────────────────────────────────────────────────

class SheetNotGraded(SystemExit):
    """A sheet with blank or unknown grades has no precision."""


_FLAGGED_GRADES = {'correct': True, 'c': True, 'incorrect': False, 'i': False}
_UNFLAGGED_GRADES = {'volatile': True, 'v': True, 'durable': False, 'd': False}


def _graded(rows: Sequence[dict], table: dict, what: str) -> List[bool]:
    out, bad = [], []
    for r in rows:
        g = str(r.get('grade') or '').strip().casefold()
        if g in table:
            out.append(table[g])
        else:
            bad.append(r.get('id'))
    if bad:
        raise SheetNotGraded(f'{len(bad)} of {len(rows)} {what} rows are not graded '
                             f'({", ".join(map(str, bad[:5]))}{"..." if len(bad) > 5 else ""}). '
                             'No precision was computed.')
    return out


def _ratio(correct: int, total: int) -> Optional[float]:
    return correct / total if total else None


def score_sheet(sheet: dict, gate: float = GATE) -> dict:
    """Precision from a filled sheet. Plain precision over the drawn claims is
    the gate figure. The sample over-draws rare classes, so the class-weighted
    figure (each class's precision times its share of all flagged claims) is
    given beside it as the estimate for the vault as a whole."""
    rows = sheet.get('claims', [])
    grades = _graded(rows, _FLAGGED_GRADES, 'flagged')
    correct, total = sum(grades), len(grades)

    def split(field: str, names: Iterable[str]) -> dict:
        out = {}
        for name in names:
            mine = [g for r, g in zip(rows, grades) if r.get(field) == name]
            if mine:
                out[name] = {'correct': sum(mine), 'total': len(mine),
                             'precision': _ratio(sum(mine), len(mine))}
        return out

    by_class = split('class', CLASSES)
    population = (sheet.get('meta') or {}).get('population') or {}
    weight = sum(population.get(k, 0) for k in by_class)
    weighted = (sum(population.get(k, 0) * v['precision'] for k, v in by_class.items()) / weight
                if weight else None)
    precision = _ratio(correct, total)
    result = {
        'correct': correct, 'total': total, 'precision': precision,
        'gate': gate, 'passes': precision is not None and precision >= gate,
        'weighted_precision': weighted,
        'by_class': by_class, 'by_corpus': split('corpus', CORPORA),
        'lexicon': (sheet.get('meta') or {}).get('lexicon'),
        'seed': (sheet.get('meta') or {}).get('seed'),
    }
    unflagged = sheet.get('unflagged', [])
    if unflagged:
        missed = _graded(unflagged, _UNFLAGGED_GRADES, 'unflagged')
        result['unflagged'] = {'missed_volatile': sum(missed), 'total': len(missed)}
    return result


def _pct(value: Optional[float]) -> str:
    return 'n/a' if value is None else f'{value:.3f}'


def render_score(s: dict) -> str:
    out = [f"precision {_pct(s['precision'])} ({s['correct']} of {s['total']} flagged claims correct), "
           f"gate {s['gate']}: {'PASS' if s['passes'] else 'FAIL'}",
           f"class-weighted estimate for the vault: {_pct(s['weighted_precision'])}",
           f"lexicon {s['lexicon']}, seed {s['seed']}", '', 'by class:']
    out += [f"  {k}: {v['correct']} of {v['total']} ({_pct(v['precision'])})"
            for k, v in s['by_class'].items()]
    out += ['by corpus:']
    out += [f"  {k}: {v['correct']} of {v['total']} ({_pct(v['precision'])})"
            for k, v in s['by_corpus'].items()]
    if 'unflagged' in s:
        u = s['unflagged']
        out += ['', f"recall read (not part of the gate): {u['missed_volatile']} of "
                    f"{u['total']} unflagged sentences were volatile claims the classifier missed"]
    return '\n'.join(out)


# ── CLI ─────────────────────────────────────────────────────────────────────

def _inside(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def _write_out(path: Path, payload: dict, memory_dir: Optional[Path]):
    if memory_dir is not None and _inside(path, memory_dir):
        raise SystemExit(f'refusing to write {path}: it is inside the memory directory. '
                         'This tool is read-only there.')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def _default_memory_dir(project_path: Optional[str]) -> Path:
    """The project's memory directory, resolved the way the sibling probes do:
    the canonical checkout through `_harness.wire`, never a literal path."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import _checkout
    import _harness
    checkout = Path(project_path) if project_path else _checkout.default_checkout()
    m, project = _harness.wire(project_path=str(checkout))
    return m._get_memory_path(project).parent


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or '').split('\n\n')[0])
    ap.add_argument('--memory-dir', default=None,
                    help="memory directory to read (default: this project's own)")
    ap.add_argument('--project-path', default=None,
                    help="canonical project checkout whose memory to read (default: "
                         "this repo's own root); ignored with --memory-dir")
    ap.add_argument('--out', default=None,
                    help='write the report as JSON here (default: '
                         'data/memory-eval/provenance_census.json, gitignored). '
                         'It quotes memory: never commit it')
    ap.add_argument('--no-write', action='store_true', help='print only, write no report')
    ap.add_argument('--index', action='store_true',
                    help='list the volatile lines of the curated MEMORY.md index')
    ap.add_argument('--sample', type=int, metavar='N',
                    help='draw N flagged claims as a grading sheet (needs --seed and --sheet)')
    ap.add_argument('--seed', type=int, help='seed for --sample')
    ap.add_argument('--unflagged', type=int, default=0, metavar='N',
                    help='also draw N unflagged sentences for the recall read')
    ap.add_argument('--class-floor', type=int, default=CLASS_FLOOR,
                    help=f'draw at least this many per class (default {CLASS_FLOOR})')
    ap.add_argument('--sheet', default=None, help='where --sample writes the grading sheet')
    ap.add_argument('--exclude-sheet', action='append', default=[], metavar='PATH',
                    help='leave out every sentence on this earlier sheet (repeatable)')
    ap.add_argument('--score', default=None, metavar='SHEET',
                    help='report precision from a filled grading sheet')
    ap.add_argument('--gate', type=float, default=GATE,
                    help=f'precision the sheet must reach (default {GATE})')
    args = ap.parse_args(argv)

    if args.score:
        sheet = json.loads(Path(args.score).read_text(encoding='utf-8'))
        print(render_score(score_sheet(sheet, args.gate)))
        return 0

    if args.sample is not None and (args.seed is None or not args.sheet):
        ap.error('--sample needs --seed and --sheet')

    memory_dir = (Path(args.memory_dir) if args.memory_dir
                  else _default_memory_dir(args.project_path))
    repo = Path(__file__).resolve().parent.parent.parent
    keys = config_keys_from_source(repo)
    key_rules = config_rules(keys)
    units = read_vault(memory_dir)
    claims = claims_of(units, key_rules)

    if args.sample is not None:
        sheet = draw_sheet(claims, args.sample, args.seed, args.unflagged,
                           args.class_floor, excluded_keys(args.exclude_sheet))
        _write_out(Path(args.sheet), sheet, memory_dir)
        meta = sheet['meta']
        print(f"drew {len(sheet['claims'])} flagged and {len(sheet['unflagged'])} unflagged "
              f"sentences, seed {args.seed}, lexicon {meta['lexicon']}")
        print(f"flagged population by class: {meta['population']}")
        print(f"drawn by class: {meta['allocation']}")
        print(f'sheet: {args.sheet}')
        return 0

    listing = index_listing(claims)
    bullets = sum(1 for u in units if u.corpus == 'index')
    if args.index:
        print(render_index_listing(listing, bullets))
    else:
        rows = census(units, claims)
        print(f'lexicon {lexicon_hash()}, {len(key_rules) and len([k for k in keys if "_" in k])} '
              'config keys from source')
        print(render_census(rows))
    if not args.no_write:
        out = Path(args.out) if args.out else repo / 'data' / 'memory-eval' / 'provenance_census.json'
        _write_out(out, {'lexicon': lexicon_hash(), 'census': census(units, claims),
                         'index_bullets': bullets, 'index_listing': listing}, memory_dir)
        print(f'report: {out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
