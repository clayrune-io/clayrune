import test from 'node:test';
import assert from 'node:assert/strict';
import { renderMailHtml, MAX_HTML_BYTES } from '../mail-html.js';

const body = (html) => html.slice(html.indexOf('padding:24px;">') + 'padding:24px;">'.length, -'</div></body></html>'.length);

test('output is a full document and never contains links, images or url attributes', () => {
  const html = renderMailHtml('# T\n\n[x](https://evil.example/p) ![i](https://evil.example/i.png) <https://a.example>\n\n'
    + '| a | b |\n|---|---|\n| [l](https://evil.example) | 2 |');
  assert.match(html, /^<!doctype html><html>/);
  assert.ok(!/<a[\s>]/i.test(html) && !/<img/i.test(html));
  assert.ok(!/\b(href|src|srcset|action|formaction|background)=/i.test(html));
  assert.ok(!/url\(/i.test(html));
});

test('link syntax stays visible text', () => {
  const html = renderMailHtml('see [docs](https://example.com/x) now');
  assert.ok(html.includes('see [docs](https://example.com/x) now'));
  assert.ok(!html.includes('<a'));
});

test('escapes script tags, attribute quotes and entities', () => {
  const html = renderMailHtml('<script>alert(1)</script>\n\n" onmouseover="x" \' onload=\'y\' &amp;');
  assert.ok(!html.includes('<script'));
  assert.ok(html.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));
  assert.ok(html.includes('&quot; onmouseover=&quot;x&quot;'));
  assert.ok(html.includes('&#x27; onload=&#x27;y&#x27;'));
  assert.ok(html.includes('&amp;amp;'));
});

test('html inside table cells, headings, lists and code stays text', () => {
  const html = renderMailHtml('## <img src=x onerror=1>\n\n| <b>h</b> | h2 |\n|---|---|\n| <script>x</script> | `<i>` |\n\n- <u>item</u>\n\n```\n<div>raw</div>\n```');
  for (const tag of ['<img', '<b>', '<script', '<i>', '<u>', '<div>raw']) assert.ok(!html.includes(tag), tag);
  assert.ok(html.includes('&lt;b&gt;h&lt;/b&gt;'));
  assert.ok(html.includes('<code style="font-family:monospace;background:#f1f3f5;padding:1px 4px;border-radius:3px;">&lt;i&gt;</code>'));
  assert.ok(html.includes('&lt;div&gt;raw&lt;/div&gt;'));
});

test('headings 1-3, paragraphs with <br>, bold, italic, code', () => {
  const html = renderMailHtml('# One\n## Two\n### Three\n#### Four\n\nline a\nline b **bold** *it* `c*d*`');
  assert.match(html, /<h1 [^>]*>One<\/h1>/);
  assert.match(html, /<h2 [^>]*>Two<\/h2>/);
  assert.match(html, /<h3 [^>]*>Three<\/h3>/);
  assert.ok(html.includes('#### Four'));
  assert.ok(html.includes('line a<br>\nline b <strong>bold</strong> <em>it</em> '));
  assert.ok(html.includes('>c*d*</code>')); // code span not re-parsed
});

test('flat lists, rules and fences', () => {
  const html = renderMailHtml('- a\n- b\n\n1. x\n2. y\n\n---\n\n```js\nlet a = 1;\n  b\n```\nafter');
  assert.ok(html.includes('<ul ') && html.includes('<li style="margin:4px 0;">a</li>'));
  assert.ok(html.includes('<ol start="1" '));
  assert.ok(html.includes('<hr '));
  assert.ok(html.includes('<code>let a = 1;\n  b</code></pre>'));
  assert.ok(html.includes('>after</p>'));
});

test('GFM table: header, divider, zebra on odd rows only, no per-cell styles', () => {
  const html = renderMailHtml('| Sym | Qty |\n|:---|---:|\n| AAPL | 5 |\n| MSFT | 7 |\n\nafter');
  assert.equal((html.match(/<th /g) || []).length, 2);
  assert.equal((html.match(/<td>/g) || []).length, 4);
  assert.ok(/<table border="1" cellpadding="7" cellspacing="0" style="[^"]*border-collapse:collapse;[^"]*border-color:/.test(html));
  assert.ok(html.includes('<tr bgcolor="#e9eef5">'));
  assert.equal((html.match(/<tr valign="top">/g) || []).length, 1); // AAPL
  assert.equal((html.match(/<tr valign="top" style="background:#f5f7fa;">/g) || []).length, 1); // MSFT
  assert.ok(/<td>AAPL<\/td>/.test(html) && /<td>MSFT<\/td>/.test(html));
  assert.ok(!/<t[dh][^>]*style=/.test(html));
  assert.ok(!html.includes('<style') && !html.includes('class='));
  assert.ok(html.includes('>after</p>'));
});

test('tables work without leading/trailing pipes and with escaped pipes and code pipes', () => {
  const html = renderMailHtml('a | b\n--- | ---\nx \\| y | `p|q`');
  assert.equal((html.match(/<td>/g) || []).length, 2);
  assert.ok(html.includes('x | y'));
  assert.ok(html.includes('p|q</code>'));
});

test('malformed table rows stay text; no cells are dropped', () => {
  const html = renderMailHtml('| a | b |\n|---|---|\n| 1 | 2 |\n| only one |\n| 3 | 4 |');
  assert.equal((html.match(/<td>/g) || []).length, 2);
  assert.ok(html.includes('| only one |'));
  assert.ok(html.includes('| 3 | 4 |'));
});

test('a header with no matching divider is not a table', () => {
  for (const md of ['| a | b |\n| 1 | 2 |', '| a | b |\n|---|', '| a | b |\n|--|--|']) {
    const html = renderMailHtml(md);
    assert.ok(!html.includes('<table'), md);
    assert.ok(html.includes('| a | b |'), md);
  }
});

test('CRLF input, empty-ish input and non-string input', () => {
  assert.ok(renderMailHtml('a\r\nb').includes('a<br>\nb'));
  assert.equal(body(renderMailHtml('   \n\n')), '');
  assert.throws(() => renderMailHtml(undefined), /mail_html_text_required/);
  assert.throws(() => renderMailHtml(5), /mail_html_text_required/);
});

const LS = String.fromCharCode(0x2028), PS = String.fromCharCode(0x2029), NEL = String.fromCharCode(0x85);
const KIB16 = 16_384;
const fit = (s) => s.slice(0, KIB16);

test('fixed-width paragraph keeps its columns in a monospace pre-wrap block; no inline Markdown', () => {
  const html = renderMailHtml('Open    Closed\n        12\n\nUp **x**  `y`');
  assert.ok(html.includes('white-space:pre-wrap'));
  assert.ok(html.includes('>Open    Closed\n        12</pre>'));
  assert.ok(html.includes('>Up **x**  `y`</pre>')); // not bold, not code
  assert.ok(!html.includes('<strong>') && !html.includes('<code'));
  assert.ok(!html.includes('<p '));
  assert.ok(renderMailHtml('<b>  a</b>').includes('&lt;b&gt;  a&lt;/b&gt;</pre>')); // still escaped
});

test('a paragraph with any leading-whitespace line or tab becomes a pre block', () => {
  for (const md of ['text\n  indented', ' lead', 'a\tb', 'one\ntwo   three']) {
    assert.ok(/<pre /.test(renderMailHtml(md)), JSON.stringify(md));
  }
});

test('plain prose (single spaces, trailing space) is unchanged: <p> with inline Markdown', () => {
  const html = renderMailHtml('A normal sentence with **bold** and `code`.\nSecond line. ');
  assert.ok(html.includes('<p style="margin:0 0 14px;">A normal sentence with <strong>bold</strong> and <code '));
  assert.ok(!html.includes('<pre '));
});

test('a dash/number column under a header stays in the aligned block, not a bullet', () => {
  const html = renderMailHtml('Open    Closed\n-       12');
  assert.ok(html.includes('>Open    Closed\n-       12</pre>'));
  assert.ok(!html.includes('<ul') && !html.includes('<li'));
  const num = renderMailHtml('Open    Closed\n1.      12');
  assert.ok(num.includes('>Open    Closed\n1.      12</pre>') && !num.includes('<ol'));
  assert.ok(renderMailHtml('*       12').includes('>*       12</pre>'));
});

test('a list item is the marker, exactly one space, then a non-space', () => {
  for (const md of ['- x', '* x', '1. x', '  - x']) {
    assert.ok(/<li /.test(renderMailHtml(md)), JSON.stringify(md));
  }
  for (const md of ['-  x', '1.  x', '-   x', '- ', '-', '-\tx', '1.\tx']) {
    assert.ok(!/<li /.test(renderMailHtml(md)), JSON.stringify(md));
  }
});

test('two spaces after sentence punctuation stay prose; other 2-space runs and 3+ go monospace', () => {
  for (const end of ['.', '!', '?', ':', ';']) {
    const html = renderMailHtml(`Daily **summary**${end}  No changes.`);
    assert.ok(html.includes('<strong>summary</strong>') && !html.includes('<pre '), end);
  }
  assert.ok(!renderMailHtml('Daily **summary**.  No changes.').includes('<pre '));
  for (const md of ['a  b', 'Name  Qty', '**x**  y', 'end.   Next', 'a.  b   c']) {
    assert.ok(/<pre /.test(renderMailHtml(md)), JSON.stringify(md));
  }
});

test('literal U+E000/U+E001 survive; NUL (the slot sentinel) is refused', () => {
  const lo = String.fromCharCode(0xe000), hi = String.fromCharCode(0xe001);
  const html = renderMailHtml(`a ${lo}0${hi} and \`code\` ${lo}1${hi}`);
  assert.ok(html.includes(`a ${lo}0${hi} and `) && html.includes(`</code> ${lo}1${hi}`));
  assert.equal((html.match(/<code /g) || []).length, 1);
  assert.throws(() => renderMailHtml('a\0b'), /mail_html_nul/);
  assert.throws(() => renderMailHtml('`x` \x000\0'), /mail_html_nul/);
});

test('a code span inside emphasis keeps its literal asterisks', () => {
  const bold = renderMailHtml('**bold `a**b` end**');
  assert.ok(bold.includes('<strong>bold <code style="font-family:monospace;background:#f1f3f5;padding:1px 4px;border-radius:3px;">a**b</code> end</strong>'));
  const cell = renderMailHtml('| h |\n|---|\n| **x `a**b` y** |');
  assert.ok(cell.includes('<td><strong>x <code') && cell.includes('>a**b</code> y</strong></td>'));
  assert.ok(renderMailHtml('*it `a*b` it*').includes('<em>it <code'));
  assert.ok(renderMailHtml('`**` and **z**').includes('>**</code> and <strong>z</strong>'));
  // Private-use slot characters in the input cannot forge a code slot.
  assert.ok(!renderMailHtml(String.fromCharCode(0xe000) + '0' + String.fromCharCode(0xe001)).includes('<code'));
});

test('120x10 table stays small: per-cell styles are gone', () => {
  const row = (cells) => cells.join('|');
  const head = row(Array.from({ length: 10 }, (_, i) => String.fromCharCode(97 + i)));
  const rows = Array.from({ length: 120 }, (_, r) => row(Array.from({ length: 10 }, (_, c) => String((r + c) % 10))));
  const md = [head, row(Array(10).fill('---')), ...rows].join('\n');
  const html = renderMailHtml(md);
  assert.equal((html.match(/<td>/g) || []).length, 1200);
  assert.ok(Buffer.byteLength(html) < 25_000, `html ${Buffer.byteLength(html)} bytes`);
  assert.ok(Buffer.byteLength(html) < Buffer.byteLength(md) * 12);
});

test('HTML over MAX_HTML_BYTES throws (callers fall back to text only); just under renders', () => {
  assert.equal(MAX_HTML_BYTES, 90_000);
  const para = (n) => Array.from({ length: n }, (_, i) => `line ${i}`).join('\n');
  // Each line becomes "line N<br>\n": find a size that straddles the cap.
  let lo = 1, hi = 16_000;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    let ok = true;
    try { renderMailHtml(para(mid)); } catch { ok = false; }
    if (ok) lo = mid; else hi = mid - 1;
  }
  assert.ok(Buffer.byteLength(renderMailHtml(para(lo))) <= MAX_HTML_BYTES);
  if (lo < 16_000) assert.throws(() => renderMailHtml(para(lo + 1)), /mail_html_too_large/);
  // Many small fences expand a ~16 KiB body past the cap.
  assert.throws(() => renderMailHtml(fit('```\n'.repeat(5000))), /mail_html_too_large/);
});

test('16 KiB adversarial bodies render in under 50 ms each and stay escaped', () => {
  const pad = ' '.repeat(40);
  const cases = {
    heading_pad_ls: fit(('#' + pad + LS).repeat(KIB16)),
    heading_ls_only: '# ' + (' ' + LS).repeat(8000),
    heading_spaces_x_ls: '#' + ' '.repeat(16_000) + 'x' + LS,
    list_spaces_x_ls: '-' + ' '.repeat(16_000) + 'x' + LS,
    ordered_spaces_x_ps: '1.' + ' '.repeat(16_000) + 'x' + PS,
    fence_spaces_x_nel: '```' + ' '.repeat(16_000) + 'x' + NEL,
    list_pad_ls: fit(('-' + pad + LS).repeat(KIB16)),
    list_pad_ps: fit(('1.' + pad + PS).repeat(KIB16)),
    fence_pad_nel: fit(('```' + pad + NEL).repeat(KIB16)),
    heading_spaces: '#' + ' '.repeat(16_000),
    list_spaces: '- ' + ' '.repeat(16_000) + 'x',
    bold_stars: '**' + '*a'.repeat(8000),
    bold_open: '**a '.repeat(4000),
    star_runs: '*'.repeat(KIB16),
    backticks: '`a'.repeat(8000),
    table_ish: '|`'.repeat(8000),
    big_table: fit('| a | b |\n|---|---|\n' + '| 1 | 2 |\n'.repeat(1500)),
    pipes_lines: fit('|\n'.repeat(KIB16)),
    aligned: fit('a  b\n'.repeat(KIB16)),
    code_in_bold: fit('**`a**b`'.repeat(KIB16)),
    mixed: fit(('**' + '*a'.repeat(50) + '|`').repeat(KIB16)),
  };
  for (const [name, md] of Object.entries(cases)) {
    const start = process.hrtime.bigint();
    let html = '';
    try { html = renderMailHtml(md + '\n<script>'); } catch (error) { assert.match(error.message, /mail_html_too_large/, name); }
    const ms = Number(process.hrtime.bigint() - start) / 1e6;
    assert.ok(ms < 50, `${name}: ${ms.toFixed(1)} ms`);
    assert.ok(!html.includes('<script>'), name);
  }
});

test('a typed & < > " \' before a 2-space gap is not mistaken for sentence punctuation', () => {
  for (const md of ['<b>  a</b>', 'x &  y', 'a >  b', 'say "  hi', "it '  s"]) {
    assert.ok(/<pre /.test(renderMailHtml(md)), JSON.stringify(md));
  }
});

test('tab-separated report keeps its rows; a tab after a marker is not a list item', () => {
  const html = renderMailHtml('Open\tClosed\n-\t12\n7\t30');
  assert.ok(html.includes('>Open\tClosed\n-\t12\n7\t30</pre>'));
  assert.ok(!html.includes('<ul') && !html.includes('<li'));
  const num = renderMailHtml('Open\tClosed\n1.\t12');
  assert.ok(num.includes('>Open\tClosed\n1.\t12</pre>') && !num.includes('<ol'));
});
