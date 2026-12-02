const TIER_FALLBACK_KEY = 'tier_fallback_mode';

export function renderTierFallbackSetting(config) {
  const modes = [['ask', 'Ask'], ['auto', 'Automatic'], ['off', 'Off']];
  return `<div class="settings-row">
    <div><label class="settings-label" for="tier-fallback-mode">Model tier fallback</label>
      <div class="settings-hint">Use a lower model on the same provider when a model reaches its limit. Background runs need Automatic to switch tiers.</div></div>
    <select class="settings-select" id="tier-fallback-mode" onchange="saveSetting('${TIER_FALLBACK_KEY}',this.value)">
      ${modes.map(([value, label]) => `<option value="${value}" ${(config[TIER_FALLBACK_KEY] || 'ask') === value ? 'selected' : ''}>${label}</option>`).join('')}
    </select>
  </div>`;
}

export async function enableAutomatic() {
  const result = await humanProofFetch(API_BASE + '/api/config', {
    method: 'PUT',
    body: JSON.stringify({ [TIER_FALLBACK_KEY]: 'auto' }),
  }, {
    title: 'Always fall back',
    description: 'Confirm with your dashboard passcode. This also enables lower-tier models for background runs.',
  });
  if (result === null) return false;
  if (!result.ok) throw new Error(result.body?.error || 'Failed to save Model tier fallback');
  if (window._globalConfig) window._globalConfig[TIER_FALLBACK_KEY] = 'auto';
  window.EnginePreferences?.invalidate();
  return true;
}
