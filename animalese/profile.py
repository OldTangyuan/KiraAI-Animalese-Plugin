"""Voice profile: the user-facing knobs for pitch, timing, and timbre.

A profile is plain JSON so a plugin host can expose it as a config form. The
bank itself is an asset; the profile is portable configuration.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import json

TIMBRES = ("bank", "flat", "warm", "bright", "dark")


@dataclass(frozen=True, slots=True)
class VoiceProfile:
    name: str = "default"
    bank: str = ""
    pitch_hz: float = 380.0
    speed: float = 13.0
    pitch_jitter: float = 0.2
    tone_amount: float = 0.35
    pause_scale: float = 1.0
    gain: float = 0.9
    timbre: str = "bank"
    seed: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VoiceProfile:
        profile = cls(
            name=str(data.get("name", "default")),
            bank=str(data.get("bank", "")),
            pitch_hz=float(data.get("pitch_hz", 380.0)),
            speed=float(data.get("speed", 13.0)),
            pitch_jitter=float(data.get("pitch_jitter", 0.2)),
            tone_amount=float(data.get("tone_amount", 0.35)),
            pause_scale=float(data.get("pause_scale", 1.0)),
            gain=float(data.get("gain", 0.9)),
            timbre=str(data.get("timbre", "bank")),
            seed=int(data.get("seed", 0)),
        )
        if not 50.0 <= profile.pitch_hz <= 800.0:
            raise ValueError("pitch_hz must be 50..800")
        if not 1.0 <= profile.speed <= 30.0:
            raise ValueError("speed must be 1..30")
        if not 0.0 <= profile.pitch_jitter <= 2.0:
            raise ValueError("pitch_jitter must be 0..2")
        if not 0.0 <= profile.tone_amount <= 1.0:
            raise ValueError("tone_amount must be 0..1")
        if not 0.25 <= profile.pause_scale <= 3.0:
            raise ValueError("pause_scale must be 0.25..3")
        if not 0.1 <= profile.gain <= 1.0:
            raise ValueError("gain must be 0.1..1")
        if profile.timbre not in TIMBRES:
            raise ValueError(f"timbre must be one of {TIMBRES}")
        return profile

    @classmethod
    def load(cls, path: str | Path) -> VoiceProfile:
        source = Path(path)
        payload = json.loads(source.read_text(encoding="utf-8"))
        profile = cls.from_dict(payload)
        if profile.bank and not Path(profile.bank).is_absolute():
            profile = replace(profile, bank=str((source.parent / profile.bank).resolve()))
        return profile

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
