// The root keeps its normal Clayrune history entry. Only windows launched on
// top of that root need extra entries. Keeping the caller mounted preserves
// its Settings section, directory scroll position, and focused row.
const stack = [];
let pending = null;

export function openOverPhoneCaller(modalId, source, launch) {
  const caller = source?.closest('.modal-window')?.dataset.modalId;
  if (window.innerWidth > 960 || !caller || !modalId) return launch();

  const item = { modalId, caller, source };
  pending = item;
  const result = launch();
  if (pending === item && openModals.has(modalId)) openedPhoneChild(modalId);
  const clear = () => { if (pending === item) pending = null; };
  Promise.resolve(result).then(clear, clear);
  return result;
}

export function openedPhoneChild(modalId) {
  const active = stack.at(-1);
  if (stack.some(item => item.modalId === modalId)) return true;
  const item = pending?.modalId === modalId ? pending : null;
  if (!item && (!active || !modalId.startsWith('__') || modalId === '__settings'
      || modalId === active.caller || focusedModalId !== modalId)) return false;

  stack.push(item || { modalId, caller: active.modalId });
  if (item) pending = null;
  history.pushState({ mc: 'grouped-menu-child' }, '');
  return true;
}

export function closePhoneChild(modalId) {
  const item = stack.at(-1);
  if (item?.modalId !== modalId) return;
  stack.pop();
  if (openModals.has(item.caller)) focusModal(item.caller);
  if (item.source?.isConnected) item.source.focus({ preventScroll: true });
  else if (item.source?.dataset.destination) {
    openModals.get(item.caller)?.element.querySelector(`[data-destination="${item.source.dataset.destination}"]`)?.focus({ preventScroll: true });
  }
  if (!item.popped) {
    const extra = item.project ? Number(_mcConvHistoryActive) + Number(_mcResumeHistoryActive) : 0;
    if (item.project) { _mcConvHistoryActive = false; _mcResumeHistoryActive = false; }
    _mcUnwindHistory(1 + extra);
  }
}

export function popPhoneChild() {
  const item = stack.at(-1);
  if (!item) return false;
  if (item.project && (_mcConvHistoryActive || _mcResumeHistoryActive)) return false;
  item.popped = true;
  closeModalById(item.modalId);
  return true;
}

export function pushPhoneProject(modalId) {
  const active = stack.at(-1);
  if (!active || !modalId || active.modalId === modalId) return false;
  stack.push({ modalId, caller: active.modalId, project: true });
  history.pushState({ mc: 'grouped-menu-child' }, '');
  return true;
}

export const phoneChildIsProject = () => !!stack.at(-1)?.project;

export function backFromPhoneChild(modalId) {
  if (stack.at(-1)?.modalId !== modalId) return false;
  history.back();
  return true;
}
