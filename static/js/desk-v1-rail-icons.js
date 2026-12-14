// Line icons for the text-only rows of the Calendar Home rail. Each row keeps its
// name in `.dc-rail-label`, so the icon is decoration and hidden from screen
// readers. Code that renames a row writes to that span, never to the button.
(function () {
  // 16x16 grid, stroked in currentColor.
  const paths = {
    all: '<rect x="2" y="3" width="12" height="11" rx="1.5"/><path d="M2 6.5h12M5 1.5v3M11 1.5v3"/>',
    review: '<path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8Z"/><circle cx="8" cy="8" r="2"/>',
    passed: '<circle cx="8" cy="8" r="6.25"/><path d="M8 4.5V8l2.5 1.5"/>',
    tasks: '<rect x="3" y="2.5" width="10" height="11" rx="1"/><path d="m5 8 2 2 4-4"/>',
    archived: '<rect x="1.5" y="2.5" width="13" height="3.5" rx="1"/><path d="M3 6v6.5a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1V6M6.25 9h3.5"/>',
    ask: '<path d="M14 7.5a5.5 5.5 0 0 1-8 4.9L2.5 13.5l1.1-3A5.5 5.5 0 1 1 14 7.5Z"/><path d="M6 7.5h.01M8.5 7.5h.01M11 7.5h.01"/>',
    studio: '<rect x="1.5" y="3.5" width="9" height="9" rx="1.5"/><path d="m10.5 7 4-2.5v7l-4-2.5"/>',
    connections: '<path d="M6.75 9.25 9.25 6.75M7 4.5l1.3-1.3a3.18 3.18 0 0 1 4.5 4.5L11.5 9M9 11.5l-1.3 1.3a3.18 3.18 0 0 1-4.5-4.5L4.5 7"/>',
    engagement: '<path d="M8 13.5S2 10 2 6a3 3 0 0 1 6-1 3 3 0 0 1 6 1c0 4-6 7.5-6 7.5Z"/>',
    campaigns: '<rect x="1.5" y="2.5" width="13" height="11" rx="1.5"/><path d="M1.5 6h13M1.5 9.75h13M6 6v7.5"/>',
  };

  // `key` is the row's filter or route; `label` is plain text.
  function row(key, label) {
    return `<span class="dc-rail-icon" aria-hidden="true"><svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" focusable="false">${paths[key] || ''}</svg></span><span class="dc-rail-label">${window.esc(label)}</span>`;
  }

  window.DeskV1RailIcons = { row };
})();
