"""Bake a voice bank on the user's machine.

Two sources, no hosting required:

- sapi: Windows System.Speech voices (offline, ships with Windows).
- edge: Microsoft Edge read-aloud voices (needs edge-tts + ffmpeg).

The output is the same format the plugin already loads:

    <out>/manifest.json
    <out>/units/<syllable>.wav

Processing per unit: cut the voiced part, flatten F0 to a fixed base (WORLD via
pyworld when installed), band-limit/EQ, normalise RMS. The base pitch is fixed so
the renderer can shift it with playback rate only.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .text import load_readings
from .wav import read_wav, write_wav

SR = 48000
BASE_HZ = 364.0
MAX_UNIT_S = 0.125
TONE_PRIORITY = (5, 1, 4, 2, 3)

try:  # 可选：装了就压平音高，没装就跳过
    import pyworld as _pw

    HAVE_WORLD = True
except Exception:  # pragma: no cover
    _pw = None
    HAVE_WORLD = False


# ---------------------------------------------------------------- carriers
def _gb_rank(ch: str) -> int:
    try:
        raw = ch.encode("gb2312")
    except UnicodeEncodeError:
        return 2
    if len(raw) != 2:
        return 2
    return 0 if 0xB0 <= raw[0] <= 0xD7 else 1


def carrier_map() -> dict[str, str]:
    """toneless syllable -> one common carrier character."""
    table = load_readings()
    groups: dict[str, dict[int, list[str]]] = {}
    for ch, (syllable, tone) in table.items():
        if not syllable:
            continue
        groups.setdefault(syllable, {}).setdefault(tone, []).append(ch)
    carriers: dict[str, str] = {}
    for syllable, tones in sorted(groups.items()):
        pool = [(tone, ch) for tone, chars in tones.items() for ch in chars]
        if not pool:
            continue
        best = min(_gb_rank(ch) for _t, ch in pool)
        chosen = ""
        for tone in TONE_PRIORITY:
            for ch in tones.get(tone, ()):
                if _gb_rank(ch) == best:
                    chosen = ch
                    break
            if chosen:
                break
        if not chosen:
            for _tone, ch in pool:
                if _gb_rank(ch) == best:
                    chosen = ch
                    break
        if chosen:
            carriers[syllable] = chosen
    return carriers


def list_sapi_voices() -> list[dict[str, str]]:
    if os.name != "nt":
        return []
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$s.GetInstalledVoices()|%{"
        "$i=$_.VoiceInfo; Write-Output ($i.Name + '|' + $i.Culture)}"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    voices: list[dict[str, str]] = []
    for line in out.stdout.splitlines():
        name, _, culture = line.strip().partition("|")
        if name:
            voices.append({"id": name, "name": name, "culture": culture.strip(), "engine": "sapi"})
    return voices


def _sapi_synth(carriers: dict[str, str], voice: str, out_dir: Path, pitch: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    mapping = out_dir / "carriers.json"
    mapping.write_text(json.dumps(carriers, ensure_ascii=False), encoding="utf-8")
    script = out_dir / "_synth.ps1"
    script.write_text(
        "\n".join(
            [
                "Add-Type -AssemblyName System.Speech",
                "$map = Get-Content -Raw -Encoding UTF8 '" + str(mapping) + "' | ConvertFrom-Json",
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer",
                "$s.SelectVoice('" + voice.replace("'", "''") + "')",
                "foreach ($p in $map.PSObject.Properties) {",
                "  $out = Join-Path '" + str(out_dir) + "' ($p.Name + '.wav')",
                "  if (Test-Path -LiteralPath $out) { continue }",
                "  $s.SetOutputToWaveFile($out)",
                "  $s.SpeakSsml(\"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='zh-CN'><prosody pitch='" + pitch + "'>$($p.Value)</prosody></speak>\")",
                "  $s.SetOutputToNull()",
                "}",
                "$s.Dispose()",
            ]
        ),
        encoding="utf-8",
    )
    # SAPI 的 SelectVoice 需要控制台；python 直接 spawn 会拿到"没有可用语音"，
    # 所以新开一个隐藏控制台（CREATE_NEW_CONSOLE + SW_HIDE）。
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0
        kwargs["startupinfo"] = info
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        check=True,
        **kwargs,
    )
    produced = [p for p in out_dir.glob("*.wav") if p.stat().st_size > 44]
    if not produced:
        raise RuntimeError("系统语音没有产出音频（SelectVoice 失败或语音不可用）")


# ---------------------------------------------------------------- audio
def _resample(audio: np.ndarray, sr_from: int, sr_to: int) -> np.ndarray:
    if sr_from == sr_to or len(audio) < 2:
        return audio
    n = int(len(audio) * sr_to / sr_from)
    idx = np.arange(n) * (sr_from / sr_to)
    return np.interp(idx, np.arange(len(audio)), audio).astype(np.float32)


def _frame_f0(chunk: np.ndarray, sr: int, min_rms: float) -> float | None:
    if float(np.sqrt(np.mean(chunk * chunk))) < min_rms:
        return None
    chunk = chunk - chunk.mean()
    spec = np.fft.rfft(chunk, n=2 * len(chunk))
    corr = np.fft.irfft(np.abs(spec) ** 2)[: len(chunk)]
    lo, hi = int(sr / 450), int(sr / 70)
    lag = lo + int(np.argmax(corr[lo:hi]))
    if corr[lag] > 0.3 * corr[0]:
        return sr / lag
    return None


def _voiced_bounds(audio: np.ndarray, sr: int) -> tuple[float, float] | None:
    frame, hop = 2048, 512
    if len(audio) <= frame:
        return None
    rms = float(np.sqrt(np.mean(audio * audio)))
    threshold = max(1e-3, rms * 0.2)
    starts: list[float] = []
    ends: list[float] = []
    for start in range(0, len(audio) - frame, hop):
        if _frame_f0(audio[start : start + frame], sr, threshold) is not None:
            starts.append(start / sr)
            ends.append((start + frame) / sr)
    return (starts[0], ends[-1]) if starts else None


def _estimate_f0(audio: np.ndarray, sr: int) -> float | None:
    frame, hop = 2048, 1024
    if len(audio) <= frame:
        return None
    rms = float(np.sqrt(np.mean(audio * audio)))
    values = []
    for start in range(0, len(audio) - frame, hop):
        value = _frame_f0(audio[start : start + frame], sr, max(1e-3, rms * 0.2))
        if value is not None:
            values.append(value)
    return float(np.median(values)) if values else None


def _flatten(audio: np.ndarray, sr: int, target: float) -> np.ndarray | None:
    if not HAVE_WORLD:
        return None
    x = audio.astype(np.float64)
    try:
        f0, t = _pw.harvest(x, sr, f0_floor=71, f0_ceil=800, frame_period=5)
        if int((f0 > 0).sum()) < 3:
            return None
        sp = _pw.cheaptrick(x, f0, t, sr)
        ap = _pw.d4c(x, f0, t, sr)
        f0[f0 > 0] = target
        y = _pw.synthesize(f0, sp, ap, sr).astype(np.float32)
    except Exception:
        return None
    if float(np.sqrt(np.mean(y * y))) < 0.5 * float(np.sqrt(np.mean(x * x))):
        return None
    return y


def _eq(audio: np.ndarray, sr: int) -> np.ndarray:
    if len(audio) < 8:
        return audio
    spec = np.fft.rfft(audio)
    f = np.fft.rfftfreq(len(audio), 1.0 / sr)
    env = 1.0 / (1.0 + np.exp((f - 4800.0) / 300.0))
    env *= 1.0 / (1.0 + np.exp((80.0 - f) / 30.0))
    env *= 1.0 + 0.60 / (1.0 + np.exp((f - 350.0) / 180.0))
    env *= 1.0 - 0.35 * np.exp(-0.5 * ((f - 2200.0) / 1500.0) ** 2)
    env *= 1.0 - 0.45 * np.exp(-0.5 * ((f - 4000.0) / 700.0) ** 2)
    return np.fft.irfft(spec * env, len(audio)).astype(np.float32)


def _process(raw: Path) -> np.ndarray | None:
    try:
        audio, sr = read_wav(raw)
    except (EOFError, ValueError, OSError):
        return None  # SAPI 偶尔写出 0 字节文件，跳过这一个音节
    audio = _resample(audio, sr, SR)
    bounds = _voiced_bounds(audio, SR)
    if bounds is None:
        return None
    v0, v1 = bounds
    start = int(max(0.0, v0 - 0.02) * SR)
    end = int(min(len(audio) / SR, v1, v0 + 0.145) * SR)
    audio = audio[start:end]
    if len(audio) < int(0.04 * SR):
        return None
    flat = _flatten(audio, SR, BASE_HZ)
    if flat is not None:
        audio = flat
    else:
        f0 = _estimate_f0(audio, SR)
        if f0 and 80.0 <= f0 <= 450.0:
            n = max(2, int(len(audio) * f0 / BASE_HZ))
            audio = np.interp(np.arange(n) * (BASE_HZ / f0), np.arange(len(audio)), audio).astype(np.float32)
    audio = audio[: int(MAX_UNIT_S * SR)]
    if len(audio) < int(0.04 * SR):
        return None
    audio = _eq(audio, SR)
    fade = min(int(0.008 * SR), len(audio))
    audio[:fade] *= np.linspace(0.0, 1.0, fade)
    audio[-fade:] *= np.linspace(1.0, 0.0, fade)
    rms = float(np.sqrt(np.mean(audio * audio)))
    if rms > 0:
        audio = audio / rms * 0.12
    peak = float(np.max(np.abs(audio)))
    if peak > 0.95:
        audio = audio / peak * 0.95
    return audio.astype(np.float32)


# ---------------------------------------------------------------- edge
EDGE_EDGE_VOICES = (
    "zh-CN-XiaoyiNeural",
    "zh-CN-XiaoxiaoNeural",
    "zh-CN-YunxiNeural",
    "zh-CN-YunxiaNeural",
    "zh-CN-YunjianNeural",
    "zh-CN-YunyangNeural",
    "zh-CN-liaoning-XiaobeiNeural",
    "zh-CN-shaanxi-XiaoniNeural",
)


def list_edge_voices() -> list[dict[str, str]]:
    return [{"id": v, "name": v, "culture": "zh-CN", "engine": "edge"} for v in EDGE_EDGE_VOICES]


def _edge_synth(carriers: dict[str, str], voice: str, out_dir: Path) -> None:
    """一次请求念完所有音节，再按静音切回单音节。"""
    import edge_tts

    out_dir.mkdir(parents=True, exist_ok=True)
    chars = [carriers[s] for s in sorted(carriers)]
    text = "。".join(chars) + "。"
    mp3 = out_dir / "_edge.mp3"
    asyncio.run(edge_tts.Communicate(text, voice).save(str(mp3)))
    import miniaudio

    decoded = miniaudio.decode_file(str(mp3), output_format=miniaudio.SampleFormat.SIGNED16)
    rate = decoded.sample_rate
    samples = np.frombuffer(decoded.samples.tobytes(), dtype="<i2").astype(np.float32) / 32768.0
    if decoded.nchannels > 1:
        samples = samples.reshape(-1, decoded.nchannels).mean(axis=1)
    regions = _split_regions(samples, rate)
    order = sorted(carriers)
    if len(regions) != len(order):
        raise RuntimeError(f"Edge 切分失败：{len(regions)} 段 / {len(order)} 音节")
    for syllable, (start, end) in zip(order, regions):
        chunk = samples[int(start * rate) : int(end * rate)]
        write_wav(out_dir / f"{syllable}.wav", chunk, rate)


def _split_regions(audio: np.ndarray, rate: int) -> list[tuple[float, float]]:
    frame, hop = int(0.02 * rate), int(0.01 * rate)
    rms = np.array([
        float(np.sqrt(np.mean(audio[s : s + frame] ** 2)))
        for s in range(0, max(1, len(audio) - frame), hop)
    ])
    threshold = max(0.01, float(np.max(rms)) * 0.05) if len(rms) else 0.01
    voiced = rms > threshold
    regions: list[tuple[float, float]] = []
    start = None
    for i, flag in enumerate(voiced):
        t = i * hop / rate
        if flag and start is None:
            start = t
        if start is not None and (not flag or i == len(voiced) - 1):
            if t - start >= 0.08:
                regions.append((start, t))
            start = None
    merged: list[tuple[float, float]] = []
    for begin, end in regions:
        if merged and begin - merged[-1][1] < 0.12:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((begin, end))
    return [(b, e) for b, e in merged if e - b >= 0.10]


def bake(
    kind: str,
    voice: str,
    out_dir: Path,
    *,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Synthesize carriers and write a bank. Returns a summary dict."""
    out_dir = Path(out_dir)
    units_dir = out_dir / "units"
    units_dir.mkdir(parents=True, exist_ok=True)
    carriers = carrier_map()
    if not carriers:
        raise RuntimeError("no carriers (reading table missing)")

    with tempfile.TemporaryDirectory(prefix="animalese-bake-") as tmp:
        raw_dir = Path(tmp)
        if kind == "sapi":
            pitch = "+80%"
            _sapi_synth(carriers, voice, raw_dir, pitch)
        elif kind == "edge":
            _edge_synth(carriers, voice, raw_dir)
        else:
            raise RuntimeError(f"unknown source: {kind}")

        units: dict[str, Any] = {}
        total = len(carriers)
        for index, syllable in enumerate(sorted(carriers)):
            raw = raw_dir / f"{syllable}.wav"
            if progress is not None:
                progress(index, total, syllable)
            if not raw.is_file():
                continue
            audio = _process(raw)
            if audio is None:
                continue
            name = f"{syllable}.wav"
            write_wav(units_dir / name, audio, SR)
            units[syllable] = {"file": f"units/{name}", "duration": round(len(audio) / SR, 6)}

    manifest = {
        "base_hz": BASE_HZ,
        "sample_rate": SR,
        "voice": voice,
        "license": (
            "Windows SAPI voice output (check Microsoft terms before redistributing)"
            if kind == "sapi"
            else "Microsoft Edge read-aloud voice output (local use; check terms before redistributing)"
        ),
        "units": units,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "carriers.json").write_text(json.dumps(carriers, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"units": len(units), "base_hz": BASE_HZ, "voice": voice, "world": HAVE_WORLD}
