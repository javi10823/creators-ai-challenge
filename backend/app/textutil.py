"""Text hygiene at the two edges where outside text enters the system.

PostgreSQL cannot store a NUL character (\\u0000) in text or JSONB. A brand can type one, and
a model can emit one inside a quoted string (seen with the real model: it quoted the brand's
message with a trailing NUL, and the write of the deal sheet failed the whole run).
So both edges strip it: request bodies (schemas.py) and structured model output (llm.py).
"""

import re
from typing import Any


def clean_text(value: str) -> str:
    return value.replace("\x00", "")


def clean_deep(value: Any) -> Any:
    """Strip NULs from every string inside nested dicts, lists and tuples."""
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        return {clean_deep(k): clean_deep(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_deep(v) for v in value]
    if isinstance(value, tuple):
        return tuple(clean_deep(v) for v in value)
    return value


_EMOJI = re.compile(
    "[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d\u20e3]+", re.UNICODE
)


def strip_emoji(text: str) -> str:
    """Remove emoji (and the joiners that glue them). Used when the creator's voice says
    "no emojis": the prompt asks, this makes it true."""
    cleaned = _EMOJI.sub("", text)
    return re.sub(r"[ \t]+([.,!?;:])", r"\1", re.sub(r"[ \t]{2,}", " ", cleaned)).strip()


def forbids_emoji(voice: str) -> bool:
    return "no emoji" in voice.lower()
