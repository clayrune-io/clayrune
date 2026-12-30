// The Browser button in a project window's title bar. It belongs to the project,
// so it is the same in Main, in a thread, in a classic chat and on every tab.
//
// browser-pane.js polls how many browsers are running and hands the number to
// paintBrowserCount. The bar is redrawn often, so the last number is kept here.
const counts = new Map();

const shown = count => (count ? String(count) : '');

export function projectBrowserButtonHTML(project) {
  const count = shown(counts.get(project));
  return `<button type="button" class="project-browser-btn" data-project="${esc(project)}"
    onclick="browserButtonClick('${window.jsAttr(project)}')" title="Open the browser pane" aria-label="Open the browser pane">
    <svg aria-hidden="true"><use href="#ic-globe"/></svg><span class="project-browser-label">Browser</span>
    <span class="project-browser-count" title="Browsers running"${count ? '' : ' hidden'}>${count}</span></button>`;
}

window.paintBrowserCount = (project, count) => {
  counts.set(project, count);
  for (const button of document.querySelectorAll('.project-browser-btn')) {
    if (button.dataset.project !== project) continue;
    const badge = button.querySelector('.project-browser-count');
    badge.textContent = shown(count);
    badge.hidden = !count;
  }
};
