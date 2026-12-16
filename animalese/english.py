"""English text -> Animalese units.

The dictionary is the CMU Pronouncing Dictionary (first pronunciation per
word), exported at build time to data/en_cmudict.tsv.gz. ARPAbet phones are
reduced to a Mandarin-like initial + nucleus + coda so they can use the same
syllable bank as Chinese.

This is intentionally rough: English is not the target language, but word-level
syllables sound much closer to speech than letter names.
"""

from __future__ import annotations

import gzip
from functools import lru_cache
from pathlib import Path

from .model import Item
from .text import LETTERS

DATA_PATH = Path(__file__).with_name("data") / "en_cmudict.tsv.gz"

VOWELS = frozenset(
    "AA AE AH AO AW AY EH ER EY IH IY OW OY UH UW".split()
)
VOWEL_KEY = {
    "AA": "a", "AE": "a", "AH": "e", "AO": "o", "AW": "ao", "AY": "ai",
    "EH": "e", "ER": "e", "EY": "ei", "IH": "i", "IY": "i", "OW": "o",
    "OY": "o", "UH": "u", "UW": "u",
}
CONSONANT_KEY = {
    "B": "b", "CH": "ch", "D": "d", "DH": "d", "F": "f", "G": "g",
    "HH": "h", "JH": "j", "K": "k", "L": "l", "M": "m", "N": "n",
    "NG": "n", "P": "p", "R": "r", "S": "s", "SH": "sh", "T": "t",
    "TH": "s", "V": "v", "W": "w", "Y": "y", "Z": "z", "ZH": "r",
}
CODA_KEY = {
    "N": "n", "NG": "ng", "M": "m", "L": "l", "R": "r", "T": "t",
    "D": "d", "K": "k", "P": "p", "S": "s", "Z": "z", "F": "f",
    "V": "v", "TH": "s", "DH": "d", "SH": "s", "CH": "t", "JH": "d",
    "ZH": "r",
}
WEAK_WORDS = {
    "a", "an", "the", "of", "to", "and", "or", "but", "is", "are", "was",
    "were", "be", "been", "am", "do", "does", "did", "can", "could", "will",
    "would", "shall", "should", "may", "might", "must", "as", "at", "by",
    "for", "from", "in", "on", "with", "that", "this", "these", "those",
    "it", "its", "he", "she", "they", "we", "you", "i", "me", "my", "your",
    "our", "their", "his", "her", "them", "us",
}


@lru_cache(maxsize=2)
def load_cmudict(path: str | None = None) -> dict[str, tuple[str, ...]]:
    file = Path(path) if path else DATA_PATH
    if not file.exists():
        return {}
    out: dict[str, tuple[str, ...]] = {}
    with gzip.open(file, "rt", encoding="utf-8") as source:
        for line in source:
            word, _, phones = line.rstrip("\n").partition("\t")
            if word:
                out[word.lower()] = tuple(phones.split())
    return out


def _strip_stress(phone: str) -> str:
    return phone.rstrip("012")


class EnglishAnalyzer:
    """CMUdict word -> one unit per syllable."""

    def __init__(self, dict_path: str | None = None) -> None:
        self._dict_path = dict_path

    def items(self, word: str, at: int) -> list[Item]:
        phones = load_cmudict(self._dict_path).get(word.strip("'").lower())
        if not phones:
            return self._letters(word, at)
        vowel_positions = [i for i, phone in enumerate(phones) if _strip_stress(phone) in VOWELS]
        if not vowel_positions:
            return self._letters(word, at)
        items: list[Item] = []
        for n, position in enumerate(vowel_positions):
            start = 0 if n == 0 else vowel_positions[n - 1] + 1
            onset = phones[start:position]
            coda = phones[position + 1 :] if n == len(vowel_positions) - 1 else ()
            vowel = phones[position]
            base = _strip_stress(vowel)
            nucleus = VOWEL_KEY.get(base)
            if not nucleus:
                continue
            initial = ""
            for phone in onset:
                mapped = CONSONANT_KEY.get(_strip_stress(phone))
                if mapped:
                    initial = mapped
            coda_key = ""
            for phone in coda:
                mapped = CODA_KEY.get(_strip_stress(phone))
                if mapped:
                    coda_key = mapped
            key = f"{initial}{nucleus}{coda_key}"
            anchor = at + min(len(word) - 1, (position * len(word)) // len(phones))
            items.append(
                Item(
                    at=anchor,
                    key=key,
                    tone=0,
                    stress=vowel[-1:] in "12",
                    weak=word.lower() in WEAK_WORDS,
                )
            )
        return items or self._letters(word, at)

    def _letters(self, word: str, at: int) -> list[Item]:
        items: list[Item] = []
        for offset, ch in enumerate(word):
            if ch.isascii() and ch.isalpha():
                items.append(
                    Item(
                        at=at + offset,
                        key=LETTERS.get(ch.lower(), "la"),
                        tone=0,
                        stress=ch.isupper(),
                        weak=False,
                    )
                )
        return items
