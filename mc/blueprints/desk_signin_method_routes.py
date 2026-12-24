"""Human-only edit of the sign-in method on one saved social account."""
from flask import Blueprint, jsonify, request

from mc.blueprints.secrets_routes import _require_human_passcode
from mc.core import _log
from mc.desk_connect import signin_method_edit
from mc.desk_connect.browser_setup import SetupError
from mc.unattended import is_unattended_caller

bp = Blueprint('desk_signin_method_routes', __name__)

_URL = '/api/desk/connect/signin-method/<account_id>'


@bp.route(_URL, methods=['GET'])
def view(account_id: str):
    try:
        return jsonify(signin_method_edit.view(account_id))
    except SetupError as e:
        return jsonify(error=str(e), code=e.code), e.status


@bp.route(_URL, methods=['POST'])
def save(account_id: str):
    if is_unattended_caller():
        return jsonify(error='this action needs a human: an unattended agent session '
                             'cannot change how an account signs in', code='human_required'), 403
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    refusal = _require_human_passcode(data)
    if refusal is not None:
        return refusal
    try:
        method = signin_method_edit.clean(data.get('signin_method'))
        return jsonify(signin_method_edit.update(account_id, method, data.get('revision')))
    except SetupError as e:
        return jsonify(error=str(e), code=e.code), e.status
    except Exception as e:
        _log(f'[desk_connect] sign-in method save failed: {type(e).__name__}', flush=True)
        return jsonify(error='could not save; see the server log', code='failed'), 500
