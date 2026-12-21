// Files attached to a chat message: all of them reach the server, or the
// message is not sent (CV7 in docs/_review/2026-11-16_04_frontend.md).
//
// A send takes the files off its box (take), uploads them (upload) and either
// goes out with every path or puts the files back (putBack). A file that got
// through keeps its serverPath, so a second try does not upload it again.

const size = bytes => `${+(bytes / 1048576).toFixed(1)} MB`;
const nameOf = img => img.fileName || img.file?.name || 'screenshot.png';

function tooLarge(img, limit = Number(_globalConfig?.upload_limit_bytes) || 0) {
  if (img.serverPath || !limit || !(img.file?.size > limit)) return '';
  return `"${nameOf(img)}" is ${size(img.file.size)}, larger than the limit of ${size(limit)}.`;
}

// Why this file cannot go out, or '' when nothing is known to be wrong with it.
const problem = img => tooLarge(img) || img.uploadProblem || '';

function reason(img, data, err) {
  const name = `"${nameOf(img)}"`;
  if (err?.status === 413 || data?.error === 'file too large') {
    return tooLarge(img, data?.limit_bytes)
      || `${name} (${size(img.file.size)}) is larger than the server takes.`;
  }
  if (err?.message === 'timed out') return `${name} did not reach the server in time.`;
  if (err && !err.status) return `${name} did not reach the server: no connection.`;
  return `The server did not take ${name}: ${data?.error || `error ${err?.status || ''}`.trim()}.`;
}

function take(key) {
  const files = agentPendingImages[key] || [];
  delete agentPendingImages[key];
  return files;
}

// Files picked while the send was on its way stay, behind the ones put back.
function putBack(key, files) {
  if (!files.length) return;
  agentPendingImages[key] = [...files, ...(agentPendingImages[key] || [])];
  refreshModal();
}

function release(files) {
  for (const img of files) if (img.objectUrl) URL.revokeObjectURL(img.objectUrl);
}

// -> { paths, failed }. `failed` says in plain words which file and why; it
// stops at the first one, since nothing is sent then.
async function upload(files) {
  const large = files.map(img => tooLarge(img)).find(Boolean);
  if (large) return { paths: [], failed: large };
  for (const img of files) {
    if (img.serverPath) continue;
    img.uploadProblem = '';
    const fd = new FormData();
    fd.append('file', img.file, nameOf(img));
    let data, err;
    try { data = await window._xhrUploadForm(API_BASE + '/api/agent/upload-image', fd); } catch (e) { err = e; }
    if (data?.ok && data.path) { img.serverPath = data.path; continue; }
    img.uploadProblem = reason(img, data, err);
    return { paths: [], failed: img.uploadProblem };
  }
  return { paths: files.map(img => img.serverPath), failed: '' };
}

function notify(failed, wasAnswer) {
  window.showToast(`Not sent. ${failed} ${wasAnswer ? 'The question is open again.' : 'Your message and files are back in the box.'}`, 10000);
}

window.mcUploads = { problem, take, putBack, release, upload, notify };
