// Shared When and Desk Home post chips, plus their existing detail sheet.
import { cardLine } from './desk-v1-post-missing-card.js';
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const _fx = () => window.DeskV1Store.state();
  const _fmtTime = window.DeskV1CalendarDates.fmtTime;

  function _findFamilyVersion(versionId) {
    for (const fam of (_fx().families || [])) {
      const v = (fam.versions || []).find((x) => x.id === versionId);
      if (v) return { family: fam, version: v };
    }
    return null;
  }

  // A chip on a HELD channel must read Held regardless of the version's own
  // state (Dave's review, point 1) — the channel being unreachable overrides
  // whatever the content's own workflow state is, same "held overrides
  // either" rule channelCapabilityCopy already applies to the row header.
  function _effectiveState(item, channel) {
    return (channel && channel.health === 'held') ? 'held' : item.version.state;
  }

  function _chipHTML(item, channel, display = {}) {
    const kit = window.DeskV1Kit;
    const state = display.state || _effectiveState(item, channel);
    const stateHTML = display.statusHTML || (kit ? kit.stateLabelHTML(state) : esc(state));
    const dashed = state === 'planned' ? ' desk-v1-cal-chip-dashed' : '';
    const videoGlyph = item.family.kind === 'video'
      ? '<span class="desk-v1-cal-chip-video" aria-hidden="true">▶</span> ' : '';
    const ask = window.DeskV1AgentButton.html({
      surface: 'piece', campaignId: item.family.campaignId, pieceId: item.family.id,
      projectId: item.family.projectId || _fx().campaigns.find((c) => c.id === item.family.campaignId)?.projectId,
      title: item.family.title, compact: true,
    });
    return `
      <div class="desk-v1-cal-entry" data-cal-preview-version="${esc(item.version.id)}"${display.attributes || ''}><button type="button" class="desk-v1-cal-chip${dashed}" data-chip-version="${esc(item.version.id)}"
          data-state="${esc(state)}" title="${esc(display.detail || item.family.title)}">
        <span class="desk-v1-cal-chip-line1">
          <span class="desk-v1-cal-chip-time">${item.when ? esc(_fmtTime(item.when)) : 'Unscheduled'}</span>
          ${display.accountsHTML || stateHTML}
        </span>
        <span class="desk-v1-cal-chip-title">${videoGlyph}${esc(item.family.title)}</span>
        ${display.campaignHTML || ''}
        ${display.campaignHTML ? stateHTML : ''}
        ${display.markHTML || ''}
        ${display.campaignHTML ? cardLine(item.family, (item.versions || [item]).map(({ version, channel: account, when }) => ({ version, account, when }))) : ''}
      </button>${window.DeskV1CalendarPreview.button(item.family.title)}${ask}${display.actionsHTML || ''}</div>`;
  }

  function bindChips(el, repaint, openPiece) {
    el.querySelectorAll('[data-chip-version]').forEach((chip) => {
      const openDetail = () => {
        const found = _findFamilyVersion(chip.dataset.chipVersion);
        if (!found) return;
        if (openPiece) openPiece(found.family, undefined, found.version.id);
        else window.DeskV1CalendarDetail.open(chip, found.family, found.version, repaint);
      };
      chip.onclick = () => {
        if (chip.classList.contains('desk-v1-cal-drag-suppress-click')) {
          chip.classList.remove('desk-v1-cal-drag-suppress-click');
          return;
        }
        openDetail();
      };
      chip.onkeydown = (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          openDetail();
        }
      };
    });
  }

  window.DeskV1CalendarCard = { html: _chipHTML, effectiveState: _effectiveState, findVersion: _findFamilyVersion, bindChips };
})();
