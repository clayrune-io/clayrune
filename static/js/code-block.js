// Code blocks in a chat reply: one block per closed fence, with a Copy button.
//
// The chat draws a message line by line, so a fence used to reach
// formatAgentText as loose lines. splitAgentLines() is the split both render
// paths in conversation.js use: a closed fence stays ONE multi-line item. Two
// kinds of fence stay loose lines, because their own handlers collect them line
// by line: ```mermaid and ```mc:*. An unclosed fence stays loose lines too.
import { copyTextFromTap } from './copy-from-tap.js';

const OPEN = /^([ \t]*)(`{3,})[ \t]*([^`]*)$/;
const LINE_BY_LINE = /^(mermaid\b|mc:)/i;

function closeIndex(lines, start, ticks) {
  for (let i = start; i < lines.length; i++) {
    const m = lines[i].match(/^[ \t]*(`{3,})[ \t]*\r?$/);
    if (m && m[1].length >= ticks) return i;
  }
  return -1;
}

export function splitAgentLines(text, { groupControls = false } = {}) {
  if (!groupControls && text.trimStart().startsWith('> ')) return [text];   // a prompt is one bubble
  const lines = text.split('\n');
  if (!text.includes('```')) return lines;
  const out = [];
  for (let i = 0; i < lines.length; i++) {
    const open = lines[i].match(OPEN);
    const end = open ? closeIndex(lines, i + 1, open[2].length) : -1;
    if (groupControls && end < 0 && open && /^mc:(?:question|plan|todo)\b/i.test(open[3])) {
      out.push(lines.slice(i).join('\n'));
      break;
    }
    if (end < 0) { out.push(lines[i]); continue; }
    const block = lines.slice(i, end + 1);
    if (!groupControls && LINE_BY_LINE.test(open[3])) out.push(...block);
    else out.push(block.join('\n'));
    i = end;
  }
  return out;
}

// The code inside a fence item, without the fence lines and without the
// indentation the fence itself has (a block inside a list). null = not a block.
export function fencedCode(item) {
  const lines = item.split('\n');
  const open = lines.length > 1 && lines[0].match(OPEN);
  if (!open || closeIndex(lines, 1, open[2].length) !== lines.length - 1) return null;
  const pad = open[1].length;
  return lines.slice(1, -1).map(line => {
    let n = 0;
    while (n < pad && (line[n] === ' ' || line[n] === '\t')) n++;
    return line.slice(n).replace(/\r$/, '');
  }).join('\n');
}

// The button's words are drawn by CSS from data-label, so they never enter
// textContent: draft comparison, plan extraction and a hand-made selection all
// read the code alone.
export function codeBlockHTML(code) {
  return '<span class="code-block" dir="ltr">' +
    `<span class="hl-codeblock">${esc(code)}</span>` +
    '<button type="button" class="code-copy" data-label="Copy" aria-label="Copy code" title="Copy code"></button></span>';
}

document.addEventListener('click', async (event) => {
  const button = event.target.closest?.('.code-copy');
  if (!button) return;
  event.preventDefault();
  event.stopPropagation();
  const ok = await copyTextFromTap(button.parentElement.querySelector('.hl-codeblock').textContent);
  button.dataset.label = ok ? 'Copied' : 'Couldn’t copy';
  button.setAttribute('aria-label', ok ? 'Code copied' : 'Could not copy the code');
  clearTimeout(button._labelTimer);
  button._labelTimer = setTimeout(() => {
    button.dataset.label = 'Copy';
    button.setAttribute('aria-label', 'Copy code');
  }, 1500);
});
