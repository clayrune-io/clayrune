export function restartPickupSettingRow(cfg, {toggle}) {
  return `<div class="settings-row">
        <div>
          <div class="settings-label">Pick chats back up after a restart</div>
          <div class="settings-hint">Lets active Claude chats in streaming mode keep working through a Clayrune server restart and reconnect afterwards. Turning it on applies to new chat processes. Off by default. If you turn it off and restart before a chat finishes, you may lose its reply.</div>
        </div>
        ${toggle('agent_survive_restart_enabled', cfg.agent_survive_restart_enabled)}
      </div>`;
}
