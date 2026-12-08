"""Transient suggestions for a post's When and Media fields."""
from __future__ import annotations

import re

from mc.desk_storyboard import MAX_LINE


INSTRUCTION = f"""
When the newest user message instead asks for a time of day, a picture prompt,
or a video prompt for this post, use the same edit object with field "time",
"image_prompt", or "video_prompt" respectively. A time is local HH:MM in
24-hour time and includes no date. A prompt describes the visual in plain text
up to {MAX_LINE} characters. Set "suggest" to null. These are suggestions to
offer to the person. Do not select a date, render, or schedule anything.
"""


def normalize(field: object, value: str) -> str | None:
    value = value.strip()
    if field == 'time':
        return value if re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', value) else None
    if field in ('image_prompt', 'video_prompt'):
        return value if 0 < len(value) <= MAX_LINE else None
    return None
