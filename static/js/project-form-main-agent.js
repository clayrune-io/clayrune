// "Main agent" field of the new-project form (js/project-forms.js).
//
// The main agent is project.default_character: it gets ONE continuing chat for
// the project (mc/lead_conversation.py) while scheduled runs and check-ins keep
// opening their own chats beside it. The picker lists the global roster with
// the same option builder as the project profile dialog's "Default agent type".
import { characterPickerOptions } from './character-picker-options.js';

// Mirrors mc/project_main_agent_default.DEFAULT_MAIN_AGENT; pinned by
// tests/test_project_main_agent_default.py.
export const DEFAULT_MAIN_AGENT = 'global:claydo';

const SELECT_ID = 'new-proj-main-agent';

// `step` is the field's number in the form ("4" -> "4. Main agent").
export function mainAgentFieldMarkup(step) {
  return `
      <div class="form-group">
        <label for="${SELECT_ID}">${step}. Main agent</label>
        <select id="${SELECT_ID}" disabled
          style="width:100%;background:var(--bg);border:1px solid var(--border);color:var(--text);border-radius:6px;padding:7px 10px;font-size:13px;box-sizing:border-box">
          <option value="">Loading agents…</option>
        </select>
        <div class="hint">Gets one continuing chat for this project. Scheduled runs and check-ins open their own chats beside it.</div>
      </div>`;
}

// Fill the picker from the roster, preselecting Claydo when it is installed.
// On any failure the picker stays disabled and mainAgentChoice() returns
// undefined, so the server's own default applies.
export async function loadMainAgentOptions() {
  const select = document.getElementById(SELECT_ID);
  if (!select) return;
  try {
    const res = await fetch(API_BASE + '/api/characters');
    const list = await res.json();
    if (!res.ok || !Array.isArray(list)) throw new Error('bad roster response');
    if (!document.getElementById(SELECT_ID)) return;  // form closed while loading
    const cur = list.some(c => ((c.scope || 'global') + ':' + c.name) === DEFAULT_MAIN_AGENT)
      ? DEFAULT_MAIN_AGENT : '';
    select.innerHTML = characterPickerOptions(list, cur);
    select.disabled = false;
  } catch (e) {
    select.innerHTML = '<option value="">Could not load agents — the default will be used</option>';
  }
}

// What to put in the create body. undefined = omit the key and let the server
// pick its default; '' = the user chose "None".
export function mainAgentChoice() {
  const select = document.getElementById(SELECT_ID);
  if (!select || select.disabled) return undefined;
  return select.value;
}
