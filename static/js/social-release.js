// ── Releasing a social draft (MC-1246) ──────────────────────────────────────
// Release records that a person approved what was on screen. The server puts a
// digest on every listed draft, both lists paint it onto their Release button,
// and this sends it back exactly as painted. It is read from the button, never
// from `allProjects`: the data can be newer than the screen (a repaint is put
// off while someone is typing), and the screen is what the person read.
// Loaded by social-actions.js; render-core.js and cross-social.js paint with it.

const stylesheet = document.createElement('link');
stylesheet.rel = 'stylesheet';
stylesheet.href = '/static/css/social-release.css';
document.head.appendChild(stylesheet);

// itemId -> the save of an inline or modal edit, resolving to whether it landed.
const saves = new Map();

function trackSocialSave(itemId, request) {
  const landed = request.then(res => res.ok, () => false);
  saves.set(itemId, landed);
  // A failed save stays until the next Release reads it.
  landed.then(ok => { if (ok && saves.get(itemId) === landed) saves.delete(itemId); });
}

// The parts of a draft that are released along with its text: who it speaks as
// and the attached files.
function socialReleaseExtrasHTML(item) {
  const voice = item.voice ? `<div class="social-release-voice">Voice: ${esc(item.voice)}</div>` : '';
  const files = (item.release_media || []).map(file => {
    const name = esc(file.name);
    if (!file.src) {
      return `<span class="social-release-file" data-release-unshown>Attached file that cannot be shown: ${name}</span>`;
    }
    const src = esc(API_BASE + file.src);
    if (file.kind === 'image') {
      return `<figure class="social-release-file"><img src="${src}" alt="${name}"><figcaption>${name}</figcaption></figure>`;
    }
    if (file.kind === 'video') {
      return `<figure class="social-release-file"><video src="${src}" controls playsinline preload="metadata"></video><figcaption>${name}</figcaption></figure>`;
    }
    return `<a class="social-release-file" href="${src}" target="_blank" rel="noopener">Attached file: ${name}</a>`;
  }).join('');
  return voice + (files ? `<div class="social-release-files">${files}</div>` : '');
}

// Every attached picture and video has to be on screen before it is released.
function _filesShown(row) {
  if (!row) return true;
  if (row.querySelector('[data-release-unshown]')) return false;
  return [...row.querySelectorAll('.social-release-files img')].every(el => el.complete && el.naturalWidth > 0)
    && [...row.querySelectorAll('.social-release-files video')].every(el => el.readyState >= 1);
}

async function _reload(projectId) {
  if (typeof refreshProjectSocialQueue === 'function') await refreshProjectSocialQueue(projectId);
  await refreshSilent();
  // The list across projects is not repainted when no summary number moved.
  if (openModals.has('__all_social') && typeof renderAllSocial === 'function') renderAllSocial();
}

async function releaseSocialItem(e, projectId, itemId) {
  e.stopPropagation();
  // Both read before the first await: a repaint replaces the button.
  const button = e.currentTarget;
  const digest = button.dataset.releaseDigest || '';
  if (!_filesShown(button.closest('.social-item'))) {
    showToast('An attached file is not showing, so this draft was not released.', 6000);
    return;
  }
  // Clicking Release straight out of an edit: let that save finish first, so the
  // server compares the screen's digest with the edited draft and refuses.
  const saving = saves.get(itemId);
  if (saving && !(await saving)) {
    saves.delete(itemId);
    showToast('Your edit was not saved, so nothing was released. Read the draft again.', 6000);
    await _reload(projectId);
    return;
  }
  const res = await fetch(API_BASE + `/api/project/${projectId}/social/queue/${itemId}/approve`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({decided_by: 'user', digest})
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(data.error || 'Could not release this draft.', 6000);
    // The draft on screen is not the stored one: show the stored one. The person
    // reads it and presses again; nothing is retried for them.
    if (data.code === 'changed_since_shown' || data.code === 'not_shown') await _reload(projectId);
    return;
  }
  await _reload(projectId);
}

window.trackSocialSave = trackSocialSave;
window.socialReleaseExtrasHTML = socialReleaseExtrasHTML;
window.releaseSocialItem = releaseSocialItem;
