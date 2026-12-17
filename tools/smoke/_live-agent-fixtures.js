// Live smokes may mutate only sessions created by their own fresh dispatches.
export async function liveAgentFixtures(base, projectId, fetcher = fetch) {
  const prefix = `/api/project/${projectId}/agent`;
  const api = async (path, body) => {
    const response = await fetcher(base + prefix + path, body ? {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Origin: base },
      body: JSON.stringify(body),
      redirect: 'error',
    } : {});
    if (!response.ok) throw new Error(`${path} failed (HTTP ${response.status})`);
    return response.json();
  };
  const [status, log] = await Promise.all([api('/status'), api('/log?view=list')]);
  if (!Array.isArray(status?.sessions) || !Array.isArray(log)) {
    throw new Error('Cannot verify smoke ownership: live or saved session list is missing');
  }
  const prior = new Set([...status.sessions, ...log].map(row => row.session_id));
  const owned = new Set();

  function recordDispatch(reply) {
    const sid = reply?.session_id;
    if (reply?.ok !== true || typeof sid !== 'string' || !sid.trim()) {
      throw new Error('Dispatch did not return a successful session ID');
    }
    if (reply.reopened_lead || prior.has(sid) || owned.has(sid)) {
      throw new Error(`Dispatch returned an existing session ${sid}; refusing smoke send or stop`);
    }
    owned.add(sid);
    return sid;
  }

  return {
    recordDispatch,
    owns: sid => owned.has(sid),
    ids: () => [...owned],
    status: () => api('/status'),
    // Agent-sourced dispatch skips the dashboard's persistent lead reuse.
    dispatch: async ({ task, model }) => recordDispatch(await api('/dispatch', { task, model, source: 'agent' })),
    async stop(sid) {
      if (!owned.has(sid)) throw new Error(`Refusing to stop unowned session ${sid}`);
      const reply = await api('/stop', { session_id: sid });
      if (reply?.ok !== true) throw new Error(`Stop refused for smoke session ${sid}`);
    },
  };
}

export const agentMutationPath = /\/agent\/(dispatch|send|interrupt|stop)\/?$/;
