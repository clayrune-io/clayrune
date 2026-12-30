"""Link transcript-only backfill rows using their recorded predecessors."""
from __future__ import annotations

from collections.abc import Callable

from mc import identity, off_record
from mc.agent_timeline_transcripts import Transcript

Alias = tuple[str, str]


def join_fragments(clusters: dict[Alias, list[dict]], aliases: dict[Alias, Alias],
                   sources: dict[Alias, list[Alias]], registry: dict, agent: str,
                   read: Callable[[str, str], Transcript | None]) -> dict[Alias, list[dict]]:
    parents = {group: group for group in clusters}
    concrete = {group for group, rows in clusters.items()
                if any(row.get('session_id') or not row.get('synthesized') for row in rows)}

    def root(group: Alias) -> Alias:
        while parents[group] != group:
            group = parents[group]
        return group

    # The newest successor wins when an opening was retried. A handoff between
    # two independently logged chats never combines those conversations.
    edges: dict[Alias, Alias] = {}
    for group, rows in sorted(clusters.items(), key=lambda group_rows: group_rows[1][-1].get('ts') or ''):
        latest = rows[-1]
        persona = next((r['character'] for r in reversed(rows) if r.get('character')), None)
        if identity.resolve_identity(persona, latest.get('source') or '')['key'] != agent:
            continue
        if any(off_record.is_off_record(row, registry) for row in rows):
            continue
        for source in sources[group]:
            transcript = read(*source)
            if transcript is None or transcript.predecessor is None:
                continue
            prior = aliases.get(transcript.predecessor)
            if prior is not None and prior != group:
                if prior in concrete and group in concrete:
                    continue
                edges[prior] = group

    for prior, successor in edges.items():
        head, previous = root(successor), root(prior)
        if previous == head or (previous in concrete and head in concrete):
            continue
        if previous in concrete:
            previous, head = head, previous
        parents[previous] = head

    merged: dict[Alias, list[dict]] = {}
    for group, rows in clusters.items():
        merged.setdefault(root(group), []).extend(rows)
    return merged
