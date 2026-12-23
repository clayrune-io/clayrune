// Plays a chat [file:...] video or sound over the app on a phone.
//
// The Android app has one WebView, so the link's target=_blank loaded the raw
// file in place of Clayrune: no close button, and Back reloaded the app on its
// main screen. A PC keeps the link's own new tab.
const VIDEO = /\.(mp4|webm|mov|m4v|ogv|avi)$/i;
const AUDIO = /\.(mp3|wav|ogg|oga|m4a|aac|flac|opus)$/i;
let current = null;

const onPhone = () => _isMobileDevice || window.isMobileChatList();

function closeMediaViewer() {
  const viewer = current;
  if (!viewer) return;
  current = null;
  document.removeEventListener('keydown', viewer.onKey, true);
  // Dropping the source stops the sound and the download at once.
  viewer.media.pause();
  viewer.media.removeAttribute('src');
  viewer.media.load();
  viewer.element.remove();
  viewer.release();
  if (viewer.returnFocus?.isConnected) viewer.returnFocus.focus({ preventScroll: true });
}

function openMediaViewer(path, url) {
  closeMediaViewer();
  const element = document.createElement('div');
  element.className = 'media-viewer';
  element.setAttribute('role', 'dialog');
  element.setAttribute('aria-modal', 'true');
  element.innerHTML = `
    <div class="media-viewer-bar">
      <span class="media-viewer-title"></span>
      <a class="media-viewer-download" target="_blank" rel="noopener">Download</a>
      <button type="button" class="media-viewer-close" title="Close" aria-label="Close player">&#10005;</button>
    </div>
    <div class="media-viewer-stage"></div>`;
  const name = path.split(/[\\/]/).pop();
  element.setAttribute('aria-label', 'Player: ' + name);
  element.querySelector('.media-viewer-title').textContent = name;
  const download = new URL(url, location.href);
  download.searchParams.delete('inline');
  element.querySelector('.media-viewer-download').href = download.href;
  const media = document.createElement(AUDIO.test(path) ? 'audio' : 'video');
  media.controls = true;
  media.autoplay = true;
  media.playsInline = true;
  media.src = url;
  const stage = element.querySelector('.media-viewer-stage');
  stage.appendChild(media);
  media.addEventListener('error', () => {
    if (current?.media !== media) return; // our own close
    const note = document.createElement('p');
    note.setAttribute('role', 'alert');
    note.textContent = 'This file could not be played here. Try Download.';
    stage.replaceChildren(note);
  });
  const onKey = event => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();
    closeMediaViewer();
  };
  document.addEventListener('keydown', onKey, true);
  element.querySelector('.media-viewer-close').addEventListener('click', closeMediaViewer);
  const returnFocus = document.activeElement;
  document.body.appendChild(element);
  current = { element, media, onKey, returnFocus, release: window.PhoneBackOverlay.push(closeMediaViewer) };
  element.querySelector('.media-viewer-close').focus({ preventScroll: true });
}

document.addEventListener('click', event => {
  if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  const link = event.target.closest('a.hl-file-link');
  if (!link || !onPhone()) return;
  const path = new URL(link.href, location.href).searchParams.get('path') || '';
  if (!VIDEO.test(path) && !AUDIO.test(path)) return;
  event.preventDefault();
  openMediaViewer(path, link.href);
});
