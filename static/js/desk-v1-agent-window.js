// Window chrome and layout for the thread owned by the persistent agent bar.
import { appendTurn as appendFill } from './desk-v1-post-fill.js';
import { renderAgentText } from './desk-v1-agent-window-markdown.js';
import { mountSheet, SHEET_GAP } from './desk-v1-agent-window-sheet.js';
import { isDetached, frameFor, afterMove } from './desk-v1-agent-window-detach.js';
import { mountStack } from './desk-v1-agent-window-stack.js';

(function () {
  const key = 'desk-window:agent-chat';
  const actions = [
    '[data-home-new-post=""]', '[data-composer-review]', '[data-composer-save]', '[data-composer-storyboard]', '[data-act-primary]', '[data-publish-now]',
    '[data-approve-bounds]', '[data-writer-save]', '[data-campaign-only]',
    '.desk-v1-popup-content :is(.btn-add, button[type="submit"])',
    '#desk-v1-crumb-tools .btn-add', '[data-cal-tray-save]', '[data-reapproval-goto]', '[data-map-start-btn]', '[data-composer-open-review]',
  ].join(', ');
  const block = (x, y, w, h) => ({ left: x, top: y, right: x + w, bottom: y + h });
  const overlaps = (a, b) => a.right > b.left && a.left < b.right && a.top < b.bottom && a.bottom > b.top;
  const clamp = (value, lo, hi) => Math.max(lo, Math.min(hi, value));
  const px = (value) => `${Math.round(value)}px`;
  const phoneSizeKey = 'desk-agent-chat-phone-height';

  function layer(element, trigger) {
    const parent = trigger.closest('dialog:modal') || document.body;
    element.setAttribute('popover', 'manual');
    parent.append(element);
    element.showPopover();
  }

  function mount(shell, bar, callbacks) {
    const desk = shell.closest('.modal-window');
    const body = shell.querySelector('.desk-v1-body');
    const win = document.createElement('div');
    win.className = 'modal-window desk-v1-agent-window';
    win.dataset.modalId = '__desk-agent-chat';
    win.dataset.modalZoomKey = key;
    win.setAttribute('role', 'dialog');
    win.setAttribute('aria-labelledby', 'desk-agent-window-name');
    win.innerHTML = `
      <div class="desk-v1-agent-window-content">
        <header class="desk-v1-agent-window-header" data-modal-drag-handle>
          <span data-chat-face aria-hidden="true"></span><strong id="desk-agent-window-name" data-chat-name>Desk agent</strong>
          <button type="button" data-chat-change aria-label="Change Desk agent" aria-haspopup="listbox" aria-expanded="false">Change</button>
          <button type="button" data-chat-expand aria-pressed="false"></button>
          <div class="desk-v1-agent-window-zoom">
            <button type="button" data-chat-smaller aria-label="Zoom out">A−</button>
            <span data-chat-zoom></span>
            <button type="button" data-chat-larger aria-label="Zoom in">A+</button>
          </div>
          <button type="button" data-chat-close aria-label="Close Desk chat" title="Close Desk chat">×</button>
        </header>
        <div class="desk-v1-agent-window-thread" role="region" aria-label="Conversation history" tabindex="0"></div>
        <div class="desk-v1-agent-window-about" data-chat-about hidden><span data-chat-topic></span><button type="button" data-chat-clear aria-label="Clear message context">×</button></div>
        <div class="desk-v1-agent-window-status" data-chat-feedback hidden><span role="status" data-chat-status></span><button type="button" data-chat-retry hidden>Retry</button></div>
        <form class="desk-v1-agent-window-form">
          <textarea rows="1" maxlength="2000" autocomplete="off" data-chat-input aria-label="Message the Desk agent"></textarea>
          <button type="submit" data-chat-send>Send</button>
        </form>
      </div>`;
    const content = win.firstElementChild;
    const sheet = mountSheet(win, () => layout());
    const history = content.querySelector('[role="region"]');
    const stack = mountStack(win, desk, history);
    const el = (name) => content.querySelector(`[data-chat-${name}]`);
    const input = el('input');
    const grow = window.DeskV1AgentField.mount(input, (value) => callbacks.draft(value));
    window.DeskV1AgentField.bindSend(input, el('send'), callbacks.state);
    const attach = window.DeskV1AgentAttach?.mount({ form: win.querySelector('form'), input, chipsAfter: content.querySelector('[data-chat-feedback]'), drop: content, state: callbacks.state });
    const listeners = new AbortController();
    const listen = { signal: listeners.signal };
    let geometry = window._getModalPref(key) || {};
    let mobileHeight;
    try { mobileHeight = Number(localStorage.getItem(phoneSizeKey)) || undefined; }
    catch { /* Storage is optional in a private browser. */ }
    let trigger, opened = false, frame, gesture, dragging, previousThread, previousPending, previousLine, previousStamp, lastLayout, reservedFor;
    let savedFocus;
    // Docked, the chat may not be moved below the bar; once it is being dragged or is
    // detached it may go anywhere on screen (null = no limit, see interactions.js).
    const free = () => innerWidth > 960 && (dragging || isDetached(geometry));
    win.__mcBottomLimit = () => (free() ? null : bar.getBoundingClientRect().top);
    window.attachModalInteractions(win, content, () => ({ left: 0, top: 0 }));
    win.addEventListener('wheel', (event) => { if (event.ctrlKey) event.stopPropagation(); });
    const zoom = () => parseFloat(content.style.fontSize) || 13;

    function changeZoom(delta) {
      const size = clamp(zoom() + delta, 8, 24);
      window.applyModalZoom(win, size);
      window._setModalZoom(key, size);
    }

    function activeWindow() {
      const native = [...document.querySelectorAll('dialog:modal')].at(-1);
      return native || [...document.querySelectorAll('.desk-v1-popup-window, .desk-v1-pv-overlay > *')]
        .findLast((element) => element.getClientRects().length) || desk;
    }

    // Another dashboard window has focus: stay on screen, but let it be in front.
    // A phone's windows are full-screen sheets, so there the chat goes with the Desk.
    function moveLayer(parent) {
      if (desk.classList.contains('focused')) stack.front(parent);
      else stack.back();
    }

    function actionRects(active, edge) {
      const bounds = (active === desk ? body : active).getBoundingClientRect();
      return [...active.querySelectorAll(actions)].filter((button) => !button.closest('[inert]') && button.getClientRects().length)
        .map((button) => button.getBoundingClientRect())
        .filter((rect) => rect.top < edge && overlaps(rect, bounds));
    }

    function avoid(left, top, width, height, edge, buttons, phone) {
      const blocked = buttons.filter((rect) => overlaps(block(left, top, width, height), rect));
      if (!blocked.length) return { left, top, height };
      if (!phone) {
        const sides = blocked.flatMap((rect) => [rect.left - width - 8, rect.right + 8])
          .filter((x) => x >= 0 && x + width <= innerWidth
            && !buttons.some((rect) => overlaps(block(x, top, width, height), rect)))
          .sort((a, b) => Math.abs(a - left) - Math.abs(b - left));
        if (sides.length) return { left: sides[0], top, height };
      }
      const bottom = Math.max(...blocked.map((rect) => rect.bottom));
      const fittingHeight = Math.max(0, Math.min(height, phone ? 120 : height, edge - bottom - 4));
      return { left, top: edge - fittingHeight, height: fittingHeight };
    }

    function place() {
      frame = 0;
      if (!opened || gesture) return;
      const active = activeWindow();
      const gone = !desk.getClientRects().length || (innerWidth <= 960 && !desk.classList.contains('focused'));
      // A passcode or another native modal owns focus until it closes.
      if (gone || active.matches('dialog:modal:not(.desk-v1-popup-window)')) {
        stack.hide();
        return;
      }
      const parent = active.matches('dialog:modal') ? active : document.body;
      const phone = innerWidth <= 960;
      win.toggleAttribute('data-desk-chat-detached', !phone && isDetached(geometry));
      if (!phone && isDetached(geometry)) {
        // Viewport pixels only: nothing here reads the Desk or its bar.
        const spot = frameFor(geometry, innerWidth, innerHeight);
        const followDetached = history.scrollHeight - history.scrollTop - history.clientHeight < 2;
        body.style.setProperty('--desk-agent-reserved', '0px');
        win.dataset.deskChatCompact = String(spot.height <= 122);
        win.style.left = px(spot.left);
        win.style.top = px(spot.top);
        content.style.width = px(spot.width);
        content.style.height = px(spot.height);
        moveLayer(parent);
        if (followDetached) history.scrollTop = history.scrollHeight;
        lastLayout = { left: win.style.left, top: win.style.top, width: content.style.width, height: content.style.height };
        return;
      }
      const edge = bar.getBoundingClientRect();
      if (!edge.height) return;
      const edited = active === desk && body.querySelector('[data-agent-text-active]');
      // The full-height sheet gives way while the agent is writing into a post, so that field stays in view.
      const full = phone && sheet.expanded() && !edited;
      const w = phone ? innerWidth : clamp(geometry.width || 420, 240, innerWidth);
      const h = full ? Math.max(0, edge.top - SHEET_GAP)
        : Math.min(edge.top, (phone ? mobileHeight : geometry.height) || innerHeight * (phone ? .55 : .58));
      const startLeft = phone ? 0 : clamp(geometry.left ?? edge.right - w, 0, innerWidth - w);
      const startTop = phone ? edge.top - h : clamp(geometry.top ?? edge.top - h, 0, edge.top - h);
      const followLatest = history.scrollHeight - history.scrollTop - history.clientHeight < 2;
      let { left, top, height } = full ? { left: startLeft, top: startTop, height: h }
        : avoid(startLeft, startTop, w, h, edge.top, actionRects(active, edge.top), phone);
      // Give a footer that reaches the bar enough scroll room for a usable chat.
      const minHeight = Math.min(120, h);
      if (!edited && !full && active === desk && height < minHeight) reservedFor = body.firstElementChild;
      const reserve = full ? 0 : edited ? Math.min(h, phone ? 140 : 180)
        : active === desk && reservedFor === body.firstElementChild ? minHeight : 0;
      if (reserve) {
        height = reserve;
        top = edge.top - height;
        if (edited) left = startLeft;
      }
      // Chat coordinates are rounded, while the shell can end on a fraction of a pixel.
      body.style.setProperty('--desk-agent-reserved', px(reserve ? reserve + 2 : 0));
      if (reserve && !edited) {
        const footer = [...active.querySelectorAll(actions)].find((button) => {
          const rect = button.getBoundingClientRect();
          return body.contains(button) && rect.height && overlaps(rect, block(left, top, w, height));
        });
        footer?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      }
      win.dataset.deskChatCompact = String(height <= 122);
      win.style.left = px(left);
      win.style.top = px(top);
      content.style.width = px(w);
      content.style.height = px(height);
      moveLayer(parent);
      if (followLatest) history.scrollTop = history.scrollHeight;
      lastLayout = { left: win.style.left, top: win.style.top, width: content.style.width, height: content.style.height };
    }

    function layout() { if (opened && !frame) frame = requestAnimationFrame(place); }
    function layoutNow() {
      cancelAnimationFrame(frame);
      place();
    }
    const resize = new ResizeObserver(layout);
    resize.observe(desk);
    resize.observe(bar);
    const changes = new MutationObserver(layout);
    changes.observe(shell, { childList: true, subtree: true });
    changes.observe(desk, { attributes: true, attributeFilter: ['class', 'style'] });
    changes.observe(document.body, { childList: true });
    document.addEventListener('scroll', (event) => { if (!win.contains(event.target)) layout(); }, { ...listen, capture: true });
    window.addEventListener('resize', layout, listen);
    document.addEventListener('close', layout, { ...listen, capture: true });
    document.addEventListener('toggle', (event) => { if (event.target.matches('dialog')) layout(); }, { ...listen, capture: true });

    // The desktop gestures write inline geometry through Clayrune's shared
    // handlers. Capture only user gestures so avoidance never replaces a pref.
    win.addEventListener('mousedown', (event) => {
      if (innerWidth <= 960 || event.button !== 0 || event.target.closest('button, input, textarea')) return;
      if (event.target.closest('[data-modal-drag-handle], .mc-resize-handle')) gesture = lastLayout;
      dragging = !!event.target.closest('[data-modal-drag-handle]');
    });
    const dragBounds = new MutationObserver(() => {
      if (!gesture || free()) return;
      const available = bar.getBoundingClientRect().top;
      const width = Math.min(innerWidth, content.offsetWidth);
      const height = Math.min(available, content.offsetHeight);
      const fit = avoid(clamp(parseFloat(win.style.left), 0, innerWidth - width),
        clamp(parseFloat(win.style.top), 0, available - height),
        width, height, available, actionRects(activeWindow(), available), false);
      const left = px(fit.left);
      const top = px(fit.top);
      if (win.style.left !== left) win.style.left = left;
      if (win.style.top !== top) win.style.top = top;
      if (fit.height < height) content.style.height = px(fit.height);
    });
    dragBounds.observe(win, { attributes: true, attributeFilter: ['style'] });
    dragBounds.observe(content, { attributes: true, attributeFilter: ['style'] });
    function endGesture() {
      if (!gesture) return;
      const moved = win.style.left !== gesture.left || win.style.top !== gesture.top;
      const sized = content.style.width !== gesture.width || content.style.height !== gesture.height;
      if (moved || sized) {
        if (moved) {
          Object.assign(geometry, afterMove({ left: parseFloat(win.style.left), top: parseFloat(win.style.top),
            height: content.offsetHeight, barTop: bar.getBoundingClientRect().top }));
        }
        if (sized) Object.assign(geometry, { width: content.offsetWidth, height: content.offsetHeight });
        window._setModalPref(key, geometry);
      }
      gesture = null;
      dragging = false;
      layout();
    }
    document.addEventListener('mouseup', endGesture, listen);
    window.addEventListener('blur', endGesture, listen);

    const grip = win.querySelector('.mc-resize-n');
    let touch;
    grip.addEventListener('pointerdown', (event) => {
      if (innerWidth > 960) return;
      event.preventDefault();
      grip.setPointerCapture(event.pointerId);
      touch = { y: event.clientY, height: content.offsetHeight };
    });
    grip.addEventListener('pointermove', (event) => {
      if (!touch) return;
      mobileHeight = Math.max(120, touch.height + touch.y - event.clientY);
      layout();
    });
    grip.addEventListener('lostpointercapture', () => {
      touch = null;
      if (mobileHeight) {
        try { localStorage.setItem(phoneSizeKey, String(mobileHeight)); }
        catch { /* Storage is optional in a private browser. */ }
      }
    });
    const zoomDisplay = new MutationObserver(() => {
      const value = `${Math.round(zoom() / 13 * 100)}%`;
      if (el('zoom').textContent !== value) el('zoom').textContent = value;
    });
    zoomDisplay.observe(content, { attributes: true, attributeFilter: ['style'] });
    el('zoom').textContent = `${Math.round(zoom() / 13 * 100)}%`;

    function close(restore = true) {
      if (!opened) return;
      opened = false;
      stack.hide();
      win.remove();
      body.style.removeProperty('--desk-agent-reserved');
      reservedFor = null;
      callbacks.closed();
      if (restore) (trigger?.isConnected && trigger.getClientRects().length ? trigger : savedFocus)?.focus({ preventScroll: true });
    }

    el('close').onclick = () => close();
    el('smaller').onclick = () => changeZoom(-1);
    el('larger').onclick = () => changeZoom(1);
    el('change').onclick = (event) => callbacks.pick(event.currentTarget);
    el('clear').onclick = () => { callbacks.clear(); input.focus({ preventScroll: true }); };
    el('retry').onclick = callbacks.retry;
    win.querySelector('form').onsubmit = callbacks.send;
    win.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      close();
    });

    function paint({ agent, state, about, line, notice, picking, here }) {
      if (!opened) return;
      el('name').textContent = agent.name || 'Desk agent';
      if (el('face').dataset.avatar !== agent.avatar) {
        el('face').dataset.avatar = agent.avatar || '';
        el('face').innerHTML = window.DeskV1Kit.agentFaceHTML(agent.avatar, 28);
      }
      el('topic').textContent = about ? `About: ${about.title}` : '';
      el('about').hidden = !about;
      el('feedback').hidden = !notice;
      // The pending message says "Sending…" itself; keep the status for screen readers only.
      el('feedback').classList.toggle('is-in-thread', !!state?.pending);
      el('status').textContent = notice;
      el('retry').hidden = !state?.readError;
      el('change').disabled = picking;
      window.DeskV1AgentField.lock(input, state?.sending, picking);
      input.placeholder = agent.name ? `Ask ${agent.name}…` : 'Ask your Desk agent…';
      if (input.value !== (state?.draft || '')) input.value = state?.draft || '';
      grow();
      el('send').disabled = !state?.loaded || !!(state.sending || picking) || !(window.DeskV1AgentAttach?.sendable(state, input.value) ?? input.value.trim()) || !!window.DeskV1AgentAttach?.blocked(state);
      attach?.paint(state);
      el('send').textContent = state?.retry ? 'Retry' : 'Send';
      const nowOn = window.DeskV1AgentNowOn.start(callbacks.placeLabel, here);
      if (previousThread === state?.turns && previousPending === state?.pending && previousLine === line && previousStamp === nowOn.stamp) return;
      previousStamp = nowOn.stamp;
      previousThread = state?.turns;
      previousPending = state?.pending;
      previousLine = line;
      const fragment = document.createDocumentFragment();
      let askedForAccounts = false;
      for (const turn of [...(state?.turns || []), ...(state?.pending ? [state.pending] : [])]) {
        nowOn.before(fragment, turn);
        const message = document.createElement('p');
        message.dataset.role = turn.role;
        const speaker = document.createElement('strong');
        speaker.textContent = turn.role === 'user' ? 'You' : turn.agent || el('name').textContent;
        if (!window.DeskV1AgentDispatch.appendTurn(message, turn)) window.DeskV1PostTextEdit.appendTurn(message, speaker, state, turn);
        renderAgentText(message, turn);
        window.DeskV1AgentAttach?.appendTurn(message, turn);
        appendFill(message, state, turn);
        window.DeskV1AgentPlaces.appendTurn(message, state, turn);
        window.DeskV1AgentActions?.appendTurn(message, state, turn);
        if (turn.role === 'user') askedForAccounts = /^Suggest [a-z, ]*\baccounts for /.test(turn.text || '');
        else if (askedForAccounts) window.DeskV1AskSuggestions.connectLink(message);
        if (turn === state.pending) {
          const mark = document.createElement('small');
          mark.textContent = 'Sending…';
          message.dataset.pending = '';
          message.append(mark);
        }
        fragment.append(message);
      }
      history.replaceChildren(...nowOn.finish(fragment, !!state, line));
      history.scrollTop = history.scrollHeight;
    }

    return { paint, layout, layoutNow, close, isOpen: () => opened, focus: () => input.focus({ preventScroll: true }),
      open(from) {
        trigger = from;
        if (opened) return;
        savedFocus = bar.querySelector('[data-bar-identity]');
        opened = true;
        // Tapping the bar's preview line means "let me read it": open as the full sheet on a phone.
        sheet.set(innerWidth <= 960 && !!from?.matches?.('[data-bar-latest]'));
        win.setAttribute('popover', 'manual');
        place();
      },
      dispose() {
        opened = false;
        win.remove();
        cancelAnimationFrame(frame);
        resize.disconnect();
        changes.disconnect();
        dragBounds.disconnect();
        zoomDisplay.disconnect();
        listeners.abort();
      },
    };
  }

  window.DeskV1AgentWindow = { mount, layer };
})();
