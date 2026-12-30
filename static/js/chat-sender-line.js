// An agent that starts another one opens its message with who it is, such as
// "From Dave (some_project session 4ad1d0337775), 2026-12-30." Every such chat
// would get the same title, so titles skip that line. The message keeps it.
// Python twin: `without_sender` in mc/agent_timeline_transcripts.py.
const SENDER = /^From [^(\n]{1,40} \([^)\n]{0,80}\bsession [^)\n]{1,40}\)(?:,? \d{4}-\d{2}-\d{2})?[.,:]?\s+(?=\S)/;

export const withoutSender = text => String(text || '').replace(SENDER, '');
