// Phone viewport reports can reach the fixture before a lesson starts or
// after it ends. They do not change project data. Each smoke still checks
// every request on the wire for practice identifiers.
export function serverWrites(h) {
  return h.server.calls.filter(({ method, path }) =>
    method !== 'GET' && method !== 'HEAD' && !(method === 'POST' && path === '/api/diag/viewport'));
}
