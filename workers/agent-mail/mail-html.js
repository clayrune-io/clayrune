// Text -> HTML email body for agent-mail. JS port of the safe subset of
// tools/night-review/md_html.py. The Worker derives this from the signed text
// body; a client never supplies HTML. No links, no images, no URL-bearing
// attribute: this mail leaves from our sending domain, so the surface is minimal.
// Everything is escaped BEFORE parsing; raw HTML in the body stays visible text.
// All presentation is inline style because mail clients may drop stylesheets.

const escapeHtml = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#x27;');

// Line regexes use [ \t], never \s: \s also matches U+2028 and friends, which `.`
// does not, and that mismatch backtracks quadratically on padded lines.
const CODE_SPAN = /`([^`\n]+)`/g;
const EMPHASIS = /\*\*([\s\S]+?)\*\*|(?<!\*)\*([^*\n]+)\*(?!\*)/g;
// Code-span slot sentinel is NUL: validateSend refuses a body containing it, and
// renderMailHtml refuses it too, so user text can never collide with a slot.
// Literal U+E000/U+E001 in the body are ordinary text and survive untouched.
const SLOT = /\0(\d+)\0/g;
const HEADING = /^(#{1,3})[ \t]+(.+)$/;
// A list marker is followed by exactly ONE space, then text. '-       12' and
// '-\t12' (a column in a fixed-width or tab-separated report) are not items.
const LIST = /^[ \t]*(?:([-*]) |(\d+)\. )([^ \t].*)$/;
const FENCE = /^[ \t]*(`{3,})[^`]*$/;
const DIVIDER_CELL = /^:?-{3,}:?$/;
const LINE_BREAKS = /\r\n|[\n\r\v\f\u0085\u2028\u2029]/;
// Fixed-width text keeps its columns as a monospace block, never reflowed prose:
// leading whitespace, a tab, an interior run of 3+ spaces, or a 2-space run that
// does not directly follow . ! ? : ; (two spaces after a sentence is prose).
const ALIGNED = /^[ \t]|\t|\S {3,}\S|[^\s.!?:;] {2}\S/;
// Escaped entities end in ';' but stand for typed characters (& < > quotes), not a sentence end.
const isAligned = (escapedLine) => ALIGNED.test(escapedLine.replace(/&(?:amp|lt|gt|quot|#x27);/g, '#'));
// Gmail clips a message body near 102 KB; past this the Worker sends text only.
export const MAX_HTML_BYTES = 90_000;
const PRE_STYLE = 'font-family:monospace;font-size:13px;background:#f1f3f5;padding:12px;'
  + 'border:1px solid #d8dee6;border-radius:4px;white-space:pre-wrap;overflow-wrap:anywhere;';
const SIZES = { 1: 24, 2: 20, 3: 16 };

const br = (s) => s.replace(/\n/g, '<br>\n');

// Emphasis over text whose code spans are already slots; plain runs get their
// slots swapped for the finished <code> element.
function emphasis(masked, spans) {
  const text = (s) => br(s).replace(SLOT, (_, n) => spans[Number(n)]);
  const parts = [];
  let end = 0;
  for (const m of masked.matchAll(EMPHASIS)) {
    parts.push(text(masked.slice(end, m.index)));
    parts.push(m[1] !== undefined ? `<strong>${emphasis(m[1], spans)}</strong>` : `<em>${emphasis(m[2], spans)}</em>`);
    end = m.index + m[0].length;
  }
  parts.push(text(masked.slice(end)));
  return parts.join('');
}

// Render already-escaped text. Code spans are lifted out first so a * or ** inside
// one is literal and never opens or closes emphasis; their content is not re-parsed.
function inline(escaped) {
  const spans = [];
  const masked = escaped.replace(CODE_SPAN, (_, code) => {
    spans.push('<code style="font-family:monospace;background:#f1f3f5;padding:1px 4px;'
      + `border-radius:3px;">${code}</code>`);
    return `\0${spans.length - 1}\0`;
  });
  return emphasis(masked, spans);
}

function cells(line) {
  line = line.trim();
  if (line.startsWith('|')) line = line.slice(1);
  if (line.endsWith('|') && !line.endsWith('\\|')) line = line.slice(0, -1);
  // A pipe in a code span or an escaped pipe is cell content, not a boundary.
  const out = [];
  let start = 0;
  for (const m of line.matchAll(/`[^`]*`|\\\||\|/g)) {
    if (m[0] === '|') {
      out.push(line.slice(start, m.index).trim().replaceAll('\\|', '|'));
      start = m.index + 1;
    }
  }
  out.push(line.slice(start).trim().replaceAll('\\|', '|'));
  return out;
}

function tableAt(lines, i) {
  if (i + 1 >= lines.length || !lines[i].includes('|')) return false;
  const header = cells(lines[i]);
  const divider = cells(lines[i + 1]);
  return header.length === divider.length && divider.every((c) => DIVIDER_CELL.test(c));
}

const startsBlock = (lines, i) => {
  const line = lines[i];
  return HEADING.test(line) || LIST.test(line) || FENCE.test(line) || line.trim() === '---'
    || tableAt(lines, i);
};

/** Return a complete HTML email for `text`. Supports headings 1-3, paragraphs,
 * **bold**, *italic*, `code`, flat lists, --- rules, ``` fences and GFM pipe
 * tables. Anything else, including link syntax, stays visible text. */
export function renderMailHtml(text) {
  if (typeof text !== 'string') throw new TypeError('mail_html_text_required');
  if (text.includes('\0')) throw new Error('mail_html_nul'); // reserved as the code-span slot sentinel
  const lines = escapeHtml(text).split(LINE_BREAKS);
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const fence = FENCE.exec(line);
    const heading = HEADING.exec(line);
    const item = LIST.exec(line);
    if (fence) {
      const closer = new RegExp(`^[ \\t]*\`{${fence[1].length},}[ \\t]*$`);
      i++;
      const code = [];
      while (i < lines.length && !closer.test(lines[i])) code.push(lines[i++]);
      if (i < lines.length) i++;
      blocks.push(`<pre style="${PRE_STYLE}"><code>${code.join('\n')}</code></pre>`);
    } else if (heading) {
      const level = heading[1].length;
      blocks.push(`<h${level} style="font-size:${SIZES[level]}px;line-height:1.3;margin:20px 0 10px;">`
        + `${inline(heading[2])}</h${level}>`);
      i++;
    } else if (line.trim() === '---') {
      blocks.push('<hr style="border:0;border-top:1px solid #d8dee6;margin:20px 0;">');
      i++;
    } else if (tableAt(lines, i)) {
      const header = cells(line);
      // Presentation lives on the table (attributes + one style), not on every
      // cell: per-cell styles took a 120x10 table from 2.7 KB to 120 KB.
      const table = ['<div style="overflow-x:auto;margin:16px 0;">',
        '<table border="1" cellpadding="7" cellspacing="0" style="border-collapse:collapse;'
        + 'border-color:#d8dee6;font-family:Arial,Helvetica,sans-serif;font-size:13px;line-height:1.4;">',
        '<thead><tr bgcolor="#e9eef5">'];
      for (const c of header) table.push(`<th align="left" scope="col">${inline(c)}</th>`);
      table.push('</tr></thead><tbody>');
      i += 2;
      let row = 0;
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        const row_cells = cells(lines[i]);
        // Malformed rows stay as text, never dropped cells.
        if (row_cells.length !== header.length || startsBlock(lines, i)) break;
        table.push(row % 2 === 0 ? '<tr valign="top">' : '<tr valign="top" style="background:#f5f7fa;">');
        for (const c of row_cells) table.push(`<td>${inline(c)}</td>`);
        table.push('</tr>');
        row++;
        i++;
      }
      table.push('</tbody></table></div>');
      blocks.push(table.join(''));
    } else if (item) {
      const ordered = item[2] !== undefined;
      const tag = ordered ? 'ol' : 'ul';
      const start = ordered && /^\d{1,9}$/.test(item[2]) ? ` start="${Number(item[2])}"` : '';
      const items = [`<${tag}${start} style="margin:12px 0;padding-left:26px;">`];
      while (i < lines.length) {
        const cur = LIST.exec(lines[i]);
        if (!cur || (cur[2] !== undefined) !== ordered) break;
        items.push(`<li style="margin:4px 0;">${inline(cur[3])}</li>`);
        i++;
      }
      items.push(`</${tag}>`);
      blocks.push(items.join(''));
    } else {
      const paragraph = [line];
      i++;
      while (i < lines.length && lines[i].trim() && !startsBlock(lines, i)) paragraph.push(lines[i++]);
      // Raw (escaped) lines, no inline Markdown: columns must line up as typed.
      blocks.push(paragraph.some(isAligned)
        ? `<pre style="${PRE_STYLE}">${paragraph.join('\n')}</pre>`
        : `<p style="margin:0 0 14px;">${inline(paragraph.join('\n'))}</p>`);
    }
  }
  const html = '<!doctype html><html><head><meta charset="utf-8"></head>'
    + '<body style="margin:0;padding:0;background:#ffffff;color:#202124;">'
    + '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.55;'
    + 'max-width:860px;margin:0 auto;padding:24px;">'
    + `${blocks.join('\n')}</div></body></html>`;
  // Callers treat a throw as "send text only" (email-sending.js).
  if (new TextEncoder().encode(html).length > MAX_HTML_BYTES) throw new Error('mail_html_too_large');
  return html;
}
