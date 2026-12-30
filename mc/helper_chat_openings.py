"""Recognize historical Clayrune helper transcripts from their opening text."""

# These are openings emitted by Clayrune's own prompts. Generic instructions
# such as “You are ...” also occur in human chats and are not evidence here.
_OPENINGS = (
    'You are a project-memory scribe. Below is a full agent session transcript',
    'This is ONE CHUNK of a longer agent session transcript.',
    'Below are ordered partial notes from consecutive chunks of one agent',
    'PREVIOUS is the running summary of an IN-PROGRESS agent session',
    'You are the memory-condense decider (SPEC Leg C).',
    'You are the Phase 4 Distiller extraction model.',
    'You are the Phase 4 SKILL.md proposal generator.',
    'You are the Phase 4 EXPLORATION.md generator.',
    'You are the Phase 4 PREFERENCE.md generator.',
    'You are the Phase 4 exploration→skill REFRAME generator.',
    'You are generating a STATUS HEARTBEAT for ONE project in a multi-project dashboard.',
    'You are generating a project profile for a dashboard.',
    'You are drafting a Clayrune WORKFLOW definition from a human',
)


def is_helper_opening(text: str) -> bool:
    return text.lstrip().startswith(_OPENINGS)
