// What the storyboard agent may see and change on a video render panel: its pick,
// its selected scenes, what it says, and ONE write, the engine and model. Never
// renders: a new pick only asks for a new free price, and Render keeps its own
// shown-price and passcode gates.

// The words the panel is showing about price and why a button is off.
const SHOWN = '[data-eng-not-connected], [data-eng-estimate], [data-eng-error], [data-scene-render-refusal], [data-scene-render-note], [data-scene-render-why]';

export function renderPanelAccess(st, host, engines) {
  const video = (engineId, modelId) => {
    const engine = (engines() || []).find((e) => e.id === engineId);
    if (!engine || !engine.connected?.ready) return false;
    return (engine.models || []).some((m) => m.kind === 'video' && m.model_id === modelId);
  };
  return {
    state() {
      if (!host.isConnected || !st.engineId || !st.modelId) return null;
      const shown = Array.from(host.querySelectorAll(SHOWN), (el) => el.textContent.trim().replace(/\s+/g, ' ')).filter(Boolean);
      return { engine_id: st.engineId, model_id: st.modelId, aspect_ratio: st.ratio,
        selected: [...(st.sceneState?.selected || [])], shown: shown.join(' | ').slice(0, 400) };
    },
    canPick: (pick) => host.isConnected && !!host.__engRefresh && video(pick.engine_id, pick.model_id),
    pick({ engine_id, model_id }) {
      st.engineId = engine_id;
      st.modelId = model_id;
      host.__engRefresh();
    },
  };
}
