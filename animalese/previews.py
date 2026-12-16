"""Preview library for the plugin page.

The page plays one short demo per voice. Rendering happens on the plugin side
and the result is stored as JSON so the page can fetch it with a single
same-origin API call:

    assets/previews/<id>.json  {"rate", "duration", "wav": base64 of 16 kHz WAV}
    assets/voices.json         catalogue the page renders

The page reads both through the plugin's REST API and builds a Blob. Nothing
is written back by the page.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
from typing import Any, Callable

import numpy as np

PREVIEW_RATE = 16000
PREVIEW_TEXT = "你好，世界！今天天气不错。"
PREVIEW_DIR = "previews"
#: 试听只保留很短一段，避免单个 JSON 响应过大
PREVIEW_MAX_SECONDS = 2.2


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _wav_rate(data: bytes) -> int:
    return int.from_bytes(data[24:28], "little") or PREVIEW_RATE


def _to_pcm(data: bytes) -> np.ndarray:
    return np.frombuffer(data[44:], dtype="<i2").astype(np.float32) / 32768.0


def _from_pcm(samples: np.ndarray, rate: int) -> bytes:
    """16-bit mono WAV，头 44 字节（与 animalese.wav 一致）。"""
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    header = bytearray(44)
    header[0:4] = b"RIFF"
    header[4:8] = (36 + len(pcm)).to_bytes(4, "little")
    header[8:12] = b"WAVE"
    header[12:16] = b"fmt "
    header[16:20] = (16).to_bytes(4, "little")
    header[20:22] = (1).to_bytes(2, "little")
    header[22:24] = (1).to_bytes(2, "little")
    header[24:28] = rate.to_bytes(4, "little")
    header[28:32] = (rate * 2).to_bytes(4, "little")
    header[32:34] = (2).to_bytes(2, "little")
    header[34:36] = (16).to_bytes(2, "little")
    header[36:40] = b"data"
    header[40:44] = len(pcm).to_bytes(4, "little")
    return bytes(header) + pcm


def _decimate(data: bytes, target: int = PREVIEW_RATE) -> bytes:
    """48 kHz → 16 kHz：先低通再抽取，避免混叠（直接内插会让试听变刺、发毛）。"""
    sr = _wav_rate(data)
    if sr <= target:
        return data
    samples = _to_pcm(data)
    spectrum = np.fft.rfft(samples)
    freqs = np.fft.rfftfreq(len(samples), 1.0 / sr)
    cutoff = target * 0.45
    spectrum *= 1.0 / (1.0 + (freqs / cutoff) ** 8)
    filtered = np.fft.irfft(spectrum, len(samples))
    n = int(len(filtered) * target / sr)
    idx = np.arange(n) * (sr / target)
    return _from_pcm(np.interp(idx, np.arange(len(filtered)), filtered), target)


def _trim_wav(data: bytes, seconds: float) -> bytes:
    """截到 N 秒，尾部加淡出（硬切会有爆音）。"""
    rate = _wav_rate(data)
    limit = int(seconds * rate)
    samples = _to_pcm(data)
    if len(samples) <= limit:
        return _from_pcm(samples, rate)
    samples = samples[:limit].copy()
    fade = min(len(samples) // 4, int(0.02 * rate))
    if fade > 1:
        samples[-fade:] *= np.linspace(1.0, 0.0, fade)
    return _from_pcm(samples, rate)


class PreviewLibrary:
    """Render one demo per voice, then publish base64 files + catalogue."""

    def __init__(
        self,
        assets: Path,
        entries: Callable[[], list[dict[str, Any]]],
        render: Callable[[str], bytes | None],
        logger: Any = None,
    ) -> None:
        self.assets = assets
        self._entries = entries
        self._render = render
        self._log = logger

    @property
    def catalog_path(self) -> Path:
        return self.assets / "voices.json"

    async def prepare(self) -> list[dict[str, Any]]:
        """建目录、写第一版目录（不含试听），返回条目。"""
        await asyncio.to_thread(self.assets.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread((self.assets / PREVIEW_DIR).mkdir, parents=True, exist_ok=True)
        entries = await asyncio.to_thread(self._entries)
        await asyncio.to_thread(self.publish, entries)
        return entries

    async def render_all(self, entries: list[dict[str, Any]] | None = None) -> None:
        """逐条渲染试听。任务由插件创建并在 terminate() 里取消。"""
        try:
            if entries is None:
                entries = await asyncio.to_thread(self._entries)
                await asyncio.to_thread(self.publish, entries)
            for entry in entries:
                try:
                    audio = await asyncio.to_thread(self._render, entry["id"])
                except Exception:
                    if self._log is not None:
                        self._log.exception("预览生成失败: %s", entry["id"])
                    continue
                if not audio:
                    continue
                trimmed = _trim_wav(_decimate(audio), PREVIEW_MAX_SECONDS)
                duration = round((len(trimmed) - 44) / 2 / PREVIEW_RATE, 2)
                target = self.assets / PREVIEW_DIR / f"{entry['id']}.json"
                payload = json.dumps(
                    {
                        "rate": PREVIEW_RATE,
                        "duration": duration,
                        "wav": base64.b64encode(trimmed).decode("ascii"),
                    }
                )
                await asyncio.to_thread(_atomic_write, target, payload)
                entry["preview"] = True
                entry["duration"] = duration
                await asyncio.to_thread(self.publish, entries)
        except asyncio.CancelledError:
            raise
        except Exception:
            if self._log is not None:
                self._log.exception("预览库生成失败")

    def publish(self, entries: list[dict[str, Any]]) -> None:
        payload = {
            "demo": PREVIEW_TEXT,
            "rate": PREVIEW_RATE,
            "profiles": entries,
            "generated": sum(1 for e in entries if e.get("preview")),
            # 只统计"应该能生成"的条目：缺音库的不算未完成，页面会单独提示
            "expected": sum(1 for e in entries if not e.get("reason")),
            "missing": sorted({e["bank"] for e in entries if e.get("reason") and e.get("bank")}),
        }
        _atomic_write(self.catalog_path, json.dumps(payload, ensure_ascii=False, indent=2))
