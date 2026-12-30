// The timeline's message box: the same emoji, attach, camera and dictation
// controls as a normal chat, wired to the draft and file list for this box.

const phone = () => window.innerWidth <= 960;

export function draftId(state, view, main) {
  const key = encodeURIComponent(JSON.stringify([state.project, state.agent, main ? null : view.sid]));
  return `timeline-draft-${key.replace(/'/g, '%27')}`;
}
const filesKey = id => 'tl_' + id;

export function boxHTML(id, placeholder) {
  const key = filesKey(id);
  const picker = `<input type="file" multiple id="agent-attach-input-${key}" class="agent-attach-input"
    onchange="handleAgentAttachPick(event,'${key}')">`;
  const attach = (cls, icon) => `<button class="${cls}" type="button" title="Attach files or take a photo"
    aria-label="Attach files" onclick="triggerAgentAttach('${key}')">${icon}</button>`;
  const text = `<textarea class="agent-task-input" id="${id}" rows="1" spellcheck="true" dir="auto"
    aria-label="${esc(placeholder)}" placeholder="${esc(placeholder)}" onpaste="handleAgentPaste(event,'${key}')"></textarea>`;
  const send = '<button type="submit" class="btn-send-arrow timeline-send" aria-label="Send message">↑</button>';
  return `<div data-files></div>
    <div class="timeline-input agent-chat-input-row agent-drop-zone" ondragover="handleAgentDragOver(event,this)"
      ondragenter="handleAgentDragOver(event,this)" ondragleave="handleAgentDragLeave(event,this)"
      ondrop="handleAgentDrop(event,'${key}')">${picker}${phone()
    ? `${window.cameraInputHTML(key)}<div class="composer-field">${window.emojiBtnHTML(id)}${text}${
      attach('btn-attach', '&#128206;')}${window.cameraBtnHTML(key)}</div>${window.composerActionHTML(id, key, send)}`
    : `${attach('btn-composer-plus', '&#43;')}${text}${window.emojiBtnHTML(id)}${window.micBtnHTML(id)}${send}`}</div>`;
}

export const hasFiles = id => !!agentPendingImages[filesKey(id)]?.length;

export function paintBox(root, id) {
  const slot = root.querySelector('[data-files]');
  const html = window.renderAgentImagePreviews(filesKey(id));
  if (slot.dataset.markup !== html) {
    slot.innerHTML = slot.dataset.markup = html;
    // Inside a form, a button without a type would send the message.
    for (const button of slot.querySelectorAll('button:not([type])')) button.type = 'button';
  }
  window.syncComposerAction(id);
}

// Every attached file goes with the message, or nothing is sent.
export async function withFiles(id, message) {
  const key = filesKey(id);
  const files = window.mcUploads.take(key);
  const back = () => window.mcUploads.putBack(key, files);
  const { paths, failed } = await window.mcUploads.upload(files);
  if (failed) {
    back();
    throw new Error(failed);
  }
  return { text: window.buildTaskWithImages(message, paths).trim(), back, done: () => window.mcUploads.release(files) };
}
