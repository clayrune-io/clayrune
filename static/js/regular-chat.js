const label = 'Make this a regular chat';

export function regularChatFields(data) {
  return {
    canMakeRegular: !!data.can_make_regular,
    regularChatConversion: data.regular_chat_conversion || null,
  };
}

export function regularChatControl(session, sid) {
  if (!session || !sid) return '';
  const conversion = session.regularChatConversion;
  if (conversion) {
    const origin = ['schedule', 'steward', 'night-review'].includes(conversion.trigger_type)
      ? 'Converted from scheduled run' : 'Converted from guarded run';
    return `<div class="regular-chat-status"><span class="provider-badge">${origin}</span></div>`;
  }
  if (!session.canMakeRegular) return '';
  return `<div class="regular-chat-status"><button type="button" class="provider-badge attend-pill guarded" onclick="makeRegularChat(event, '${window.jsAttr(sid)}')">${label}</button></div>`;
}

export async function confirmRegularChat(projectId, sid) {
  const url = `${API_BASE}/api/project/${encodeURIComponent(projectId)}/agent/${encodeURIComponent(sid)}/make-regular`;
  try {
    const result = await window.humanProofFetch(url, { method: 'POST', body: {} }, {
      title: label,
      description: 'Your next message will reopen this conversation as a regular chat. Future scheduled runs will use a separate guarded chat.',
    });
    if (!result) return null;
    if (result.ok && result.body?.ok) return regularChatFields(result.body);
    showToast(result.body?.message || 'Could not convert this chat.', 3500);
  } catch (error) {
    showToast(error.message || 'Could not convert this chat.', 3500);
  }
  return null;
}
