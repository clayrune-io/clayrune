// ── Provider Settings section ─────────────────────────────────────────────
// Renders the Providers category inside _renderSettings(). Every provider —
// Claude included — is one row from the SAME component first-run setup's Agent
// connections step uses (provider-auth.js _renderProviderRow), so vendor
// setup is reachable from Settings at any time (F1) and no vendor is
// special-cased in how it looks.
function _renderProviderSettings(cfg) {
  const provs = _agentProviders || [];
  const defProv = cfg.default_provider || '';
  // Each vendor is one collapsible card (provider-collapse.js): a header line,
  // and the unchanged shared row as the body. Claude's API-credits block rides
  // inside Claude's body. The batch-install tick moves to the header so it
  // stays reachable while the card is collapsed.
  const rows = provs.map(p => window.ProviderCollapse.card(p, {
    defaultName: defProv,
    rowHTML: window._renderProviderRow(p, {
      mode: 'settings',
      defaultName: defProv,
      signInWhenOk: true,   // Settings keeps re-sign-in / account switching
      keyEntry: true,       // API-key vendors get their key field in the row
      selectInHeader: true, // the batch-install tick lives on the card header
      preferencesHTML: EnginePreferences.renderConnection(p.name),
    }),
    extraHTML: p.name === 'claude' && window.ApiCredits ? window.ApiCredits.render()
      : p.name === 'codex' && window.CodexKeyBilling ? window.CodexKeyBilling.render() : '',
  })).join('');

  // Section toolbar: batch install of the ticked not-installed rows (one
  // terminal, prerequisite handled once — F7) and a forced re-probe of every
  // vendor (F8).
  const anyMissing = provs.some(p => !p.installed);
  return `
    <div class="settings-section" id="settings-providers-section">
      <div class="settings-section-title">Connections</div>
      <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px"><!-- not a .settings-row: keeps the section a search "custom-content" unit so vendor names match -->
        <div>
          <div class="settings-label">Vendors</div>
          <div class="settings-hint">Connect a provider and choose its default model in the same card. CR manages internal-task models; custom overrides are under each provider's Advanced disclosure.</div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          ${anyMissing ? `<button type="button" class="btn-add" id="settings-prov-install-selected"
                  onclick="settingsInstallSelectedProviders(this)">Install selected</button>` : ''}
          <button type="button" class="btn-add" style="background:var(--surface3);color:var(--text)"
                  id="settings-prov-check-status" onclick="providerRefreshAll()">Check setup status</button>
        </div>
      </div>
      <div class="settings-row" style="margin-top:8px">
        <div>
          <div class="settings-label">Keep agent CLIs up to date</div>
          <div class="settings-hint">Once a day, updates each installed CLI (Claude, Codex, Gemini, Qwen, OpenCode, Aider) with the same tool it was installed with. Skips one while a chat is using it; one whose install method it cannot tell is only reported. Takes effect without a restart.</div>
        </div>
        <div class="settings-toggle ${cfg.cli_auto_update_enabled === false ? '' : 'on'}${VendorPreferenceDraft.settingDirty('cli_auto_update_enabled') ? ' is-draft' : ''}" id="settings-cli-auto-update" onclick="toggleSetting(this,'cli_auto_update_enabled')"></div>
      </div>
      <div class="prov-install-policy-note" style="font-size:11px;color:var(--text-faint);margin-top:6px">${esc(_providerInstallPolicyNoteText || '')}</div>
      <div class="prov-rows" style="display:flex;flex-direction:column;gap:8px;margin-top:8px">${rows || '<p class="settings-hint">Provider inventory is unavailable. Use Check setup status to retry.</p>'}</div>
    </div>`;
}



// ── Interop: re-expose for the cross-module caller. `_renderProviderSettings`
//    is interpolated into _renderSettings() by settings-drill.js (module 6)
//    at render time (runtime) — resolves the window prop. Its row component
//    (`_renderProviderRow`) and handlers come from provider-auth.js as
//    window props; `_agentProviders` is an inline global
//    resolved at call time. ──
window._renderProviderSettings = _renderProviderSettings;
