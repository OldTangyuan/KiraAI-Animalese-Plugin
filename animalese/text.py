"""Text primitives shared by the score builder and the renderer.

The Chinese reading table is generated at build time by
scripts/build_zh_table.py; runtime code only needs JSON + numpy.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DATA_PATH = Path(__file__).with_name("data") / "zh_readings.json"

#: Digits are spoken as Mandarin names, matching the Animalese habit of
#: pronouncing numbers more clearly than prose.
DIGITS = ("ling", "yi", "er", "san", "si", "wu", "liu", "qi", "ba", "jiu")

#: A deliberately small Latin-letter inventory. This is not English G2P; it is
#: a fallback so mixed Chinese/Latin text still produces something speakable.
LETTERS = {
    "a": "a", "b": "bo", "c": "ci", "d": "de", "e": "e", "f": "fo",
    "g": "ge", "h": "he", "i": "i", "j": "ji", "k": "ke", "l": "le",
    "m": "mo", "n": "ne", "o": "o", "p": "po", "q": "qi", "r": "ri",
    "s": "si", "t": "te", "u": "u", "v": "v", "w": "wo", "x": "xi",
    "y": "yi", "z": "zi",
}

#: Mandarin function words that may be dropped when the voice is behind.
WEAK = set("的了吗呢啊呀吧哦啦么着过")

#: Characters that close a phrase and create a pause.
PAUSE_MARKS = set("，,、;；:：.。!！?？…~～")

SPACE = set(" \t\r\n\u3000")


def is_han(ch: str) -> bool:
    """True for the CJK Unified Ideographs block we have readings for."""
    return "\u4e00" <= ch <= "\u9fff"


@lru_cache(maxsize=4)
def load_readings(path: str | None = None) -> dict[str, tuple[str, int]]:
    """Load the generated character -> (toneless pinyin, tone) table."""
    file = Path(path) if path else DATA_PATH
    if not file.exists():
        return {}
    payload = json.loads(file.read_text(encoding="utf-8"))
    table = payload.get("readings", payload)
    out: dict[str, tuple[str, int]] = {}
    for key, chars in table.items():
        if not key or not key[-1].isdigit():
            continue
        syllable, tone = key[:-1], int(key[-1])
        for ch in chars:
            out.setdefault(ch, (syllable, tone))
    return out


def reading_for(ch: str) -> tuple[str, int] | None:
    return load_readings().get(ch)
