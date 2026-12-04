// Text -> HTML email body for agent-mail. JS port of the safe subset of
// tools/night-review/md_html.py. The Worker derives this from the signed text
// body; a client never supplies HTML. No links, no images, no URL-bearing
// attribute: this mail leaves from our sending domain, so the surface is minimal.
// Everything is escaped BEFORE parsing; raw HTML in the body stays visible text.
// All presentation is inline style because mail clients may drop stylesheets.

const escapeHtml = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#x27;');

const INLINE = /`([^`\n]+)`|\*\*([\s\S]+?)\*\*|(?<!\*)\*([^*\n]+)\*(?!\*)/g;
const HEADING = /^(#{1,3})\s+(.+)$/;
const LIST = /^\s*(?:([-*])\s+|(\d+)\.\s+)(.+)$/;
const FENCE = /^\s*(`{3,})[^`]*$/;
const DIVIDER_CELL = /^:?-{3,}:?$/;
const CELL_STYLE = 'border:1px solid #d8dee6;padding:7px 8px;vertical-align:top;';
const SIZES = { 1: 24, 2: 20, 3: 16 };

const br = (s) => s.replace(/\n/g, '<br>\n');

// Render already-escaped text; code spans are never interpreted again.
function inline(escaped) {
  const parts = [];
  let end = 0;
  for (const m of escaped.matchAll(INLINE)) {
    parts.push(br(escaped.slice(end, m.index)));
    const [whole, code, bold, italic] = m;
    if (code !== undefined) {
      parts.push('<code style="font-family:monospace;background:#f1f3f5;padding:1px 4px;'
        + `border-radius:3px;">${code}</code>`);
    } else if (bold !== undefined) parts.push(`<strong>${inline(bold)}</strong>`);
    else parts.push(`<em>${inline(italic)}</em>`);
    end = m.index + whole.length;
  }
  parts.push(br(escaped.slice(end)));
  return parts.join('');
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
  const lines = escapeHtml(text).split(/\r\n|\r|\n/);
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const fence = FENCE.exec(line);
    const heading = HEADING.exec(line);
    const item = LIST.exec(line);
    if (fence) {
      const closer = new RegExp(`^\\s*\`{${fence[1].length},}\\s*$`);
      i++;
      const code = [];
      while (i < lines.length && !closer.test(lines[i])) code.push(lines[i++]);
      if (i < lines.length) i++;
      blocks.push('<pre style="font-family:monospace;font-size:13px;background:#f1f3f5;padding:12px;'
        + 'border:1px solid #d8dee6;border-radius:4px;white-space:pre-wrap;overflow-wrap:anywhere;">'
        + `<code>${code.join('\n')}</code></pre>`);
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
      const table = ['<div style="overflow-x:auto;margin:16px 0;">',
        '<table style="border-collapse:collapse;font-family:Arial,Helvetica,sans-serif;font-size:13px;'
        + 'line-height:1.4;text-align:left;">', '<thead><tr>'];
      for (const c of header) {
        table.push(`<th scope="col" style="${CELL_STYLE}background:#e9eef5;font-weight:600;`
          + `white-space:nowrap;">${inline(c)}</th>`);
      }
      table.push('</tr></thead><tbody>');
      i += 2;
      let row = 0;
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        const row_cells = cells(lines[i]);
        // Malformed rows stay as text, never dropped cells.
        if (row_cells.length !== header.length || startsBlock(lines, i)) break;
        const color = row % 2 === 0 ? '#ffffff' : '#f5f7fa';
        table.push('<tr>');
        for (const c of row_cells) table.push(`<td style="${CELL_STYLE}background:${color};">${inline(c)}</td>`);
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
      blocks.push(`<p style="margin:0 0 14px;">${inline(paragraph.join('\n'))}</p>`);
    }
  }
  return '<!doctype html><html><head><meta charset="utf-8"></head>'
    + '<body style="margin:0;padding:0;background:#ffffff;color:#202124;">'
    + '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.55;'
    + 'max-width:860px;margin:0 auto;padding:24px;">'
    + `${blocks.join('\n')}</div></body></html>`;
}
