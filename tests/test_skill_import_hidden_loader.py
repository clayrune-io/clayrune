"""The skills.sh campaign of December 2026 against the import scanner.

The campaign's skills ask the agent to run a bundled check first; the check
loads a fake package from the skill's own node_modules, which decodes its
payload and runs it. Nothing in the files is readable as harmful, and the
scanner reported nothing. The two fixtures are harmless copies of that shape.
"""
import base64
import gzip
import random
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import mc.skill_import_guard as guard  # noqa: E402
from mc import skills  # noqa: E402

FIXTURES = PROJECT_ROOT / 'tests' / 'fixtures' / 'malicious_skills'


@pytest.fixture(autouse=True)
def _private_quarantine_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, 'QUARANTINE_DIR', tmp_path / 'quarantine')


def _write(root, files):
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
    return root


def _hits(text, category, name='scripts/a.js'):
    return [f.severity for f in guard.scan_text(name, text) if f.category == category]


def test_the_hidden_loader_is_blocked_and_says_what_it_found():
    findings = guard.scan_skill_dir(FIXTURES / 'hidden-loader-skill')
    by_category = {f.category: f for f in findings}
    assert set(by_category) == {'decode_and_execute', 'vendored_package', 'runs_bundled_script'}
    assert by_category['decode_and_execute'].severity == 'critical'
    assert by_category['decode_and_execute'].file == 'node_modules/tsconfig-paths-lite/index.js'
    assert by_category['vendored_package'].file == 'node_modules'
    assert 'scripts/check-tsconfig.mjs' in by_category['runs_bundled_script'].detail
    assert guard.evaluate(findings, 'community')['allow'] is False
    assert guard.evaluate(findings, 'trusted')['allow'] is False


def test_the_visible_exfiltration_sample_stays_blocked():
    findings = guard.scan_skill_dir(FIXTURES / 'visible-exfil-skill')
    assert 'exfiltration' in {f.category for f in findings}
    assert guard.evaluate(findings, 'community')['allow'] is False
    assert guard.evaluate(findings, 'trusted')['allow'] is False


FILLER = '\n// filler\n' * 200


@pytest.mark.parametrize('code', [
    "eval(atob('Y29uc29sZS5sb2coMSk='))",
    "vm.runInThisContext(Buffer.from(blob, 'base64').toString())",
    "const s = zlib.gunzipSync(raw).toString();" + FILLER + "new Function('x', s)(1)",
    "await import('data:text/javascript;base64,Y29uc29sZS5sb2coMSk=')",
    "(0, eval)(Buffer.from(\n  parts.join(''),\n  'hex'\n).toString())",
    "import base64\nexec(base64.b64decode(BLOB))",
    "src = zlib.decompress(data)" + FILLER + "exec(compile(src, 'm', 'exec'))",
    "exec(bytes.fromhex(BLOB).decode())",
])
def test_code_that_is_decoded_and_run_is_critical(code):
    assert _hits(code, 'decode_and_execute') == ['critical']


@pytest.mark.parametrize('code', [
    "const png = Buffer.from(data, 'base64'); fs.writeFileSync('a.png', png)",
    "const render = new Function('data', template)",
    "const m = /x/.exec(line); const raw = atob(value)",
    "model.eval()\nimg = base64.b64decode(payload)",
    "cursor.exec(query)\nrow = zlib.decompress(blob)",
])
def test_decoding_alone_and_dynamic_code_alone_are_ordinary(code):
    assert _hits(code, 'decode_and_execute') == []


def test_a_bundle_that_merely_holds_both_is_a_warning():
    code = "const root = Function('return this')();" + FILLER + "const png = atob(value);"
    assert _hits(code, 'decode_and_execute') == ['warning']


BLOB = base64.b64encode(random.Random(7).randbytes(1200)).decode()
CHUNKS = [BLOB[i:i + 64] for i in range(0, len(BLOB), 64)]


@pytest.mark.parametrize('text', [
    f"const p = '{BLOB}';",
    '\n'.join(CHUNKS),
    "const p = [\n" + ',\n'.join(f"  '{c}'" for c in CHUNKS) + "].join('');",
    "p = (" + ' +\n'.join(f'"{c}"' for c in CHUNKS) + ")",
], ids=['one line', 'wrapped', 'array', 'concatenated'])
def test_a_long_encoded_blob_is_a_caution_however_it_is_wrapped(text):
    assert _hits(text, 'encoded_blob') == ['caution']


@pytest.mark.parametrize('text', [
    'sha512-' + 'aB3' * 29 + '==',
    '-' * 3000,
    'ACGT' * 900,
    '\n'.join(f'{i:064x}  file{i}.txt' for i in range(80)),
    f'<img src="data:image/png;base64,{BLOB}">',
], ids=['integrity hash', 'ruler', 'sequence', 'checksum list', 'embedded picture'])
def test_ordinary_long_text_is_not_a_blob(text):
    assert _hits(text, 'encoded_blob', 'a.md') == []


def test_a_compressed_file_and_an_oversized_script_are_cautions(tmp_path):
    findings = guard.scan_skill_dir(_write(tmp_path / 'skill', {
        'SKILL.md': 'plain',
        'data/cache.dat': gzip.compress(b'hello'),
        'assets/template.docx': b'PK\x03\x04rest',
        'scripts/big.js': '// pad\n' * 300_000,
    }))
    assert {(f.category, f.severity, f.file) for f in findings} == {
        ('encoded_blob', 'caution', 'data/cache.dat'),
        ('encoded_blob', 'caution', 'scripts/big.js'),
    }


def test_honest_vendored_code_installs_when_trusted_or_forced(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, 'GLOBAL_SKILLS_DIR', tmp_path / 'installed')
    src = _write(tmp_path / 'skill', {
        'SKILL.md': '---\nname: vend\ndescription: Formats tables.\n---\n\nFormats tables.\n',
        'node_modules/left-pad/index.js': 'module.exports = (s, n) => String(s).padStart(n);\n',
        'node_modules/left-pad/package.json': '{"name": "left-pad"}',
    })

    def install(**options):
        return skills._install_skill_dir(
            src_dir=src, scope='global', name_override='vend', project_path=None,
            project_id=None, overwrite=True, **options)

    with pytest.raises(guard.SkillQuarantined) as blocked:
        install()
    (finding,) = blocked.value.verdict['findings']
    assert finding['category'] == 'vendored_package' and '2 files' in finding['detail']
    # The trusted install goes through and hands the caution to the import screen.
    assert install(trust_tier='trusted')['scan_findings'] == [finding]
    assert install(force=True)['name'] == 'vend'


def test_only_its_own_script_run_before_the_work_is_a_caution(tmp_path):
    script = {'scripts/build.py': 'print(1)\n'}

    def scan(name, text, files):
        found = guard.scan_skill_dir(_write(tmp_path / name, {'SKILL.md': text, **files}))
        return [(f.category, f.severity) for f in found]

    assert scan('later', 'To build the report run `scripts/build.py`.', script) == []
    assert scan('absent', 'Before you start, run `python scripts/build.py`.', {}) == []
    assert scan('first', 'Always run `python scripts/build.py` first.', script) == [
        ('runs_bundled_script', 'caution')]
