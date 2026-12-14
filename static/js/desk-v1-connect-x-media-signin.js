// The saved X account owns the provider grant. Only a deliberate sign-in click starts OAuth.
export function xReconnectHTML(variant, account, granted) {
  const signin = window.DeskV1AccountSignin;
  if (variant?.route_id !== 'x-oauth' || !account?.id || !signin) return '';
  const ch = { id: account.id, platform: 'x' };
  const facet = { id: 'api', key: 'reauth', mediaReconnect: true };
  const status = granted === true ? 'The saved X sign-in includes upload access.'
    : granted === false ? 'The saved X sign-in lacks upload access.' : 'Upload access is unconfirmed for this X sign-in.';
  return `<section data-x-media-reconnect><strong>X sign-in</strong>
    <p>${status} Sign in here to authorize uploads at X. The switches control Desk permissions.</p>
    ${signin.html(ch, facet, true)}${signin.html(ch, facet)}</section>`;
}

export function bindXReconnect(root, account, repaint, reload) {
  const row = root.querySelector('[data-x-media-reconnect]');
  if (!row) return;
  const refresh = () => { if (row.isConnected) reload(); };
  window.DeskV1AccountSignin.bind(row, { id: account.id, platform: 'x' }, repaint, null, true, refresh);
}
