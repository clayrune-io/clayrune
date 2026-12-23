"""GET /api/system/usage/background: background calls and unexplained vendor
use, for the Usage report (dac7c0e5; mc/run_ledger_report.py)."""
from __future__ import annotations

from pathlib import Path

from flask import Blueprint, jsonify, request

from mc import human_only_gate, run_ledger_report
from mc.usage_breakdown_store import UsageBreakdownStore, db_path_for


def create_blueprint(data_root: Path) -> Blueprint:
    bp = Blueprint('run_ledger', __name__)

    @bp.route('/api/system/usage/background', methods=['GET'])
    def usage_background():
        days = request.args.get('days', default=7, type=int)
        return jsonify(run_ledger_report.report(
            UsageBreakdownStore(db_path_for(data_root)), days=max(1, min(days, 90)),
            include_incognito=human_only_gate.is_human_reader()))

    return bp
