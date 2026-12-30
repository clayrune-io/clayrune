const seenPrefix = 'mc_thread_seen:';

export function clockTime(at) {
  return new Date(at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

export function threadSeen(state, card) {
  const key = seenPrefix + JSON.stringify([state.project, state.agent, card.topic_id]);
  const saved = localStorage.getItem(key);
  if (saved === null || Number(saved) > card.message_count || state.detail === card.topic_id) {
    localStorage.setItem(key, String(card.message_count));
    return 0;
  }
  return Math.max(0, card.message_count - Number(saved));
}

export const dotsHTML = '<span class="typing-indicator" aria-hidden="true">'
  + '<span class="act-dot"></span>'.repeat(3) + '</span>';

export function threadCardHTML(card, state) {
  const count = threadSeen(state, card);
  const badge = card.waiting ? '<span class="timeline-card-badge">Waiting for you</span>'
    : card.working ? `<span aria-label="Working">${dotsHTML}</span>`
    : count ? `<span class="timeline-card-badge">${count} new</span>` : '';
  const speaker = card.who === 'agent' ? `${state.name}: ` : card.who === 'human' ? 'You: ' : '';
  const tone = card.waiting ? 'waiting' : count ? 'unread' : 'recent';
  return `<button type="button" class="timeline-card is-${tone}" data-thread="${esc(card.topic_id)}"
    data-item="${esc(JSON.stringify([card.session, card.id]))}">
    <span class="timeline-card-top"><strong dir="auto">${esc(card.title)}</strong><time>${esc(clockTime(card.time))}</time></span>
    ${card.latest_line ? `<span class="timeline-card-preview" dir="auto">${esc(speaker + card.latest_line)}</span>` : ''}
    <span class="timeline-card-status"><span>${card.message_count} ${card.message_count === 1 ? 'message' : 'messages'}</span>${badge}</span>
  </button>`;
}

export function listThreads(container, state) {
  const field = container.querySelector('input');
  const list = container.querySelector('[data-thread-list]');
  const query = field.value.trim().toLocaleLowerCase();
  const threads = state.cards.filter(card => card.title.toLocaleLowerCase().includes(query))
    .sort((a, b) => Number(b.waiting) - Number(a.waiting) || Number(b.working) - Number(a.working) || b.time - a.time);
  const html = threads.map(card => threadCardHTML(card, state)).join('')
    || `<p class="timeline-empty">${query ? 'No matching threads.' : 'No threads yet.'}</p>`;
  if (list._markup !== html) {
    list.innerHTML = html;
    list._markup = html;
  }
}
