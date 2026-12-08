import { missing, savedWhen } from './desk-v1-post-missing.js';

function bodyFor(family, version) {
  const body = version?.body || family.body || '';
  if (family.kind === 'post') return body;
  const template = document.createElement('template');
  template.innerHTML = body;
  return template.content.textContent;
}

export function missingForVersions(family, entries) {
  return [...new Set(entries.flatMap(({ version, account, when }) => missing({
    body: bodyFor(family, version), account, ...savedWhen(version, when), assets: family.assets,
  })))];
}

export function cardLine(family, entries) {
  if (family.archivedAt || entries.every(({ version }) => version && window.DeskV1ComposerChannels.sent(version))) return '';
  const fields = missingForVersions(family, entries);
  return fields.length ? `<span class="dc-tray-missing" data-post-missing-card title="Missing: ${fields.join(', ')}">Missing: ${fields.slice(0, 2).join(', ')}${fields.length > 2 ? ` +${fields.length - 2}` : ''}</span>` : '';
}
