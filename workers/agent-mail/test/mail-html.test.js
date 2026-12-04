import test from 'node:test';
import assert from 'node:assert/strict';
import { renderMailHtml } from '../mail-html.js';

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

test('GFM table: header, divider, zebra rows, inline styles only', () => {
  const html = renderMailHtml('| Sym | Qty |\n|:---|---:|\n| AAPL | 5 |\n| MSFT | 7 |\n\nafter');
  assert.equal((html.match(/<th /g) || []).length, 2);
  assert.equal((html.match(/<td /g) || []).length, 4);
  assert.ok(html.includes('background:#ffffff;">AAPL'));
  assert.ok(html.includes('background:#f5f7fa;">MSFT'));
  assert.ok(!html.includes('<style') && !html.includes('class='));
  assert.ok(html.includes('>after</p>'));
});

test('tables work without leading/trailing pipes and with escaped pipes and code pipes', () => {
  const html = renderMailHtml('a | b\n--- | ---\nx \\| y | `p|q`');
  assert.equal((html.match(/<td /g) || []).length, 2);
  assert.ok(html.includes('x | y'));
  assert.ok(html.includes('p|q</code>'));
});

test('malformed table rows stay text; no cells are dropped', () => {
  const html = renderMailHtml('| a | b |\n|---|---|\n| 1 | 2 |\n| only one |\n| 3 | 4 |');
  assert.equal((html.match(/<td /g) || []).length, 2);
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

test('16 KiB of hostile markdown renders quickly and stays escaped', () => {
  const nasty = ('**' + '*a'.repeat(50) + '|`').repeat(150).slice(0, 16_384);
  const t = Date.now();
  const html = renderMailHtml(nasty + '\n<script>');
  assert.ok(Date.now() - t < 1500);
  assert.ok(!html.includes('<script>'));
});
