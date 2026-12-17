// A browser-tab snapshot is display data only. The live caches still own
// resume, Stop, Hide and memory controls.
const prefix = 'mc_project_chat_preview_v1:';
const opening = new Map();

export function beginChatList(projectId) {
  let previous;
  try { previous = JSON.parse(sessionStorage.getItem(prefix + projectId)); }
  catch { /* Storage is optional, including in private browsing. */ }
  opening.set(projectId, { previous, pending: new Set(['conv', 'log']) });
}

export function finishChatSource(projectId, source, rows) {
  const record = opening.get(projectId);
  const wasPending = record?.pending.delete(source);
  if (!rows) return wasPending;
  if (record) record[source] = true;
  try {
    const key = prefix + projectId;
    const saved = JSON.parse(sessionStorage.getItem(key)) || {};
    saved[source] = rows.filter(row => !(row.incognito || row.off_record || row.redacted))
      .slice(0, 150).map(row => ({
        ...row, live: false, waiting_for_question: false, waiting_for_plan_approval: false,
        status: row.status === 'running' ? 'interrupted' : row.status,
      }));
    sessionStorage.setItem(key, JSON.stringify(saved));
  } catch { /* A disabled or full cache must not affect a successful read. */ }
}

export function chatListSnapshot(projectId, conv, log) {
  const record = opening.get(projectId);
  if (!record) return null;
  const { previous, pending } = record;
  if (record.conv && record.log) {
    opening.delete(projectId);
    return null;
  }
  return {
    conv: record.conv ? conv : [], log: record.log ? log : [],
    oldConv: record.conv ? [] : previous?.conv,
    oldLog: record.log ? [] : previous?.log,
    loading: pending.size > 0,
  };
}
