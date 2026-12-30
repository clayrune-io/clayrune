"""Main feed paging with fixed card positions for each pagination walk."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import re
from time import monotonic
from uuid import uuid4


class ExpiredFeed(ValueError):
    pass


def sort_key(item: dict) -> tuple[float, str, str]:
    return item['time'], item['session'], item['id']


def plain_line(text: str) -> str:
    text = re.sub(r'(?ms)^\s*```.*?^\s*```[^\S\n]*?', '', text)
    text = re.sub(r'!?\[([^\]\n]*)\]\([^\n)]*\)', r'\1', text)
    line = next((line.strip() for line in text.splitlines() if line.strip()), '')
    line = re.sub(r'^\s*(?:#{1,6}\s+|[-*>]\s+)+', '', line)
    return ' '.join(re.sub(r'<[^>\n]*>|\*\*|__|`', '', line).split())[:240]


def thread_card(topic: dict, messages: list[dict]) -> dict:
    newest = max(messages, key=sort_key, default={})
    sid = topic['id']
    return {**topic, 'kind': 'thread', 'id': f'thread:{sid}', 'topic_id': sid,
            'message_count': len(messages), 'latest_line': plain_line(newest.get('text', '')),
            'who': newest.get('who', '')}


@dataclass
class Snapshot:
    scope: tuple[str, str, str]
    cards: dict[str, float]
    touched: float


class FeedPages:
    """Reuse a card order for a cursor while polling the newest feed separately."""

    def __init__(self) -> None:
        self.snapshots: OrderedDict[str, Snapshot] = OrderedDict()

    def page(self, scope: tuple[str, str, str], messages: list[dict], cards: list[dict],
             limit: int, before: tuple | None) -> tuple[list[dict], list | None]:
        now = monotonic()
        key = before[3] if before else ''
        order = {card['id']: card['time'] for card in cards}
        if before:
            snap = self.snapshots.get(key)
            if snap is None or snap.scope != scope or now - snap.touched > 1800:
                raise ExpiredFeed('The feed changed. Reload the newest messages to continue.')
            order = snap.cards
        ranked = [(sort_key(item), item) for item in messages]
        ranked.extend(((order[card['id']], card['session'], card['id']), card)
                      for card in cards if card['id'] in order)
        if before:
            ranked = [pair for pair in ranked if pair[0] < before[:3]]
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        if len(ranked) <= limit:
            return [item for _, item in ranked], None
        if not key:
            key = next((token for token, snap in reversed(self.snapshots.items())
                        if snap.scope == scope and snap.cards == order and now - snap.touched <= 1800), '')
            key = key or uuid4().hex
        self.snapshots[key] = Snapshot(scope, order, now)
        self.snapshots.move_to_end(key)
        while len(self.snapshots) > 128:
            self.snapshots.popitem(last=False)
        return [item for _, item in ranked[:limit]], [*ranked[limit - 1][0], key]
