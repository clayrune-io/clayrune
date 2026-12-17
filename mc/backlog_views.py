"""Backlog rows for the dashboard's project and cross-project lists."""

from typing import Any


_LIST_FIELDS = (
    'id', 'key', 'num', 'text', 'priority', 'status', 'source', 'updated_at',
    'agent_status', 'agent_activity', 'github_issue_number', 'proposed_by', 'links',
)


def list_rows(backlog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Full text supports inline editing and local search. Outgoing links let
    # the dashboard derive reverse links and count them without fetching peers.
    return [
        {
            **{key: item[key] for key in _LIST_FIELDS if key in item},
            'notes_count': len(item.get('notes') or []),
            'attachments_count': len(item.get('attachments') or []),
            'detail_pending': True,
        }
        for item in backlog
    ]


def find_item(project: dict[str, Any] | None, item_id: str) -> dict[str, Any] | None:
    return next((item for item in (project or {}).get('backlog', [])
                 if item.get('id') == item_id), None)
