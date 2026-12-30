"""Keep 7 days of posts ready (MC-1301 unit 4; docs/desk_v1/FIRE_AND_FORGET_PLAN.md).

A campaign may carry `keep_ready`: a switch a person saved, a limit on drafting
runs per week, and the record of the runs. The record is not in
`desk.update_campaign`'s allowlist, so no campaign PATCH can write any of it;
`set_settings` (the route in `mc/blueprints/desk_keep_ready_routes.py`, person
and passcode) is the only way to turn it on or raise the limit.

`check` runs on the health-watch timer. For each running campaign with the switch
on whose calendar is filled less than 7 days ahead it starts ONE drafting run
(`mc/desk_keep_ready_draft.py`) on its own thread. The server re-reads the saved
switch when it claims the run and again before it saves a post.

Nothing queues: a pass starts at most one run per campaign, whatever was missed
while Clayrune was down. A run cut off by a restart is closed as interrupted.
This is not typed-chat dispatch and does not touch its gate
(`mc/desk_dispatch.py`): a drafting run has no dispatch tool.
"""
from __future__ import annotations

import copy
import math
import threading
import uuid
from datetime import datetime, timedelta, timezone

from mc import agent_runtime, desk_autopilot as _autopilot, desk_campaign_engine as _engine_pick
from mc import desk as _desk
from mc import desk_keep_ready_draft as _draft
from mc import desk_keep_ready_runway as _runway
from mc import desk_story as _story
from mc import desk_website, engine_pace_dispatch, state
from mc.core import _log, now_iso
from mc.desk_agent_choice import drafting_agent_ref

DEFAULT_RUNS = 3
MAX_RUNS = 7
RUNS_KEPT = 20
WINDOW = timedelta(days=7)
# After a run that saved nothing, wait this long: a broken agent is not asked again every minute.
RETRY_WAIT = timedelta(hours=24)
NO_RESULT = ('failed', 'empty', 'interrupted')
# These need a picture or a video, or are a website article: a text run cannot draft them.
NOT_TEXT = ('instagram', 'youtube', 'tiktok', 'blog')

_active: dict[str, str] = {}          # campaign id -> run id, for runs alive in this process
_claim_lock = threading.Lock()


def _spawn(fn) -> None:
    threading.Thread(target=fn, daemon=True, name='desk-keep-ready').start()


def settings_of(camp: dict | None) -> dict:
    raw = (camp or {}).get('keep_ready')
    raw = raw if isinstance(raw, dict) else {}
    limit = raw.get('runs_per_week')
    return {'enabled': raw.get('enabled') is True and raw.get('by') == 'human',
            'runs_per_week': limit if type(limit) is int and 1 <= limit <= MAX_RUNS else DEFAULT_RUNS,
            'runs': [r for r in raw.get('runs') or [] if isinstance(r, dict)]}


def parse_settings(data: dict) -> tuple[bool, int]:
    enabled, limit = data.get('enabled'), data.get('runs_per_week')
    if type(enabled) is not bool:
        raise ValueError('enabled must be true or false')
    if type(limit) is not int or not 1 <= limit <= MAX_RUNS:
        raise ValueError(f'runs_per_week must be a whole number from 1 to {MAX_RUNS}')
    return enabled, limit


def is_raise(camp: dict, enabled: bool, limit: int) -> bool:
    """Turning it on or allowing more runs: needs the passcode. Off or fewer does not."""
    was = settings_of(camp)
    return (enabled and not was['enabled']) or limit > was['runs_per_week']


def set_settings(campaign_id: str, enabled: bool, limit: int, *, raising_allowed: bool) -> dict | None:
    """Save a person's choice. `raising_allowed`: the route checked the passcode."""
    with _autopilot.send_lock, _desk._store_lock:
        store = _desk._read_store()
        camp = store['campaigns'].get(campaign_id)
        if camp is None:
            return None
        if is_raise(camp, enabled, limit) and not raising_allowed:
            raise PermissionError('turning this on or raising the limit needs your passcode')
        camp['keep_ready'] = {'enabled': enabled, 'runs_per_week': limit, 'by': 'human',
                              'at': now_iso(), 'runs': settings_of(camp)['runs']}
        camp['updated_at'] = now_iso()
        _desk._write_store(store)
        return camp


def campaign_record(campaign_id: str) -> dict | None:
    with _desk._store_lock:
        return _desk._read_store()['campaigns'].get(campaign_id)


# -- what the campaign allows ------------------------------------------------------

def text_accounts(store: dict, camp: dict) -> list[str]:
    accounts = store.get('accounts') or {}
    plan = (_autopilot.live_bounds(camp)['accounts']) or []
    ids = [a if isinstance(a, str) else a.get('channel_id') for a in plan]
    return [i for i in ids if i in accounts
            and str(accounts[i].get('platform') or '') not in NOT_TEXT
            and not desk_website.is_website(accounts[i])]


def target_days(limit: int) -> int:
    """Far enough that the next run is not needed before the weekly limit allows one."""
    return _runway.HORIZON + math.ceil(_runway.HORIZON / limit)


def layout(store: dict, camp: dict, now: datetime) -> dict:
    """The campaign's calendar: how far it is filled and what may be drafted now.

    `code` is None when `slots` is non-empty, else why nothing may be drafted:
    no_cadence, no_account, full, end_date, post_cap.
    """
    bounds = _autopilot.live_bounds(camp)
    cadence, end, term = bounds['cadence'] or {}, bounds['end'] or {}, bounds['term'] or {}
    per_week = cadence.get('per_week')
    out: dict = {'code': None, 'days_ready': 0, 'dated': 0, 'slots': []}
    if type(per_week) is not int or per_week < 1:
        return {**out, 'code': 'no_cadence'}
    cal = _runway.Calendar(per_week, cadence.get('min_gap_h') or 0, now)
    rows = _runway.ledger_rows(store, camp['id'])
    live = list(_runway.live_posts(store, camp['id']))
    ahead = [(ver, at) for _, ver, at in live if at is not None and at >= now]
    sent = [at for row in rows if (at := _runway.when(row.get('published_at'))) is not None]
    days = [cal.offset(at) for _, at in ahead] + [cal.offset(at) for at in sent]
    out['days_ready'] = cal.days_ready(days)
    out['dated'] = sum(cal.offset(at) <= _runway.HORIZON for _, at in ahead)
    out['calendar'], out['days'], out['accounts'] = cal, days, text_accounts(store, camp)

    accounts = out['accounts']
    if not accounts:
        return {**out, 'code': 'no_account'}
    if out['days_ready'] >= _runway.HORIZON:
        return {**out, 'code': 'full'}

    # What the post caps still leave: sent, plus everything already waiting to be.
    pending = sum(1 for _, ver, at in live
                  if ver.get('state') in _runway.COVERED_STATES or (at is not None and at >= now))
    left = []
    if end.get('post_cap') is not None:
        left.append(end['post_cap'] - len(rows) - pending)
    if term.get('post_cap') is not None:
        index = str(term.get('index') or 1)
        left.append(term['post_cap'] - sum(str(r.get('term')) == index for r in rows) - pending)
    if left and min(left) <= 0:
        return {**out, 'code': 'post_cap'}

    ends = [d for d in (cal.day(end.get('date')), cal.day(term.get('ends'))) if d is not None]
    out['first'] = max(1, cal.day(term.get('starts')) or 1)
    out['last'] = min(ends) if ends else None
    out['left'] = min([_draft.MAX_POSTS, *left])
    days_for = cal.slots(days, target=target_days(settings_of(camp)['runs_per_week']),
                         first=out['first'], last=out['last'], limit=out['left'])
    if not days_for:
        return {**out, 'code': 'end_date'}

    latest = max([*(at for _, at in ahead), *sent], default=None)
    clock = latest.astimezone(cal.zone).time().replace(second=0, microsecond=0) if latest else _runway.DEFAULT_TIME
    used = {a: sum(ver.get('account_id') == a for _, ver, _ in live) for a in accounts}
    for day in days_for:
        at = cal.at(day, clock)
        if _autopilot._end_refusal(camp, at):   # the publisher's own end rule, asked for that time
            continue
        account = min(accounts, key=lambda a: used[a])
        used[account] += 1
        out['slots'].append({'day': day, 'account_id': account, 'at': at.isoformat()})
    if not out['slots']:
        out['code'] = 'end_date'
    return out


def runs_used(camp: dict, now: datetime) -> int:
    return sum(1 for r in settings_of(camp)['runs']
               if (at := _runway.when(r.get('at'))) is not None and now - at < WINDOW)


_CALENDAR_WORDS = {'no_cadence': 'set how many posts a week in Limits',
                   'no_account': 'none of its accounts takes a text-only post',
                   'full': 'the next 7 days are filled',
                   'end_date': 'the end date leaves no room for another post',
                   'post_cap': 'the post cap leaves no room for another post'}


def _blocked(camp: dict, plan: dict, now: datetime) -> tuple[str, str] | None:
    """(code, plain words) when no run may start, else None. Reads the record only."""
    conf = settings_of(camp)
    if not conf['enabled']:
        return 'off', 'the switch is off'
    if camp.get('id') in _active:
        return 'drafting', 'a drafting run is going now'
    status = camp.get('state')
    if status in ('draft', 'proposed'):
        return 'draft', 'the campaign has not started'
    if status in ('done', 'dropped') or _autopilot._end_refusal(camp, now):
        return 'ended', 'the campaign has ended'
    if status != 'running':
        return 'held', 'the campaign is on hold'
    code = plan['code']
    if code:
        return code, _CALENDAR_WORDS[code]
    used = runs_used(camp, now)
    if used >= conf['runs_per_week']:
        return 'weekly_limit', f'this week’s run limit is used ({used} of {conf["runs_per_week"]})'
    last = conf['runs'][-1] if conf['runs'] else None
    at = _runway.when(last.get('at')) if last else None
    if last and at and last.get('status') in NO_RESULT and now - at < RETRY_WAIT:
        return 'retry_wait', 'the last run saved nothing; the next try is a day after it'
    return None


def engine_for(project: dict | None, camp: dict):
    """(agent record, engine, effort) for a run, or (None, code, words) when it cannot run."""
    if not project:
        return None, 'no_project', 'the campaign has no project'
    ref = drafting_agent_ref(project, camp)
    if not ref:
        return None, 'no_agent', 'no Desk agent is picked for this project'
    try:
        rec = _story._agent(ref, project)
        engine, effort = _engine_pick.apply(camp, project, rec, _story._resolve_engine(project, rec))
    except _engine_pick.EngineError as e:
        return None, 'engine', str(e)
    except Exception as e:   # a missing agent, or an engine that cannot be resolved
        return None, 'no_agent', str(e)
    assert rec is not None
    why = _engine_pick.availability_error(engine.provider, engine.model)
    if why:
        return None, 'allowance', why
    if not agent_runtime.supports_text_transform(
            agent_runtime.get_runtime(engine.provider), model=engine.model, effort=effort):
        return None, 'engine', f'{engine.provider} cannot run a call with every tool switched off'
    used = _weekly_usage(engine.provider)
    ceiling = state.CONFIG.get('engine_pace_ceiling_percent', 85)
    if used is not None and isinstance(ceiling, (int, float)) and used >= ceiling:
        return None, 'allowance', (f'{engine.provider} has used {used:g}% of its allowance '
                                   f'(no runs from {ceiling:g}%)')
    return rec, engine, effort


def _weekly_usage(provider: str) -> float | None:
    """The fullest allowance window Clayrune has a current reading for, or None."""
    try:
        readings = [(engine_pace_dispatch.provider_usage(provider) or {}).get(provider)]
        if provider == 'claude':
            from mc import claude_usage_source
            readings.append((claude_usage_source.read_usage_limits() or {}).get('five_hour'))
        seen = [r['utilization'] for r in readings
                if isinstance(r, dict) and isinstance(r.get('utilization'), (int, float))]
        return max(seen, default=None)
    except Exception as e:   # no reading is not a full allowance; an exhausted one is recorded apart
        _log(f'[desk_keep_ready] usage reading for {provider} failed: {e}', flush=True)
        return None


# -- the timer ------------------------------------------------------------------------

def _close_interrupted(store: dict) -> bool:
    changed = False
    for cid, camp in (store.get('campaigns') or {}).items():
        for run in settings_of(camp)['runs']:
            if run.get('status') == 'running' and _active.get(cid) != run.get('id'):
                run.update(status='interrupted', ended_at=now_iso())
                changed = True
    return changed


_pass: threading.Thread | None = None


def tick(load_projects) -> None:
    """The timer's entry. The pass and the notice run on their own thread, so a
    slow engine probe holds up no other check; a pass still going is left alone."""
    global _pass
    if _pass is not None and _pass.is_alive():
        return

    def work():
        from mc import desk_keep_ready_notice
        for step in (lambda: check(load_projects), desk_keep_ready_notice.check):
            try:
                step()
            except Exception as e:
                _log(f'[desk_keep_ready] pass failed: {type(e).__name__}: {e}', flush=True)

    _pass = threading.Thread(target=work, daemon=True, name='desk-keep-ready-pass')
    _pass.start()


def check(load_projects, now: datetime | None = None) -> None:
    """One pass. Starts runs on their own threads and returns at once."""
    if _desk.STORE_PATH is None:
        return
    with _claim_lock:
        with _desk._store_lock:
            store = _desk._read_store(strict=True)
            if _close_interrupted(store):
                _desk._write_store(store)
        wanted = [c for c in store['campaigns'].values()
                  if settings_of(c)['enabled'] and c.get('state') == 'running']
        if not wanted:
            return
        projects = {p.get('id'): p for p in load_projects() or []}
        for camp in wanted:
            try:
                _start(camp['id'], projects, now or datetime.now(timezone.utc))
            except Exception as e:
                _log(f'[desk_keep_ready] could not start a run for {camp.get("id")}: '
                     f'{type(e).__name__}: {e}', flush=True)


def _start(campaign_id: str, projects: dict, now: datetime) -> None:
    with _desk._store_lock:
        store = _desk._read_store(strict=True)
    camp = store['campaigns'].get(campaign_id)
    if camp is None or _blocked(camp, layout(store, camp, now), now):
        return
    project = projects.get(camp.get('project_id'))
    rec, engine, effort = engine_for(project, camp)      # outside the store lock: it probes the CLI
    if rec is None:
        return
    assert project is not None
    with _autopilot.send_lock, _desk._store_lock:
        # Read again: the person may have switched it off while the engine was checked.
        store = _desk._read_store(strict=True)
        camp = store['campaigns'].get(campaign_id)
        if camp is None:
            return
        plan = layout(store, camp, now)
        if _blocked(camp, plan, now):
            return
        run = {'id': 'kr-' + uuid.uuid4().hex[:10], 'at': now.isoformat(), 'status': 'running', 'posts': 0}
        camp['keep_ready']['runs'] = [*settings_of(camp)['runs'], run][-RUNS_KEPT:]
        _desk._write_store(store)
        _active[campaign_id] = run['id']
        context = copy.deepcopy((store, camp, plan['slots']))
    job = _draft.Job(campaign_id, run['id'], project, rec, engine, effort, *context)
    _spawn(lambda: _execute(job))


def _execute(job) -> None:
    status, posts, error = 'failed', 0, ''
    try:
        status, posts, error = _draft.run(job, _still_open)
    except Exception as e:
        error = str(e)[:300] or type(e).__name__
        _log(f'[desk_keep_ready] drafting for {job.campaign_id} failed: {type(e).__name__}: {e}', flush=True)
    finally:
        _finish(job.campaign_id, job.run_id, status, posts, error)


def _still_open(store: dict, job, slots: list, now: datetime) -> tuple[list, str]:
    """(the slots of `slots` that may still be saved, why none) — asked under the store lock."""
    camp = store['campaigns'].get(job.campaign_id)
    if camp is None:
        return [], 'the campaign was deleted while drafting'
    if not settings_of(camp)['enabled']:
        return [], 'it was switched off while drafting'
    if camp.get('state') != 'running' or _autopilot._end_refusal(camp, now):
        return [], 'the campaign stopped while drafting'
    if camp.get('project_id') != job.project['id']:
        return [], 'the campaign moved to another project while drafting'
    plan = layout(store, camp, now)
    if plan['code']:
        return [], _CALENDAR_WORDS[plan['code']]
    cal, days, kept = plan['calendar'], list(plan['days']), []
    for slot in slots:
        at = _runway.when(slot['at'])
        assert at is not None          # the server wrote it
        day = cal.offset(at)
        if (at <= now or slot['account_id'] not in plan['accounts'] or day < plan['first']
                or (plan['last'] is not None and day > plan['last']) or not cal.has_room(day, days)):
            continue
        days.append(day)
        kept.append(slot)
        if len(kept) >= plan['left']:
            break
    return kept, '' if kept else 'the calendar changed while drafting'


def _finish(campaign_id: str, run_id: str, status: str, posts: int, error: str) -> None:
    try:
        with _autopilot.send_lock, _desk._store_lock:
            store = _desk._read_store(strict=True)
            camp = store['campaigns'].get(campaign_id)
            for run in settings_of(camp)['runs']:
                if run.get('id') == run_id:
                    run.update(status=status, posts=posts, ended_at=now_iso())
                    if error:
                        run['error'] = error[:300]
                    _desk._write_store(store)
    except Exception as e:   # the record stays `running`; the next pass closes it as interrupted
        _log(f'[desk_keep_ready] could not record run {run_id}: {type(e).__name__}: {e}', flush=True)
    finally:
        if _active.get(campaign_id) == run_id:
            del _active[campaign_id]


# -- what the campaign screen says ------------------------------------------------------

def _result(run: dict) -> str:
    posts, error = run.get('posts') or 0, run.get('error') or ''
    status = str(run.get('status'))
    if status == 'drafted':
        return f'{posts} {"post" if posts == 1 else "posts"}'
    return {'running': 'drafting now', 'empty': 'no usable post came back',
            'interrupted': 'cut off by a restart', 'stopped': f'nothing saved, {error}',
            'failed': f'failed ({error})' if error else 'failed'}.get(status, status)


def status(campaign_id: str, project: dict | None = None, now: datetime | None = None,
           *, camp_project=None) -> dict | None:
    """The campaign screen's line and settings. Reads only. `camp_project(project_id)`
    loads the project, so the engine can be checked when a run is due."""
    now = now or datetime.now(timezone.utc)
    with _desk._store_lock:
        store = _desk._read_store()
    camp = store['campaigns'].get(campaign_id)
    if camp is None:
        return None
    conf, plan = settings_of(camp), layout(store, camp, now)
    blocked = _blocked(camp, plan, now)
    if blocked is None:
        if project is None and camp_project:
            project = camp_project(camp.get('project_id'))
        rec, code, words = engine_for(project, camp)
        if rec is None:
            blocked = (str(code), str(words))
    used = runs_used(camp, now)
    # The count people can check on the calendar. `days_ready` stops at the first day with
    # room, so posts dated after an open tomorrow would read "0 days" beside them.
    dated = plan['dated']
    last = conf['runs'][-1] if conf['runs'] else None
    ready = f'{dated or "No"} {"post" if dated == 1 else "posts"} dated in the next {_runway.HORIZON} days.'
    parts = [ready if conf['enabled'] else f'Off. {ready}']
    if last:
        at = _runway.when(last.get('at'))
        day = f'{at.astimezone(_runway._zone()):%d %b}'.lstrip('0') if at else 'unknown'
        parts.append(f'Last run {day}: {_result(last).rstrip(".")}.')
    if conf['enabled']:
        left = max(0, conf['runs_per_week'] - used)
        parts.append(f'{left} of {conf["runs_per_week"]} runs left this week.')
        if blocked is None:
            parts.append('Drafting starts within a few minutes.')
        elif blocked[0] == 'drafting':
            parts.append('Drafting now.')
        elif blocked[0] == 'full':
            parts.append('Nothing to draft yet.')
        else:
            parts.append(f'Not drafting: {blocked[1].rstrip(".")}.')
    return {'enabled': conf['enabled'], 'runs_per_week': conf['runs_per_week'], 'runs_used': used,
            'days_ready': plan['days_ready'], 'dated': dated, 'code': blocked[0] if blocked else None,
            'last_run': copy.deepcopy(last), 'line': ' '.join(parts)}
