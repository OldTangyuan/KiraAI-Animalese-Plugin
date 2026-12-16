"""Text -> score.

ScoreBuilder is the language dispatcher: Han characters go to the Chinese
analyzer, Latin word runs go to the English analyzer, digits use Mandarin
names. Phrase assembly is shared, so all languages get the same pos/of/end
contract.
"""

from __future__ import annotations

from .english import EnglishAnalyzer
from .model import Item, Unit
from .text import DIGITS, PAUSE_MARKS, SPACE, WEAK, is_han, reading_for


def _marks(fragment: str) -> str:
    return "".join(ch for ch in fragment if ch in PAUSE_MARKS)


def assemble(text: str, items: list[Item]) -> list[Unit]:
    """Add phrase positions and closing marks to analyzer items."""
    if not items:
        return []
    items.sort(key=lambda item: item.at)
    out: list[Unit] = []
    start = 0
    for u in range(len(items) + 1):
        prev = items[u - 1].at if u > 0 else -1
        nxt = items[u].at if u < len(items) else len(text)
        between = text[prev + 1 : nxt]
        if u < len(items) and not _marks(between):
            continue
        end = _marks(between)
        if u == len(items):
            tail = text[prev + 1 :]
            end = _marks(tail) or end
        for k in range(start, u):
            item = items[k]
            out.append(
                Unit(
                    at=item.at,
                    key=item.key,
                    tone=item.tone,
                    stress=item.stress,
                    weak=item.weak,
                    pos=k - start,
                    of=u - start,
                    end=end,
                )
            )
        start = u
    return out


class ChineseAnalyzer:
    """One Han character -> one unit, using the generated reading table."""

    def items(self, ch: str, at: int) -> list[Item]:
        reading = reading_for(ch)
        key, tone = reading if reading else ("la", 0)
        return [Item(at=at, key=key, tone=tone, stress=False, weak=ch in WEAK)]


class ScoreBuilder:
    """Turn mixed Chinese/English/digit text into Animalese units.

    This is intentionally shallow: one reading per Han character, CMUdict first
    pronunciation for English, Mandarin names for digits.
    """

    def __init__(self, cmudict_path: str | None = None) -> None:
        self._chinese = ChineseAnalyzer()
        self._english = EnglishAnalyzer(cmudict_path)

    def build(self, text: str) -> list[Unit]:
        items: list[Item] = []
        i = 0
        while i < len(text):
            ch = text[i]
            if ch in PAUSE_MARKS or ch in SPACE:
                i += 1
                continue
            if is_han(ch):
                items.extend(self._chinese.items(ch, i))
                i += 1
                continue
            if ch.isdigit():
                items.append(Item(i, DIGITS[int(ch)], 0, False, False))
                i += 1
                continue
            if ch.isascii() and (ch.isalpha() or ch == "'"):
                j = i + 1
                while j < len(text) and text[j].isascii() and (text[j].isalpha() or text[j] == "'"):
                    j += 1
                word = text[i:j]
                items.extend(self._english.items(word, i))
                i = j
                continue
            i += 1
        return assemble(text, items)
