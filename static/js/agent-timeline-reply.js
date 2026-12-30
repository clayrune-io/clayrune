import { fencedCode, splitAgentLines } from './code-block.js';
import { renderMarkdownDocument } from './markdown-document.js';

function questionHTML(raw, topic) {
  let questions;
  if (raw !== null) {
    try {
      const data = JSON.parse(raw);
      questions = Array.isArray(data) ? data : data?.questions;
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
    }
  }
  if (questions && !Array.isArray(questions)) questions = [questions];
  const details = (questions || []).filter(q => typeof q?.question === 'string').map(q => {
    const options = Array.isArray(q.options) ? q.options
      .filter(option => typeof option?.label === 'string') : [];
    return `<p>${esc(q.question)}</p>${options.length
      ? `<ul>${options.map(option => `<li>${esc(option.label)}</li>`).join('')}</ul>` : ''}`;
  }).join('');
  return `<div class="timeline-question" dir="auto">${details || '<p>Question details unavailable.</p>'}
    <button type="button" data-open="${esc(topic)}">Answer in chat</button></div>`;
}

export function timelineReplyHTML(text, topic) {
  // Classic keeps the controls line-by-line for its interactive streaming
  // renderer. The timeline gets a complete reply and can consume them whole.
  return renderMarkdownDocument(splitAgentLines(text, { groupControls: true }), line => {
    const control = line.match(/^[ \t]*`{3,}[ \t]*mc:(question|plan|todo)\b/i);
    if (control) {
      if (control[1].toLowerCase() !== 'question') return '';
      const inline = line.slice(control[0].length).match(/^[ \t]*(.*?)`{3,}[ \t]*$/);
      return questionHTML(fencedCode(line) ?? inline?.[1] ?? null, topic);
    }
    if (/^[ \t]*`{3,}[ \t]*mermaid\b/i.test(line)) {
      const source = fencedCode(line);
      if (source !== null) return window._mermaidPlaceholderHTML?.(source);
    }
    return null;
  });
}
