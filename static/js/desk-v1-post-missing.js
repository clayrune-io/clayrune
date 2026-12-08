import './desk-v1-youtube-post.js';

export function savedWhen(version, instant) {
  const stored = version?.publishedAt || version?.publishAt || '';
  return { day: instant, hour: instant && !/^\d{4}-\d{2}-\d{2}$/.test(stored) };
}

// Each check describes one version, including a draft before it has an account.
export function missing({ body, account, day, hour, assets = [] }) {
  const out = [];
  const text = String(body || '').trim();
  if (!text) out.push('text');
  if (!account) out.push('account');
  if (!day) out.push('date');
  if (!hour) out.push('time');
  const media = window.DeskV1MediaFormats.postMedia(account, assets);
  if (media.missing) out.push('media');
  const size = [...text].length;
  const yt = account?.platform === 'youtube' ? window.DeskV1YouTubePost.fields(text) : null;
  if ((account?.platform === 'x' && size > 280)
      || (account?.platform === 'instagram' && account.capability === 'assisted' && size > 2200)
      || (yt && ([...yt.title].length > 100 || [...yt.description].length > 5000))) out.push('text limit');
  return out;
}
