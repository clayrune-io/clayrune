"""Codex on an OpenAI API key: status and settings (docs/CODEX_KEY_BILLING_SPEC.md).

    GET  /api/codex-key/status     settings, window, spend, running and recent runs, prices;
                                   ?session_id= adds what that chat has cost
    PUT  /api/codex-key/settings   any of enabled, cap_usd, secret_name, max_runs, prices
    POST /api/codex-key/retry      clear a halt ("Try again")
    POST /api/codex-key/restart-count   begin a new spend record in place of a missing or
                                   damaged one; the status says `can_restart_count` when it applies

No route returns or accepts a key. The settings hold the vault entry's NAME; the
key itself is saved through Settings > Secrets and read server-side at each run.

Whatever can lead to more spending needs the re-typed dashboard passcode:
`budget.passcode_reasons` names those changes and `budget.save_settings` checks
them again, so this file is not the only gate. Lowering the cap or turning the
feature off needs none. An unattended agent may read the status and nothing else.
"""
from flask import Blueprint, jsonify, request

from mc import codex_key_billing as billing
from mc import codex_key_budget as budget
from mc.blueprints.secrets_routes import _require_human_passcode
from mc.unattended import is_unattended_caller

bp = Blueprint('codex_key_routes', __name__)


def wire(data_dir) -> None:
    budget.wire(data_dir)


def start_up() -> None:
    billing.start_up()


def _unattended_refusal():
    return jsonify({'error': 'this action needs a human; an unattended agent session cannot '
                             'change how Codex runs are paid for'}), 403


@bp.get('/api/codex-key/status')
def codex_key_status():
    out = billing.status()
    session_id = request.args.get('session_id')
    if session_id:
        out['session'] = {'session_id': session_id, 'cost_usd': budget.session_cost(session_id),
                          'running': any(r['session_id'] == session_id for r in out['running'])}
    return jsonify(out)


@bp.put('/api/codex-key/settings')
def codex_key_put_settings():
    if is_unattended_caller():
        return _unattended_refusal()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'send the settings as a JSON object'}), 400
    change = {k: v for k, v in data.items() if k != 'passcode'}
    problem = budget.check_settings(change)
    if problem:
        return jsonify({'error': problem}), 400
    try:
        current = budget.load_settings()
    except budget.Unreadable:
        current = None
    reasons = budget.passcode_reasons(
        current, {**(current or budget.default_settings()), **change})
    confirmed = bool(reasons or data.get('passcode'))
    if confirmed:
        refusal = _require_human_passcode(data)
        if refusal is not None:
            return refusal
    try:
        budget.save_settings(change, confirmed=confirmed)
    except PermissionError as e:        # the stored settings changed since they were read
        return jsonify({'error': str(e)}), 409
    except (budget.Unreadable, OSError) as e:
        return jsonify({'error': f'the settings could not be saved: {type(e).__name__}'}), 500
    return jsonify(billing.status())


@bp.post('/api/codex-key/retry')
def codex_key_retry():
    if is_unattended_caller():
        return _unattended_refusal()
    refusal = _require_human_passcode(request.get_json(silent=True) or {})
    if refusal is not None:
        return refusal
    try:
        budget.clear_halt()
    except budget.Unreadable as e:
        return jsonify({'error': f'{e}'}), 409
    except OSError as e:
        return jsonify({'error': f'the stop could not be cleared: {type(e).__name__}'}), 500
    return jsonify(billing.status())


@bp.post('/api/codex-key/restart-count')
def codex_key_restart_count():
    if is_unattended_caller():
        return _unattended_refusal()
    refusal = _require_human_passcode(request.get_json(silent=True) or {})
    if refusal is not None:
        return refusal
    try:
        message, kept = budget.restart_count(confirmed=True)
    except ValueError as e:
        return jsonify({'error': str(e)}), 409
    except OSError as e:
        return jsonify({'error': 'the spend record could not be opened or replaced, so nothing '
                                 f'was changed: {type(e).__name__}'}), 500
    return jsonify({**billing.status(), 'message': message, 'kept_file': kept})
