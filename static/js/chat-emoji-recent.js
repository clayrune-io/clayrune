import { CHAT_EMOJI_GROUPS } from './emoji-sets.js';

const STORAGE_KEY = 'mc.chatEmojiRecent';
const ROW_SIZE = 8; // One .cep-grid row at desktop and phone widths.
const CHAT_EMOJI = new Set(CHAT_EMOJI_GROUPS.flatMap(([, emoji]) => emoji));
let unsavedRecent = null;

export function readRecentChatEmoji() {
  if (unsavedRecent) return unsavedRecent;
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
    return Array.isArray(saved)
      ? [...new Set(saved.filter(emoji => CHAT_EMOJI.has(emoji)))].slice(0, ROW_SIZE)
      : [];
  } catch {
    return [];
  }
}

export function rememberChatEmoji(emoji) {
  const recent = readRecentChatEmoji();
  if (!CHAT_EMOJI.has(emoji)) return recent;
  const updated = [emoji, ...recent.filter(previous => previous !== emoji)].slice(0, ROW_SIZE);
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(updated));
    unsavedRecent = null;
  } catch {
    // Private or restricted storage can still keep recents in this page.
    unsavedRecent = updated;
  }
  return updated;
}
