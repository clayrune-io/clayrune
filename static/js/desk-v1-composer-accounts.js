const store = () => window.DeskV1Store.state();
const channels = () => window.DeskV1ComposerChannels;

// Older demo accounts omit connected. Live rows always carry a boolean.
export const connected = (channel) => channel.connected !== false;

// Keep an existing destination visible when its connection has since lapsed.
export function accounts(draft) {
  const existing = new Set(channels().versions(draft.fam).map((version) => version.channelId));
  return store().channels.filter((channel) => connected(channel) || existing.has(channel.id));
}

export function mountAccounts(host, draft, change) {
  host.onclick = (event) => {
    const button = event.target.closest('[data-composer-channel]');
    if (!button || button.disabled) return;
    const id = button.dataset.composerChannel;
    if (draft.selected.has(id)) draft.selected.delete(id); else draft.selected.add(id);
    change(id);
    host.querySelector(`[data-composer-channel="${CSS.escape(id)}"]`)?.focus({ preventScroll: true });
  };
  let previous = '';
  return () => {
    const html = channels().pickerHTML(accounts(draft), draft);
    if (html === previous) return;
    previous = html;
    host.innerHTML = html;
  };
}
