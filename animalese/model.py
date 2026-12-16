"""Shared score model.

A Unit is the stable contract between analyzers and players. An Item is the
pre-phrase form produced by a language analyzer; phrase assembly adds pos /
of / end.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Item:
    at: int
    key: str
    tone: int
    stress: bool
    weak: bool


@dataclass(frozen=True, slots=True)
class Unit:
    """One spoken syllable.

    at is the Python string index of the character whose reveal starts the
    unit. pos / of place it in its phrase; end holds the punctuation that
    closes the phrase (empty for an unterminated tail).
    """

    at: int
    key: str
    tone: int
    stress: bool
    weak: bool
    pos: int
    of: int
    end: str
