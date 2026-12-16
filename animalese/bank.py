"""A procedural, pitch-flat Mandarin syllable bank.

This is the placeholder instrument for the basic version. It is not a TTS
voice: each unit is a short formant-shaped buzz built from a saw source and a
few Gaussian formant peaks. The point is to exercise the score/playback
architecture without shipping game audio or depending on a cloud voice.

A real bank can replace this later: same contract (base_hz + one short unit
per bank key), better samples.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Protocol

import numpy as np

from .text import LETTERS, load_readings
from .wav import read_wav, write_wav

BASE_HZ = 200.0
SAMPLE_RATE = 48000
UNIT_SECONDS = 0.14

INITIALS = (
    "zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l",
    "g", "k", "h", "j", "q", "x", "r", "z", "c", "s",
)

ONSET_KIND = {
    "b": "plosive", "p": "plosive", "d": "plosive", "t": "plosive",
    "g": "plosive", "k": "plosive",
    "f": "fricative", "s": "fricative", "sh": "fricative",
    "x": "fricative", "h": "fricative",
    "j": "affricate", "q": "affricate", "z": "affricate",
    "c": "affricate", "zh": "affricate", "ch": "affricate",
    "m": "nasal", "n": "nasal",
    "l": "liquid", "r": "liquid",
}

#: F1/F2/F3 targets. These are coarse on purpose: Animalese is a caricature,
#: not a phonetically accurate formant synthesiser.
FORMANTS = {
    "a": ((800, 90, 1.0), (1200, 130, 0.65), (2500, 200, 0.35)),
    "e": ((500, 80, 1.0), (1500, 130, 0.60), (2500, 200, 0.35)),
    "i": ((300, 70, 1.0), (2200, 130, 0.55), (3000, 200, 0.30)),
    "o": ((500, 80, 1.0), (900, 120, 0.70), (2400, 200, 0.35)),
    "u": ((350, 70, 1.0), (800, 120, 0.65), (2300, 200, 0.30)),
    "v": ((300, 70, 1.0), (1800, 130, 0.55), (2300, 200, 0.30)),
}

VOWELS = "aeiouv"


def _split_key(key: str) -> tuple[str, str]:
    """(onset kind, final) for a pinyin-like bank key."""
    key = key.lower().replace("ü", "v")
    if key.startswith("y"):
        rest = key[1:]
        if rest.startswith("u"):
            rest = "v" + rest[1:]
        return "glide", rest
    if key.startswith("w"):
        return "glide", key[1:]
    for initial in INITIALS:
        if key.startswith(initial):
            return ONSET_KIND[initial], key[len(initial) :]
    return "none", key


CODA_SUFFIXES = ("ng", "n", "m", "l", "r", "t", "d", "k", "p", "s", "z", "f", "v")
NASAL_CODAS = {"n", "ng", "m"}
LIQUID_CODAS = {"l", "r"}
FRICATIVE_CODAS = {"s", "z", "f", "v"}
PLOSIVE_CODAS = {"t", "d", "k", "p"}


def _nucleus_coda(final: str) -> tuple[str, str]:
    coda = ""
    body = final
    for suffix in CODA_SUFFIXES:
        candidate = body[: -len(suffix)] if body.endswith(suffix) else ""
        if candidate and any(ch in VOWELS for ch in candidate):
            coda, body = suffix, candidate
            break
    if body in ("iu", "ui", "un"):
        nucleus = body[-1] if body[-1] in VOWELS else "u"
    elif body.startswith(("i", "u", "v")) and len(body) > 1:
        nucleus = next((c for c in body[1:] if c in VOWELS), body[0])
    else:
        nucleus = next((c for c in body if c in VOWELS), "a")
    return nucleus, coda


def _shape(source: np.ndarray, peaks, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Apply a smooth formant envelope by filtering in the frequency domain."""
    n = len(source)
    if n == 0:
        return source
    spectrum = np.fft.rfft(source)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    env = np.full_like(freqs, 0.015)
    for freq, bandwidth, gain in peaks:
        env += gain * np.exp(-0.5 * ((freqs - freq) / bandwidth) ** 2)
    # Animalese is deliberately band-limited; keep the top end soft.
    env *= 1.0 / (1.0 + np.exp((freqs - 5200.0) / 250.0))
    return np.fft.irfft(spectrum * env, n)


def _saw(n: int, start: float = 200.0, end: float = 185.0) -> np.ndarray:
    f0 = np.linspace(start, end, n)
    phase = np.cumsum(2.0 * np.pi * f0 / SAMPLE_RATE)
    return 2.0 * ((phase / (2.0 * np.pi)) % 1.0) - 1.0


def _normalize(audio: np.ndarray, peak: float = 0.85) -> np.ndarray:
    top = float(np.max(np.abs(audio))) if len(audio) else 0.0
    if top < 1e-9:
        return audio
    return audio / top * peak


def _envelope(audio: np.ndarray) -> np.ndarray:
    n = len(audio)
    if n == 0:
        return audio
    attack = min(n, int(0.005 * SAMPLE_RATE))
    release = min(n, int(0.020 * SAMPLE_RATE))
    env = np.ones(n)
    if attack:
        env[:attack] = np.linspace(0.0, 1.0, attack)
    if release:
        env[-release:] = np.linspace(1.0, 0.0, release)
    return audio * env


def _xfade(a: np.ndarray, b: np.ndarray, ms: float = 5.0) -> np.ndarray:
    if len(a) == 0:
        return b
    if len(b) == 0:
        return a
    k = min(int(ms * SAMPLE_RATE / 1000.0), len(a), len(b))
    if k < 2:
        return np.concatenate([a, b])
    fade = np.linspace(0.0, 1.0, k)
    return np.concatenate([a[:-k], a[-k:] * (1.0 - fade) + b[:k] * fade, b[k:]])


def _noise(n: int, rng: np.random.Generator) -> np.ndarray:
    return rng.normal(0.0, 1.0, n)


def _vowel(nucleus: str, n: int, rng: np.random.Generator) -> np.ndarray:
    source = _saw(n, 200.0, 185.0) + 0.03 * _noise(n, rng)
    return _normalize(_shape(source, FORMANTS.get(nucleus, FORMANTS["a"])))


def _onset(kind: str, n: int, rng: np.random.Generator, nucleus: str) -> np.ndarray:
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    if kind == "plosive":
        burst = _shape(_noise(n, rng), ((1800, 500, 1.0), (900, 300, 0.4)))
        decay = np.exp(-np.linspace(0.0, 1.0, n) * 4.0)
        return _normalize(burst * decay)
    if kind == "fricative":
        noise = _shape(_noise(n, rng), ((3500, 900, 1.0), (2200, 500, 0.5)))
        return _normalize(_envelope(noise))
    if kind == "affricate":
        half = n // 2
        burst = _shape(_noise(half, rng), ((2000, 450, 1.0), (1000, 300, 0.4)))
        fric = _shape(_noise(n - half, rng), ((3600, 900, 1.0), (2200, 500, 0.5)))
        return _normalize(np.concatenate([burst, fric]))
    if kind == "nasal":
        source = _saw(n, 120.0, 110.0) + 0.05 * _noise(n, rng)
        return _normalize(_shape(source, ((250, 70, 1.0), (1000, 180, 0.4), (2200, 300, 0.2))))
    if kind in ("liquid", "glide"):
        source = _saw(n, 180.0, 170.0) + 0.04 * _noise(n, rng)
        return _normalize(_shape(source, FORMANTS.get(nucleus, FORMANTS["a"])) * 0.7)
    return np.zeros(n, dtype=np.float32)


def _coda(coda: str, n: int, rng: np.random.Generator) -> np.ndarray:
    if not coda or n == 0:
        return np.zeros(0, dtype=np.float32)
    if coda in NASAL_CODAS:
        source = _saw(n, 120.0, 110.0) + 0.03 * _noise(n, rng)
        peaks = ((250, 80, 1.0), (1200, 200, 0.4), (2200, 300, 0.2))
        return _normalize(_shape(source, peaks) * 0.8)
    if coda in LIQUID_CODAS:
        source = _saw(n, 160.0, 150.0) + 0.03 * _noise(n, rng)
        peaks = ((300, 80, 1.0), (1200, 200, 0.5), (2400, 300, 0.2))
        return _normalize(_shape(source, peaks) * 0.7)
    if coda in FRICATIVE_CODAS:
        noise = _shape(_noise(n, rng), ((3200, 900, 1.0), (2000, 500, 0.5)))
        return _normalize(_envelope(noise) * 0.6)
    noise = _shape(_noise(n, rng), ((1800, 500, 1.0), (900, 300, 0.4)))
    return _normalize(noise * np.exp(-np.linspace(0.0, 1.0, n) * 4.0) * 0.7)


class Bank(Protocol):
    """The instrument contract: a base pitch and one short unit per key."""

    base_hz: float
    sample_rate: int

    def unit(self, key: str) -> np.ndarray: ...


class WavBank:
    """A bank loaded from manifest.json + units/*.wav.

    This is the replaceable-instrument contract: a baked voice can be dropped
    in without changing analyzers or the renderer.
    """

    def __init__(self, directory: str | Path, fallback: Bank | None = None) -> None:
        self.root = Path(directory)
        self._fallback = fallback
        manifest = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))
        self.base_hz = float(manifest.get("base_hz", BASE_HZ))
        self.sample_rate = int(manifest.get("sample_rate", SAMPLE_RATE))
        units = manifest.get("units", {})
        if not isinstance(units, dict) or not units:
            raise ValueError(f"bank manifest has no units: {self.root / 'manifest.json'}")
        self._entries: dict[str, object] = units
        self._cache: dict[str, np.ndarray] = {}

    def available_keys(self) -> list[str]:
        return sorted(self._entries)

    def unit(self, key: str) -> np.ndarray:
        key = key.lower().replace("ü", "v")
        if key not in self._cache:
            entry = self._entries.get(key)
            if entry is None:
                if self._fallback is not None:
                    return self._fallback.unit(key)
                raise KeyError(f"bank has no unit {key!r} ({self.root})")
            if isinstance(entry, str):
                relative = entry
            elif isinstance(entry, dict):
                relative = str(entry.get("file", ""))
            else:
                raise ValueError(f"bad bank entry for {key!r}: {entry!r}")
            audio, sample_rate = read_wav(self.root / relative)
            if sample_rate != self.sample_rate:
                raise ValueError(
                    f"unit {key!r} is {sample_rate} Hz, manifest says {self.sample_rate} Hz"
                )
            self._cache[key] = audio
        return self._cache[key]


class ProceduralBank:
    """Lazy, deterministic, in-memory syllable bank."""

    base_hz = BASE_HZ
    sample_rate = SAMPLE_RATE

    def __init__(self) -> None:
        self._cache: dict[str, np.ndarray] = {}

    def unit(self, key: str) -> np.ndarray:
        key = key.lower().replace("ü", "v")
        if key not in self._cache:
            self._cache[key] = self._synth(key)
        return self._cache[key]

    def unit_duration(self, key: str) -> float:
        return len(self.unit(key)) / float(self.sample_rate)

    def available_keys(self) -> list[str]:
        """All toneless syllables present in the Chinese table, plus letters."""
        keys = {syllable for syllable, _tone in load_readings().values()}
        keys.update(LETTERS.values())
        keys.add("la")
        return sorted(keys)

    def export_units(self, directory: str | Path, keys: list[str] | None = None) -> int:
        """Write one WAV per unit plus a manifest.

        This is the future replaceable-bank format, not yet a loader.
        """
        target = Path(directory)
        units_dir = target / "units"
        units_dir.mkdir(parents=True, exist_ok=True)
        selected = sorted(set(keys or self.available_keys()))
        manifest: dict[str, object] = {
            "base_hz": self.base_hz,
            "sample_rate": self.sample_rate,
            "units": {},
        }
        units = manifest["units"]
        assert isinstance(units, dict)
        for key in selected:
            audio = self.unit(key)
            name = f"{key}.wav"
            write_wav(units_dir / name, audio, self.sample_rate)
            units[key] = {
                "file": f"units/{name}",
                "duration": round(len(audio) / float(self.sample_rate), 6),
            }
        (target / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return len(selected)

    def _synth(self, key: str) -> np.ndarray:
        onset_kind, final = _split_key(key)
        nucleus, coda = _nucleus_coda(final)
        total = int(UNIT_SECONDS * SAMPLE_RATE)
        onset_n = {
            "plosive": int(0.018 * SAMPLE_RATE),
            "fricative": int(0.035 * SAMPLE_RATE),
            "affricate": int(0.042 * SAMPLE_RATE),
            "nasal": int(0.028 * SAMPLE_RATE),
            "liquid": int(0.024 * SAMPLE_RATE),
            "glide": int(0.018 * SAMPLE_RATE),
            "none": 0,
        }.get(onset_kind, 0)
        coda_n = int(0.030 * SAMPLE_RATE) if coda else 0
        vowel_n = max(int(0.060 * SAMPLE_RATE), total - onset_n - coda_n)
        rng = np.random.default_rng(int(hashlib.sha256(key.encode()).hexdigest()[:8], 16))
        audio = _onset(onset_kind, onset_n, rng, nucleus)
        audio = _xfade(audio, _vowel(nucleus, vowel_n, rng))
        audio = _xfade(audio, _coda(coda, coda_n, rng))
        audio = _normalize(_envelope(audio))
        return audio.astype(np.float32)
