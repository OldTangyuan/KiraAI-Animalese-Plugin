"""Score -> WAV (buffer or file).

This is an offline player. It keeps the two ideas that matter from the
reference design: units are placed on their own voice clock (so they may
overlap when they are long), and pitch is a playback-rate curve rather than a
separate pitch shifter. There is no real-time text clock here yet; the caller
already has the whole text.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .bank import Bank
from .profile import VoiceProfile
from .score import Unit
from .wav import wav_bytes, write_wav

#: Pause after a phrase mark. Longer marks are sentence boundaries.
PAUSE_SECONDS = {
    ",": 0.14, "，": 0.14, "、": 0.14, ";": 0.20, "；": 0.20,
    ":": 0.20, "：": 0.20, ".": 0.45, "。": 0.45, "!": 0.50,
    "！": 0.50, "?": 0.50, "？": 0.50, "…": 0.30, "~": 0.10, "～": 0.10,
}

#: Semitone contours for Mandarin tones, scaled by TONE_AMOUNT. Tone 5 is
#: neutral. These are our own coarse curves, not the reference project's table.
TONE_POINTS = {
    0: (0.0, 0.0),
    1: (0.6, 0.6),
    2: (-0.4, 1.2),
    3: (-0.8, -1.2, -0.4),
    4: (1.4, 0.0, -1.0),
    5: (-0.6, -0.6),
}
TONE_AMOUNT = 0.35


@dataclass(frozen=True, slots=True)
class RenderResult:
    path: Path
    sample_rate: int
    duration: float
    units: int
    unique_keys: int


def _pause(end: str, scale: float = 1.0) -> float:
    return sum(PAUSE_SECONDS.get(ch, 0.0) for ch in end) * scale


def _semitones(
    unit: Unit,
    tone_amount: float = TONE_AMOUNT,
    jitter: float = 0.2,
    seed: int = 0,
) -> list[float]:
    points = [p * tone_amount for p in TONE_POINTS.get(unit.tone, TONE_POINTS[0])]
    offset = 0.8 if unit.pos == 0 else 0.0
    offset -= 0.06 * unit.pos
    if unit.stress:
        offset += 1.0
    if "!" in unit.end:
        offset += 1.0
    if "?" in unit.end:
        if unit.of >= 2 and unit.pos == unit.of - 2:
            offset += 1.5
        if unit.pos == unit.of - 1:
            points.append(points[-1] + 3.0)
    if "…" in unit.end and unit.pos == unit.of - 1:
        offset -= 0.8
    seed_value = (seed + unit.at * 1315423911 + sum(ord(c) for c in unit.key)) & 0xFFFFFFFF
    offset += float(np.random.default_rng(seed_value).uniform(-jitter, jitter))
    return [p + offset for p in points]


def _apply_timbre(audio: np.ndarray, sr: int, timbre: str) -> np.ndarray:
    if timbre in ("bank", "flat") or len(audio) < 8:
        return audio
    spectrum = np.fft.rfft(audio)
    freqs = np.fft.rfftfreq(len(audio), 1.0 / sr)
    if timbre == "dark":
        env = 1.0 / (1.0 + np.exp((freqs - 3500.0) / 250.0))
    elif timbre == "bright":
        env = 1.0 + 0.20 / (1.0 + np.exp(-(freqs - 4000.0) / 300.0))
    else:  # warm
        env = 1.0 + 0.20 / (1.0 + np.exp((freqs - 500.0) / 150.0))
        env *= 1.0 - 0.20 / (1.0 + np.exp(-(freqs - 4000.0) / 300.0))
    return np.fft.irfft(spectrum * env, len(audio)).astype(np.float32)


def _render_buffer(
    score: list[Unit],
    bank: Bank,
    *,
    pitch_hz: float | None = None,
    units_per_second: float | None = None,
    profile: VoiceProfile | None = None,
    gain: float | None = None,
    sample_rate: int | None = None,
) -> tuple[np.ndarray, int]:
    if not score:
        raise ValueError("score has no speakable units")
    profile = profile or VoiceProfile()
    pitch = profile.pitch_hz if pitch_hz is None else float(pitch_hz)
    speed = profile.speed if units_per_second is None else float(units_per_second)
    if speed <= 0:
        raise ValueError("units_per_second must be positive")
    timbre = profile.timbre
    output_gain = profile.gain if gain is None else float(gain)
    sr = int(sample_rate or bank.sample_rate)
    base_rate = max(0.1, pitch / bank.base_hz)
    segments: list[tuple[float, np.ndarray]] = []
    slot = 0.0
    free = 0.0
    for unit in score:
        audio = bank.unit(unit.key)
        semis = _semitones(unit, profile.tone_amount, profile.pitch_jitter, profile.seed)
        n_out = max(2, int(len(audio) / base_rate))
        curve = np.interp(
            np.linspace(0.0, 1.0, n_out),
            np.linspace(0.0, 1.0, len(semis)),
            semis,
        )
        rate = base_rate * 2.0 ** (curve / 12.0)
        src_idx = np.cumsum(rate)
        src_idx *= (len(audio) - 1) / src_idx[-1]
        rendered = np.interp(src_idx, np.arange(len(audio)), audio)
        start = max(slot, free)
        segments.append((start, rendered.astype(np.float32)))
        free = start + len(rendered) / sr
        slot += 1.0 / speed
        if unit.end and unit.pos == unit.of - 1:
            free += _pause(unit.end, profile.pause_scale)
            slot = max(slot, free)
    length = max(start + len(audio) / sr for start, audio in segments)
    total = int((length + 0.05) * sr)
    buffer = np.zeros(total, dtype=np.float32)
    for start, audio in segments:
        index = int(start * sr)
        buffer[index : index + len(audio)] += audio
    buffer = _apply_timbre(buffer, sr, timbre)
    peak = float(np.max(np.abs(buffer))) if total else 0.0
    if peak > 0.0:
        buffer = buffer / peak * output_gain
    return buffer, sr


def render_score(
    score: list[Unit],
    bank: Bank,
    out_path: str | Path,
    *,
    pitch_hz: float | None = None,
    units_per_second: float | None = None,
    profile: VoiceProfile | None = None,
    gain: float | None = None,
    sample_rate: int | None = None,
) -> RenderResult:
    buffer, sr = _render_buffer(
        score,
        bank,
        pitch_hz=pitch_hz,
        units_per_second=units_per_second,
        profile=profile,
        gain=gain,
        sample_rate=sample_rate,
    )
    target = write_wav(out_path, buffer, sr)
    return RenderResult(
        path=target,
        sample_rate=sr,
        duration=len(buffer) / sr,
        units=len(score),
        unique_keys=len({unit.key for unit in score}),
    )


def render_bytes(
    score: list[Unit],
    bank: Bank,
    *,
    pitch_hz: float | None = None,
    units_per_second: float | None = None,
    profile: VoiceProfile | None = None,
    gain: float | None = None,
    sample_rate: int | None = None,
) -> bytes:
    buffer, sr = _render_buffer(
        score,
        bank,
        pitch_hz=pitch_hz,
        units_per_second=units_per_second,
        profile=profile,
        gain=gain,
        sample_rate=sample_rate,
    )
    return wav_bytes(buffer, sr)
