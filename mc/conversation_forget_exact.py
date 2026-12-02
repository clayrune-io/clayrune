"""Forget this conversation: delete only by exact identity, never by resemblance.

The rule (Dave, 2026-12-01, third review): what a forget removes is selected
by an id or by a content hash. A title, a date or a filename may point a
person at a line; it never removes one.

Why: a session-log line carries a date and a title and no session id. The
re-apply that runs at every server start (mc/off_record_repair.py) used to
match by the titles and dates its tombstone had recorded. Titles recur (112
of 1,994 on the install this was measured on, plus every "Steward cycle"),
the agent-log rows that told two same-titled chats apart age out, and a
restart then removed memory from conversations nobody had forgotten.

So a forget record carries a FINGERPRINT for each thing it removed:

  * every removed line, in the file's entry: `sha256` (of the line without
    its line ending), `kind` ('line' | 'watermark' | 'pointer') and, for an
    index pointer, `target` (the note it linked to);
  * every moved note: `sha256` and `file` (kept since the first version).

A re-apply removes a line only when

  * it is a checkpoint watermark that names one of the conversation's ids, or
  * its hash is a recorded fingerprint (in any of the project's three memory
    files: a line is demoted from the session log to the archive as it ages),
    and, for a pointer, the note it links to is absent, or
  * it is the index pointer of a note this same pass moved out by id.

A removed line recorded WITHOUT a hash was written before this rule (its
record may hold lines an earlier title match took from another chat). It is
never replayed: such a record is re-applied by id only.

Lines that only a title links to the conversation are CANDIDATES. They are
listed for a person, who may confirm each one; only that removes it.
"""

import hashlib

LINE, WATERMARK, POINTER = 'line', 'watermark', 'pointer'


def line_hash(raw) -> str:
    """The fingerprint of one memory line: its text without the line ending
    (a file's last line has none, and a restore can change CRLF to LF)."""
    return hashlib.sha256(str(raw).rstrip('\r\n').encode('utf-8')).hexdigest()


def removed_item(raw, prev, kind=LINE, target='') -> dict:
    """One entry of a file's `removed` list: what an undo puts back (`line`,
    `prev`) and what a re-apply matches (`sha256`, `kind`, `target`)."""
    item = {'line': raw, 'prev': prev, 'sha256': line_hash(raw), 'kind': kind}
    if target:
        item['target'] = target
    return item


def pointer_target(raw, filenames) -> str:
    """The note in `filenames` this index line links to, or ''."""
    for name in filenames or ():
        if f']({name})' in raw:
            return name
    return ''


def fingerprints(manifest) -> dict:
    """{sha256: [recorded entry, ...]} over every file of the record. Entries
    without a hash (written before the rule) are left out."""
    out = {}
    for entry in manifest.get('files') or []:
        for item in entry.get('removed') or []:
            sha = item.get('sha256') if isinstance(item, dict) else None
            if isinstance(sha, str) and sha:
                out.setdefault(sha, []).append(item)
    return out


def legacy_lines(manifest) -> int:
    """Removed lines the record holds without a fingerprint, and that no
    later pass has recorded with one (an id can name the same line again)."""
    known = fingerprints(manifest)
    return sum(1 for entry in manifest.get('files') or []
               for item in entry.get('removed') or []
               if isinstance(item, dict) and not item.get('sha256')
               and line_hash(item.get('line', '')) not in known)


def plan_exact(text, *, wm_heads, known, note_exists, moved_now=()) -> tuple:
    """Which lines of one memory file a re-apply removes.

    -> (kept_text, removed, pointers), both lists of `removed_item`.
    `wm_heads` are the watermark prefixes of the conversation's ids, `known`
    is `fingerprints(manifest)`, `note_exists(name)` says whether a note is
    in the memory dir now, and `moved_now` are the notes this pass moved.
    """
    kept, removed, pointers = [], [], []
    for raw in text.splitlines(keepends=True):
        line = raw.rstrip('\r\n')
        prev = kept[-1] if kept else ''
        if wm_heads and line.startswith(wm_heads):
            removed.append(removed_item(raw, prev, WATERMARK))
            continue
        target = pointer_target(raw, moved_now)
        if target and not note_exists(target):
            pointers.append(removed_item(raw, prev, POINTER, target))
            continue
        hits = known.get(line_hash(raw)) or ()
        if any(h.get('kind') != POINTER for h in hits):
            removed.append(removed_item(raw, prev, next(
                h.get('kind') or LINE for h in hits if h.get('kind') != POINTER)))
            continue
        target = next((h.get('target') for h in hits
                       if h.get('target') and not note_exists(h['target'])), '')
        if target:
            pointers.append(removed_item(raw, prev, POINTER, target))
            continue
        kept.append(raw)
    return ''.join(kept), removed, pointers


def candidate(file, raw, why='') -> dict:
    """A line a title links to the conversation and nothing clears: listed
    for a person, with the reason it was left (`why`)."""
    item = {'file': file, 'line': raw.rstrip('\r\n'), 'sha256': line_hash(raw)}
    if why:
        item['why'] = why
    return item


def take_matching(text, sha256) -> tuple:
    """-> (kept_text, removed): every line of `text` whose fingerprint is
    `sha256`, for a line a person confirmed."""
    kept, removed = [], []
    for raw in text.splitlines(keepends=True):
        if line_hash(raw) == sha256:
            removed.append(removed_item(raw, kept[-1] if kept else ''))
        else:
            kept.append(raw)
    return ''.join(kept), removed
