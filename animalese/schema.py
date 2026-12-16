"""Versioned JSON schema for a score.

Keeping the score as plain JSON is what makes the three layers independently
testable: an analyzer can be checked without audio, and a renderer can be
checked from a saved score.
"""

from __future__ import annotations

from typing import Any

from .model import Unit

SCORE_VERSION = 1


def unit_to_dict(unit: Unit) -> dict[str, Any]:
    return {
        "at": unit.at,
        "key": unit.key,
        "tone": unit.tone,
        "stress": unit.stress,
        "weak": unit.weak,
        "pos": unit.pos,
        "of": unit.of,
        "end": unit.end,
    }


def score_to_dict(text: str, units: list[Unit]) -> dict[str, Any]:
    return {
        "version": SCORE_VERSION,
        "text": text,
        "units": [unit_to_dict(unit) for unit in units],
    }


def score_from_dict(payload: dict[str, Any]) -> tuple[str, list[Unit]]:
    if payload.get("version") != SCORE_VERSION:
        raise ValueError(f"unsupported score version: {payload.get('version')!r}")
    units = [
        Unit(
            at=int(item["at"]),
            key=str(item["key"]),
            tone=int(item.get("tone", 0)),
            stress=bool(item.get("stress", False)),
            weak=bool(item.get("weak", False)),
            pos=int(item.get("pos", 0)),
            of=int(item.get("of", 1)),
            end=str(item.get("end", "")),
        )
        for item in payload.get("units", [])
    ]
    return str(payload.get("text", "")), units
