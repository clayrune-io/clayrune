"""Which video models suit these scenes (MC-1304): plain word matching and ranking.

No I/O, no network, no AI call: the same input gives the same answer.

The vendor's description and tags are untrusted data. They are only ever searched
for the words listed here, so the only words that can reach a reason on screen
are Clayrune's own.
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

MAX_DESCRIPTION = 500
MAX_TAGS = 40
MAX_TAG = 40
MAX_SCENE_TEXT = 20_000
MAX_CARDS = 3

# Words in the saved scenes that show what they need.
_SCENE_WORDS = {
    'people': ('person', 'people', 'man', 'men', 'woman', 'women', 'child', 'children', 'kid', 'kids', 'boy',
               'girl', 'face', 'faces', 'hands', 'someone', 'crowd', 'founder', 'customer', 'team', 'family',
               'friend', 'friends', 'driver', 'passenger', 'character', 'characters', 'he', 'she'),
    'animated': ('clay', 'claymation', 'stop-motion', 'stop motion', 'animated', 'animation', 'cartoon',
                 'anime', 'illustration', 'illustrated', 'puppet', 'hand-drawn', 'hand drawn'),
    'camera': ('camera', 'pan across', 'pans', 'panning', 'zoom', 'zooms', 'dolly', 'tracking shot', 'orbit',
               'orbits', 'push in', 'pushes in', 'pull out', 'pulls out', 'pull back', 'pulls back', 'handheld',
               'drone shot', 'crane shot', 'tilts up', 'tilts down'),
    'same_face': ('same character', 'same person', 'same face', 'same man', 'same woman', 'same child'),
    'sound': ('says', 'said', 'speaks', 'speaking', 'talking', 'talks', 'voice', 'voiceover', 'voice-over',
              'narrator', 'narration', 'dialogue', 'sings', 'singing', 'music', 'sound', 'sounds'),
}
# Words looked for in the vendor's description and tags.
_VENDOR_WORDS = {
    'people': ('facial', 'face', 'human', 'people', 'character', 'portrait', 'identity', 'emotion', 'avatar',
               'acting', 'realistic'),
    'animated': ('claymation', 'clay', 'animation', 'animated', 'anime', 'cartoon', 'stylized', 'stylised',
                 'stop-motion', 'illustration'),
    'camera': ('camera-motion', 'camera', 'dolly', 'tracking'),
    'same_face': ('identity', 'consistent', 'consistency'),
    'sound': ('lip-sync', 'lip sync', 'audio', 'sound', 'voice', 'speech', 'dialogue'),
}
NEED_ORDER = ('people', 'animated', 'camera', 'same_face', 'sound', 'picture')
NEED_WORDS = {'people': 'people', 'animated': 'an animated or clay look', 'camera': 'camera movement',
              'same_face': 'the same face across scenes', 'sound': 'speech or sound',
              'picture': 'your opening picture'}


def clean(text: Any, limit: int) -> str:
    """Vendor text bounded and stripped of control and invisible characters."""
    if not isinstance(text, str):
        return ''
    text = text[:limit * 4]
    text = ''.join(' ' if unicodedata.category(c)[0] == 'C' else c for c in text)
    return re.sub(r'\s+', ' ', text).strip()[:limit]


def clean_tags(tags: Any) -> list[str]:
    if not isinstance(tags, list):
        return []
    return [t for t in (clean(t, MAX_TAG) for t in tags[:MAX_TAGS]) if t]


def _has(text: str, word: str) -> bool:
    """A whole word or phrase, not one that the text denies ("no audio")."""
    for hit in re.finditer(rf'(?<![\w-]){re.escape(word)}(?![\w-])', text):
        if not re.search(r'\b(no|not|without)[ -]$', text[:hit.start()]):
            return True
    return False


def scene_needs(scenes: list[dict], story: str = '') -> tuple[str, ...]:
    """What the selected scenes need, from their saved words and pictures."""
    texts = [f'{s.get("label") or ""}. {s.get("line") or ""}'[:MAX_SCENE_TEXT].lower() for s in scenes]
    everything = ' '.join(texts)[:MAX_SCENE_TEXT]
    look = f'{(story or "")[:MAX_SCENE_TEXT].lower()} {everything}'
    needs = set()
    for need in ('camera', 'sound'):
        if any(_has(everything, w) for w in _SCENE_WORDS[need]):
            needs.add(need)
    if any(_has(look, w) for w in _SCENE_WORDS['animated']):
        needs.add('animated')
    with_people = [t for t in texts if any(_has(t, w) for w in _SCENE_WORDS['people'])]
    if with_people:
        needs.add('people')
    if len(with_people) > 1 or any(_has(everything, w) for w in _SCENE_WORDS['same_face']):
        needs.add('same_face')
    if re.search(r'["“][^"”]{3,}["”]', everything):
        needs.add('sound')                      # a quoted line is something spoken
    if any(s.get('picture') for s in scenes):
        needs.add('picture')
    return tuple(n for n in NEED_ORDER if n in needs)


def match(needs: tuple[str, ...], description: Any, tags: Any, *, sound: str = 'unstated',
          first_frame: bool = False) -> dict:
    """Which needs a model answers, and where each answer comes from.

    `sound` is what the model's own settings do when Clayrune sends nothing:
    'on', 'off' or 'unstated'. Off beats any word the vendor uses about audio.
    """
    text = ' | '.join([clean(description, MAX_DESCRIPTION), *clean_tags(tags)]).lower()
    said: list[str] = []
    said_needs: list[str] = []
    matched: list[str] = []
    for need in needs:
        if need == 'picture':
            if first_frame:
                matched.append(need)
            continue
        if need == 'sound' and sound != 'unstated':
            if sound == 'on':
                matched.append(need)
            continue
        word = next((w for w in _VENDOR_WORDS[need] if _has(text, w)), None)
        if word:
            matched.append(need)
            said_needs.append(need)
            if word not in said:
                said.append(word)
    return {'matched': matched, 'words': said, 'word_needs': said_needs}


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1]


def match_reason(found: dict) -> str:
    """One plain sentence, naming where it comes from; '' when nothing matched."""
    if found['words']:
        quoted = _join([f'"{w}"' for w in found['words'][:3]])
        return (f'Higgsfield describes it as {quoted}. Your scenes need '
                f'{_join([NEED_WORDS[n] for n in found["word_needs"]])}.')
    if 'sound' in found['matched']:
        return 'Its Higgsfield settings include sound, and your scenes need speech or sound.'
    if 'picture' in found['matched']:
        return 'Its Higgsfield settings take your picture as the opening frame.'
    return ''


def _price(row: dict) -> float | None:
    value = row.get('credits')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def arrange(rows: list[dict]) -> dict:
    """Priced finalists -> up to three cards and a note.

    `rows` are in match order, each `{model_id, label, matched, reason, credits}`
    plus whatever the caller wants carried through. A row with no price is left
    out of the cards and counted, so it is never "the cheapest".
    """
    priced = [(i, r) for i, r in enumerate(rows) if _price(r) is not None]
    unpriced = len(rows) - len(priced)
    notes = []
    if unpriced:
        notes.append(f'{unpriced} model{"s" if unpriced != 1 else ""} that fit could not be priced, '
                     'so nothing is claimed about their cost.')
    if not priced:
        return {'cards': [], 'note': ' '.join(['No price came back, so there is nothing to suggest.', *notes])}
    by_price = sorted(priced, key=lambda p: (_price(p[1]), -len(p[1]['matched']), p[0]))
    by_match = sorted(priced, key=lambda p: (-len(p[1]['matched']), _price(p[1]), p[0]))
    cheapest, best = by_price[0][1], by_match[0][1]
    of = f'the {len(priced)} priced' if len(priced) > 1 else 'the only one priced'
    low = f'Lowest price of {of}, from a free Higgsfield price check.'
    cards = []

    def card(row: dict, title: str, reason: str) -> None:
        if len(cards) < MAX_CARDS and all(c['model_id'] != row['model_id'] for c in cards):
            cards.append({**row, 'title': title, 'reason': reason})

    if not best['matched']:
        notes.insert(0, 'Nothing stands out for these scenes in what Higgsfield says, so here is the cheapest that fits.')
        card(cheapest, 'Cheapest that fits', low)
        for _, row in by_price[1:2]:
            card(row, 'Another that fits', 'Its Higgsfield settings cover these scenes.')
    else:
        same = best['model_id'] == cheapest['model_id']
        card(best, 'Best match and best value' if same else 'Best match',
             f'{best["reason"]} It is also the lowest price of {of}.' if same and len(priced) > 1 else best['reason'])
        card(cheapest, 'Best value', low)
        for _, row in by_match:
            if all(c['model_id'] != row['model_id'] for c in cards):
                card(row, 'Another option', row['reason'] or 'Its Higgsfield settings cover these scenes.')
                break
    return {'cards': cards, 'note': ' '.join(notes)}
