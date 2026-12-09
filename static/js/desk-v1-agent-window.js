// Window chrome and layout for the thread owned by the persistent agent bar.
import { appendTurn as appendFill } from './desk-v1-post-fill.js';

(function () {
  const key = 'desk-window:agent-chat';
  const actions = [
    '[data-home-new-post=""]', '[data-composer-review]', '[data-composer-save]', '[data-composer-storyboard]', '[data-act-primary]',
    '[data-approve-bounds]', '[data-writer-save]', '[data-campaign-only]',
    '.desk-v1-popup-content :is(.btn-add, button[type="submit"])',
    '#desk-v1-crumb-tools .btn-add', '[data-cal-tray-save]', '[data-reapproval-goto]', '[data-map-start-btn]',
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
    const history = content.querySelector('[role="region"]');
    const el = (name) => content.querySelector(`[data-chat-${name}]`);
    const input = el('input');
    // One line until the message needs more; the CSS caps it and then it scrolls.
    const grow = () => {
      input.style.height = '';
      if (input.scrollHeight > input.clientHeight) input.style.height = `${input.scrollHeight + 2}px`;
    };
    const listeners = new AbortController();
    const listen = { signal: listeners.signal };
    let geometry = window._getModalPref(key) || {};
    let mobileHeight;
    try { mobileHeight = Number(localStorage.getItem(phoneSizeKey)) || undefined; }
    catch { /* Storage is optional in a private browser. */ }
    let trigger, opened = false, frame, gesture, previousThread, previousPending, previousLine, previousDrawn, previousHere, lastLayout, reservedFor;
    let savedFocus;
    win.__mcBottomLimit = () => bar.getBoundingClientRect().top;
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

    function moveLayer(parent) {
      if (win.parentElement === parent && win.matches(':popover-open')) return;
      const focus = win.contains(document.activeElement) ? document.activeElement : null;
      if (win.matches(':popover-open')) win.hidePopover();
      parent.append(win);
      win.showPopover();
      focus?.focus({ preventScroll: true });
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
      // A passcode or another native modal owns focus until it closes.
      if (!desk.classList.contains('focused') || active.matches('dialog:modal:not(.desk-v1-popup-window)')) {
        win.hidePopover();
        return;
      }
      const parent = active.matches('dialog:modal') ? active : document.body;
      const edge = bar.getBoundingClientRect();
      if (!edge.height) return;
      const phone = innerWidth <= 960;
      const w = phone ? innerWidth : clamp(geometry.width || 420, 240, innerWidth);
      const h = Math.min(edge.top, (phone ? mobileHeight : geometry.height) || innerHeight * (phone ? .55 : .58));
      const startLeft = phone ? 0 : clamp(geometry.left ?? edge.right - w, 0, innerWidth - w);
      const startTop = phone ? edge.top - h : clamp(geometry.top ?? edge.top - h, 0, edge.top - h);
      const followLatest = history.scrollHeight - history.scrollTop - history.clientHeight < 2;
      let { left, top, height } = avoid(startLeft, startTop, w, h, edge.top, actionRects(active, edge.top), phone);
      // Give a footer that reaches the bar enough scroll room for a usable chat.
      const minHeight = Math.min(120, h);
      const edited = active === desk && body.querySelector('[data-agent-text-active]');
      if (!edited && active === desk && height < minHeight) reservedFor = body.firstElementChild;
      const reserve = edited ? Math.min(h, phone ? 140 : 180)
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
    });
    const dragBounds = new MutationObserver(() => {
      if (!gesture) return;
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
          geometry.left = parseFloat(win.style.left);
          geometry.top = parseFloat(win.style.top) + content.offsetHeight < bar.getBoundingClientRect().top - 2
            ? parseFloat(win.style.top) : null;
        }
        if (sized) Object.assign(geometry, { width: content.offsetWidth, height: content.offsetHeight });
        window._setModalPref(key, geometry);
      }
      gesture = null;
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
      win.hidePopover();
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
    input.oninput = () => { grow(); callbacks.draft(input.value); };
    // Enter sends, Shift+Enter starts a new line.
    input.onkeydown = (event) => {
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
      event.preventDefault();
      win.querySelector('form').requestSubmit();
    };
    win.querySelector('form').onsubmit = callbacks.send;
    win.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      close();
    });

    function placeLine(label) {
      const divider = document.createElement('p');
      divider.className = 'desk-v1-agent-window-place';
      divider.textContent = `Now on: ${label}`;
      return divider;
    }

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
      input.readOnly = !!(state?.sending || picking);
      input.placeholder = agent.name ? `Ask ${agent.name}…` : 'Ask your Desk agent…';
      if (input.value !== (state?.draft || '')) input.value = state?.draft || '';
      grow();
      el('send').disabled = !state?.loaded || input.readOnly || !input.value.trim();
      el('send').textContent = state?.retry ? 'Retry' : 'Send';
      const drawn = window.DeskV1AgentPlaces.drawn();
      const hereLabel = here ? callbacks.placeLabel(here) : '';
      if (previousThread === state?.turns && previousPending === state?.pending && previousLine === line && previousDrawn === drawn
        && previousHere === hereLabel) return;
      previousHere = hereLabel;
      previousDrawn = drawn;
      previousThread = state?.turns;
      previousPending = state?.pending;
      previousLine = line;
      const fragment = document.createDocumentFragment();
      let lastPlace;
      let lastLabel;
      let askedForAccounts = false;
      for (const turn of [...(state?.turns || []), ...(state?.pending ? [state.pending] : [])]) {
        // A different scene of the same storyboard is the same place.
        // Board fields by name: the server's saved copy orders its keys its own way.
        const place = turn.place && JSON.stringify([turn.place.surface, turn.place.campaign_id, turn.place.piece_id,
          turn.place.board?.kind, turn.place.board?.id, turn.place.article]);
        if (turn.place && place !== lastPlace) {
          lastLabel = callbacks.placeLabel(turn.place);
          fragment.append(placeLine(lastLabel));
          lastPlace = place;
        }
        const message = document.createElement('p');
        message.dataset.role = turn.role;
        const speaker = document.createElement('strong');
        speaker.textContent = turn.role === 'user' ? 'You' : turn.agent || el('name').textContent;
        if (!window.DeskV1AgentDispatch.appendTurn(message, turn)) window.DeskV1PostTextEdit.appendTurn(message, speaker, state, turn);
        appendFill(message, state, turn);
        window.DeskV1AgentPlaces.appendTurn(message, state, turn);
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
      // The conversation follows the person: the last line says where they are now.
      if (fragment.childNodes.length && hereLabel && hereLabel !== lastLabel) fragment.append(placeLine(hereLabel));
      history.replaceChildren(...(fragment.childNodes.length ? [fragment]
        : [...(state && hereLabel ? [placeLine(hereLabel)] : []), line]));
      history.scrollTop = history.scrollHeight;
    }

    return { paint, layout, close, isOpen: () => opened, focus: () => input.focus({ preventScroll: true }),
      open(from) {
        trigger = from;
        if (opened) return;
        savedFocus = bar.querySelector('[data-bar-identity]');
        opened = true;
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
