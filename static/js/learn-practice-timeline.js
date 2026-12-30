// Browser-only projection of the same practice sessions used by Classic.
// The IDs and pagination keys match /agent-timeline.
export function practiceMain(sessions, agent) {
  const eligible = sessions.filter(s => s.ref === agent && s.conversation !== 'thread' && s.conversation !== 'run');
  return eligible.find(s => s.conversation === 'main') ||
    eligible.sort((a, b) => (b.lastAt || '').localeCompare(a.lastAt || ''))[0];
}

function projectTopic(record, row, run, isMain) {
  const id = record.session_id;
  const start = Date.parse(record.started_at) / 1000;
  const last = Date.parse(row.ts || record.started_at) / 1000;
  const items = record.log_lines.flatMap((line, index) => {
    const text = line.trim();
    if (!text || /^\[background-job:/.test(text)) return [];
    const prompt = text.match(/^> [^:\n]+: ([\s\S]*)$/);
    return [{
      id: String(index).padStart(6, '0'), session: id, topic_id: id,
      who: run && index === 0 ? 'task' : prompt && !prompt[1].startsWith('[dispatched agent finished]')
        ? 'human' : 'agent',
      text: prompt ? prompt[1] : text, time: (record.log_line_ts[index] ?? start) + index / 100000,
      needs_reply: false,
    }];
  });
  const label = row.label.trim().replace(/\s+/g, ' ');
  const title = isMain ? 'Main chat' : (label.slice(0, 60).trimEnd() + (label.length > 60 ? '…' : '') || 'Conversation');
  const topic = {
    id, session: id, native_id: record.claude_session_id, provider: record.provider, title,
    live: record.process_alive, working: record.status === 'running', waiting: !!record.waiting_for_question,
    run, time: Math.max(last, items.at(-1)?.time ?? start), step: '', custom_title: false,
  };
  if (topic.waiting && items.length) items.at(-1).needs_reply = true;
  return { topic, items: items.map(item => ({ ...item, topic_title: title })) };
}

const keyOf = item => [item.time, item.session, item.id];
function compare(a, b) {
  for (let i = 0; i < a.length; ++i) {
    if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1;
  }
  return 0;
}

const pages = new Map();
let pageSequence = 0;
export const resetPracticeTimeline = () => pages.clear();

export function practiceTimeline(params, records, rows, sessions) {
  const agent = params.get('agent');
  const scoped = params.get('topic') || '';
  const exact = params.get('run') || '';
  const limit = params.get('limit') ?? '40';
  const raw = params.get('before');
  let before;
  try { before = raw ? JSON.parse(raw) : null; }
  catch { return { status: 400, body: { error: 'Invalid timeline pagination.' } }; }
  if (!agent || agent.length > 160) return { status: 400, body: { error: 'An agent identity is required.' } };
  if (!/^[+-]?\d+$/.test(limit) || (raw && (!Array.isArray(before) || before.length !== (scoped ? 3 : 4)
      || !Number.isFinite(before[0]) || before.slice(1).some(part => typeof part !== 'string')))) {
    return { status: 400, body: { error: 'Invalid timeline pagination.' } };
  }
  const main_id = practiceMain(sessions, agent)?.sid || '';
  const topics = [], threads = [], feed = [];
  for (const record of records) {
    if (record.identity?.key !== agent) continue;
    const run = !!record.spawned_by_session_id;
    const isMain = record.session_id === main_id;
    if (run && record.session_id !== exact) continue;
    const row = rows.find(row => row.mc_session_id === record.session_id);
    if (!row) continue;
    const { topic, items } = projectTopic(record, row, run, isMain);
    topics.push(topic);
    if (scoped ? scoped === topic.id : isMain) feed.push(...items);
    if (!isMain && !run) {
      const latest = items.at(-1);
      threads.push({ ...topic, id: 'thread:' + topic.id, kind: 'thread', topic_id: topic.id,
        message_count: items.length, latest_line: latest?.text.split('\n')[0].slice(0, 240) || '', who: latest?.who || '' });
    }
  }
  const rankTopics = (a, b) => Number(b.waiting) - Number(a.waiting) || Number(b.working) - Number(a.working)
    || b.time - a.time || b.id.localeCompare(a.id);
  topics.sort(rankTopics);
  threads.sort(rankTopics);
  const size = Math.max(1, Math.min(100, Number(limit)));
  let token = before?.[3];
  const scope = JSON.stringify([agent, main_id]);
  const now = Date.now();
  const saved = pages.get(token);
  if (before && !scoped && (!saved || saved.scope !== scope || now - saved.at > 1800000)) {
    return { status: 409, body: { error: 'The feed changed. Reload the newest messages to continue.', code: 'feed_expired' } };
  }
  const order = saved?.order || new Map(threads.map(card => [card.id, card.time]));
  const ranked = feed.map(item => [keyOf(item), item]);
  if (!scoped) for (const card of threads) {
    if (order.has(card.id)) ranked.push([[order.get(card.id), card.session, card.id], card]);
  }
  const older = before ? ranked.filter(([key]) => compare(key, before.slice(0, 3)) < 0) : ranked;
  older.sort(([a], [b]) => compare(b, a));
  const items = older.slice(0, size).map(([, item]) => item);
  let next_cursor = null;
  if (older.length > size) {
    next_cursor = [...older[size - 1][0]];
    if (!scoped) {
      token ||= String(++pageSequence);
      pages.delete(token);
      pages.set(token, { scope, order, at: now });
      if (pages.size > 128) pages.delete(pages.keys().next().value);
      next_cursor.push(token);
    }
  }
  return { body: { main_id, topics, threads, items, next_cursor } };
}
