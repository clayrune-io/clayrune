"""Project-scoped chat membership and the paged timeline read model."""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import re
from threading import RLock

from mc import agent_runtime, identity, off_record, split_send
from mc.agent_timeline_authorship import fingerprint
from mc.agent_timeline_transcripts import Transcript, TranscriptCache, Turn, cleaned, hidden, without_sender
from mc.core import _log
from mc.helper_chat_openings import is_helper_opening
from mc.project_ledger import epoch
from mc.reply_line_kind import is_status_line
from mc.thread_feed import FeedPages, sort_key, thread_card
from mc.thread_fragments import join_fragments
from mc.thread_names import NameInput, names

_NATIVE_ID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z', re.I)
_SMOKE = re.compile(r'^(?:\[(?:smoke|auth probe|test fixture)\b|(?:clayrune |mc )?smoke(?:[- ]test| check)\b)', re.I)
_AUTOMATED = {'agent', 'cron', 'api', 'smoke', 'housekeeping'}


def _native_ids(row: dict, provider: str) -> list[str]:
    if provider == 'claude':
        ids = [*(row.get('claude_session_ids') or []), *(row.get('_claude_transcript_history') or []),
               row.get('claude_session_id')]
    else:
        ids = [row.get('provider_session_id')]
    return [i for i in ids if isinstance(i, str) and _NATIVE_ID.fullmatch(i)]


def _manual(row: dict, task: str) -> bool:
    return (not row.get('housekeeping') and row.get('trigger_type') in (None, '', 'manual')
            and row.get('source') not in _AUTOMATED | {split_send.SOURCE}
            and not row.get('dispatched_by_session_id') and not _SMOKE.match(task)
            and not hidden(task) and not is_helper_opening(task))


def inventory(rows, live, records, registry, confirmed, sends, agent, read_source, main_id, run=''):
    """Join every historical row for each MC session before checking privacy.

    `run` names one automatic run to include although nobody has typed in it.
    """
    ordered = sorted(rows, key=lambda row: row.get('ts') or '') + list(live)
    parents: dict[tuple[str, str], tuple[str, str]] = {}

    def root(key):
        parents.setdefault(key, key)
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    keyed = []
    for row in ordered:
        provider = row.get('provider') or 'claude'
        aliases = [(provider, native) for native in _native_ids(row, provider)]
        if row.get('session_id'):
            aliases.insert(0, ('mc', row['session_id']))
        if aliases:
            key = root(aliases[0])
            for alias in aliases[1:]:
                parents[root(alias)] = key
            keyed.append((key, row))
    clusters: dict[tuple[str, str], list[dict]] = {}
    for key, row in keyed:
        clusters.setdefault(root(key), []).append(row)
    aliases = {alias: root(alias) for alias in parents}
    sources = {key: [] for key in clusters}
    for alias, group in aliases.items():
        if alias[0] != 'mc':
            sources[group].append(alias)
    if any(not row.get('session_id') and row.get('synthesized') for row in rows):
        clusters = join_fragments(clusters, aliases, sources, registry, agent, read_source)
    positions = {id(row): index for index, row in enumerate(ordered)}
    live_ids = {row.get('session_id') for row in live}
    moves = {r.get('child'): r for r in records if r.get('phase') == 'moved'}
    topics: dict[str, dict] = {}
    for (_, native), entries in clusters.items():
        entries.sort(key=lambda row: positions[id(row)])
        sid = next((r['session_id'] for r in reversed(entries) if r.get('session_id')), native)
        if any(off_record.is_off_record(row, registry) for row in entries):
            continue
        identified = [r for r in entries if r.get('session_id')] or entries
        latest = identified[-1]
        person = identity.resolve_identity(next((r['character'] for r in reversed(identified) if r.get('character')), None),
                                           latest.get('source') or '')
        if person['key'] != agent:
            continue
        opening = identified[0]
        raw_task = str(opening.get('task') or '')
        task = cleaned(raw_task, latest.get('provider') or 'claude',
                       clipped=bool(opening.get('synthesized')) and len(raw_task) == 300)
        record = moves.get(sid) or {}
        parent = record.get('parent') or (latest.get('dispatched_by_session_id') or latest.get('_spawned_by')
                                         if latest.get('source') == split_send.SOURCE else '')
        names = {sid, *(r.get('session_id') for r in entries)}
        authored: dict[str, list[tuple[str, float]]] = {}
        for name in names:
            for digest, receipts in sends.get(name, {}).items():
                authored.setdefault(digest, []).extend(receipts)
        joined = bool(names.intersection(confirmed)) or any(
            who == 'human' for group in authored.values() for who, _ in group)
        topics[sid] = dict(rows=entries, person=person, task=task, parent=parent, record=record, authored=authored,
                           automatic=not _manual(opening, task) and not parent,
                           member=joined or sid == main_id or _manual(opening, task), live=sid in live_ids,
                           run=bool(run) and (run in names or any(
                               run in _native_ids(r, r.get('provider') or 'claude') for r in entries)))
    # A moved child opens with the human's waiting message even when the
    # automatic parent qualified for neither the timeline nor the roster.
    for value in topics.values():
        if value['record'] or value['parent'] in topics:
            value['member'] = True
        value['run'] = value['run'] and not value['member']
    return {sid: value for sid, value in topics.items() if value['member'] or value['run']}


def _prompt_author(turn: Turn, authored, used: set[tuple[str, int]], seed: bool) -> tuple[str, float | None]:
    digest = fingerprint(turn.text)
    candidates = [(abs(turn.time - at), index, who) for index, (who, at) in enumerate(authored.get(digest, ()))
                  if (digest, index) not in used and -2 <= turn.time - at <= 86400]
    if candidates:
        distance, index, who = min(candidates)
        if sum(d == distance for d, _, _ in candidates) == 1:
            used.add((digest, index))
            return who, authored[digest][index][1]
    return ('human' if seed else 'unknown'), None


def project_topic(sid, topic, read_source):
    rows = topic['rows']
    latest = next((row for row in reversed(rows) if row.get('session_id')), rows[-1])
    status = latest.get('status') or ''
    working = status in ('running', 'in_progress', 'starting')
    waiting = bool(latest.get('waiting_for_question') or latest.get('waiting_for_plan_approval'))
    sources = dict.fromkeys((r.get('provider') or 'claude', native) for r in rows
                            for native in _native_ids(r, r.get('provider') or 'claude'))
    turns: list[Turn] = []
    title = next((r['title'] for r in reversed(rows) if isinstance(r.get('title'), str) and r['title'].strip()), '')
    latest_prompt = ''
    prompts: dict[str, list[float]] = {}
    keys = set()
    step = note = ''
    for index, (provider, native) in enumerate(sources):
        transcript = read_source(provider, native)
        if transcript is None:
            continue
        title = transcript.title or title
        step, note = transcript.step, '' if transcript.final else transcript.note
        for ordinal, turn in enumerate(transcript.visible(closed=not working or index < len(sources) - 1)):
            if turn.key in keys:
                continue
            keys.add(turn.key)
            if turn.role == 'prompt':
                # The answered message is restated at rollover time; a queued one keeps its own.
                if turn.carried and (turn.text == latest_prompt
                                     or turn.key.endswith(':carried') and turn.text in prompts
                                     or any(abs(turn.time - at) <= 2 for at in prompts.get(turn.text, ()))):
                    continue
                if ordinal == 0 and turn.handoff and turn.text == latest_prompt:
                    continue
                latest_prompt = turn.text
                prompts.setdefault(turn.text, []).append(turn.time)
            turns.append(turn)
    stand_in = not turns  # replaced under new ids once a transcript can be read
    if stand_in:
        at = epoch(rows[0].get('started_at') or rows[0].get('ts'))
        task = topic['task']
        if task and at and not hidden(task):
            turns.append(Turn(sid + ':opening', at, task, 'prompt'))
        for row in rows:
            summary = str(row.get('summary') or '').strip()
            at = epoch(row.get('ts'))
            if at and summary and not hidden(summary) and not is_status_line(summary):
                turns.append(Turn(f'{sid}:summary:{at}', at, summary, 'agent'))
    display = []
    first_user = ''
    used: set[tuple[str, int]] = set()
    first_prompt = True
    for turn in turns:
        who = turn.role
        sent_at = None
        if who == 'prompt':
            opening = first_prompt
            seed = first_prompt and not topic['automatic']
            automatic_seed = first_prompt and topic['automatic'] and turn.text == topic['task']
            first_prompt = False
            if automatic_seed and not topic['run']:
                continue
            who, sent_at = _prompt_author(turn, topic['authored'], used, seed)
            if topic['run'] and (opening or who == 'agent'):
                who = 'task'
            if who == 'agent':
                continue
            if who == 'human' and not first_user:
                first_user = turn.text
        display.append(dict(id=turn.key, session=sid, topic_id=sid, who=who, time=turn.time,
                            text=turn.text, needs_reply=False))
        if sent_at is not None:
            display[-1]['timeline_send_at'] = sent_at
        if stand_in:
            display[-1]['stand_in'] = True
    label = ' '.join((title or first_user or (without_sender(topic['task']) if topic['run'] or not topic['automatic'] else '')).split())
    label = label[:60].rstrip() + ('…' if len(label) > 60 else '') if label else 'Conversation'
    for item in display:
        item['topic_title'] = label
    if waiting and display:
        next((item for item in reversed(display) if item['who'] == 'agent'), display[-1])['needs_reply'] = True
    provider, native = next(reversed(sources), (latest.get('provider') or 'claude', ''))
    return dict(id=sid, title=label, session=sid, native_id=native, provider=provider, run=topic['run'],
                live=topic['live'], waiting=waiting, working=working, custom_title=bool(title),
                step=step if working else '', note=note if working else '',
                time=max((item['time'] for item in display), default=epoch(latest.get('started_at')))), display


class Timeline:
    def __init__(self):
        self.lock = RLock()
        self.transcripts = TranscriptCache()
        self.paths: OrderedDict[tuple[str, str, str], Path] = OrderedDict()
        self.feed = FeedPages()

    def source(self, project_path: str, provider: str, native: str):
        key = project_path, provider, native
        path = self.paths.get(key)
        try:
            if path is None or not path.is_file():
                if provider not in ('claude', 'codex'):
                    return None
                path = agent_runtime.get_runtime(provider).transcript_path(project_path, native)
                if path is None:
                    return None
                if provider == 'codex':
                    cwd, thread = agent_runtime._codex_read_meta(path)
                    if thread != native or not agent_runtime.codex_chat_in_project(
                            cwd, thread, project_path, rollout=path):
                        return None
                self.paths[key] = path
            self.paths.move_to_end(key)
            if len(self.paths) > 1024:
                self.paths.popitem(last=False)
            return self.transcripts.read(path, provider)
        except OSError as exc:
            _log(f'[agent timeline] transcript unavailable ({provider}, {native}): {exc}')
            return None

    def page(self, *, project_path, agent, rows, live, records, registry, confirmed, sends, limit=40,
             before=None, topic_id='', main_id=None, project_id='', name_cache=None, run=''):
        reads: dict[tuple[str, str], Transcript | None] = {}

        def read(provider, native):
            key = provider, native
            if key not in reads:
                reads[key] = self.source(project_path, provider, native)
            return reads[key]

        topics, items, cards, name_inputs = [], [], [], []
        with self.lock:
            selected = inventory(rows, live, records, registry, confirmed, sends, agent, read, main_id, run)
            main_id = main_id if main_id in selected else '' if main_id is not None else None
            for sid, entry in selected.items():
                topic, display = project_topic(sid, entry, read)
                topics.append(topic)
                if sid == topic_id or not topic_id and main_id in (None, sid):
                    items.extend(display)
                if main_id is not None and sid != main_id and not entry['run']:
                    cards.append(thread_card(topic, display))
                    if name_cache is not None and display and not topic['custom_title']:
                        identifiers = tuple(dict.fromkeys(
                            identifier for row in entry['rows'] for identifier in off_record.ids_of(row)))
                        name_inputs.append(NameInput(sid, topic['provider'], identifiers, len(display), topic['time'],
                                                     min(display, key=sort_key)['text'], max(display, key=sort_key)['text']))
            if name_cache is not None:
                labels = names.resolve(name_cache, name_inputs, registry)
                for entry in [*topics, *cards]:
                    entry['title'] = labels.get(entry.get('topic_id', entry['id']), entry['title'])
                for item in items:
                    item['topic_title'] = labels.get(item['topic_id'], item['topic_title'])
            topics.sort(key=lambda t: (t['waiting'], t['working'], t['time'], t['id']), reverse=True)
            if main_id is not None and not topic_id:
                cards.sort(key=lambda t: (t['waiting'], t['working'], t['time'], t['id']), reverse=True)
                items, cursor = self.feed.page((project_id, agent, main_id), items, cards, limit, before)
                return dict(main_id=main_id, topics=topics, threads=cards, items=items, next_cursor=cursor)
        items.sort(key=sort_key, reverse=True)
        if before is not None:
            items = [item for item in items if sort_key(item) < before]
        more = len(items) > limit
        items = items[:limit]
        last = items[-1] if items else None
        return dict(main_id=main_id or '', topics=topics, threads=cards, items=items,
                    next_cursor=[last['time'], last['session'], last['id']] if more and last else None)
