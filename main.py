"""KiraAI plugin: Animalese voice messages sent alongside text replies.

The host imports this file as ``plugins.<dir>.main``, so the core package next
to it is reached with a relative import. Only this module touches host
contracts; ``animalese/`` stays host-independent.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from core.adapter.access import ListAccessPolicy
from core.chat.message_elements import Record, Text
from core.chat.message_utils import MessageChain
from core.plugin import BasePlugin, PageMenu, PluginPage, Priority, logger, on, register

from .animalese.bake import bake, list_edge_voices, list_sapi_voices
from .animalese.bank import Bank, ProceduralBank, WavBank
from .animalese.bankops import BankInstallError, install_from_url, install_zip, load_feed
from .animalese.previews import PREVIEW_RATE, PREVIEW_TEXT, PreviewLibrary
from .animalese.profile import TIMBRES, VoiceProfile
from .animalese.render import render_bytes
from .animalese.score import ScoreBuilder

#: Entry id of the "current plugin config" preview on the page.
CURRENT_PREVIEW = "_current"

_SAFE_ENTRY_ID = re.compile(r"[A-Za-z0-9_-]+")
_SAFE_BANK_ID = re.compile(r"[\w-]+")


class AnimalesePlugin(BasePlugin):
    """Render text into Animalese WAV and send it as a voice message."""

    def __init__(self, ctx, cfg: dict) -> None:
        super().__init__(ctx, cfg)
        self.root = Path(__file__).resolve().parent
        self.data_dir = self._resolve_data_dir()
        self._bank_cache: dict[str, Bank] = {}
        self._warned_banks: set[str] = set()
        self._previews: PreviewLibrary | None = None
        self._preview_task: asyncio.Task | None = None
        self._job: dict[str, Any] = {}
        self._job_task: asyncio.Task | None = None
        self._feed: list[dict[str, Any]] = []
        self._feed_error = ""
        self._sources: list[dict[str, str]] | None = None
        self._last_result = ""
        self._last_error = ""
        self._stopped = False

    def _resolve_data_dir(self) -> Path:
        data_dir = self.ctx.get_plugin_data_dir()
        if data_dir is not None:
            return data_dir
        from core.utils.path_utils import get_data_path

        fallback = get_data_path() / "plugin_data" / "animalese"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    # ---- lifecycle ----
    async def initialize(self) -> None:
        self._stopped = False
        profile, bank_dir = self._voice({})
        logger.info(
            "Animalese ready: profile=%s bank=%s",
            profile.name,
            bank_dir.name if bank_dir else "(procedural)",
        )
        await asyncio.to_thread(self._load_feed)
        self._previews = PreviewLibrary(
            assets=self.data_dir / "assets",
            entries=self.preview_entries,
            render=self.render_preview,
            logger=logger,
        )
        entries = await self._previews.prepare()
        self._preview_task = asyncio.create_task(
            self._previews.render_all(entries), name="animalese-previews"
        )

    async def terminate(self) -> None:
        # A cancelled job still runs its finally block, which would otherwise
        # spawn a preview task nobody cancels.
        self._stopped = True
        tasks = [t for t in (self._preview_task, self._job_task) if t is not None]
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._preview_task = None
        self._job_task = None

    # ---- chat: voice next to text ----
    @on.message_sent(priority=Priority.MEDIUM)
    async def handle_message_sent(self, event, action, result) -> None:
        if not isinstance(action, MessageChain) or not result.ok:
            return
        sid = getattr(event, "sid", "") or ""
        if not self._session_enabled(sid):
            return
        elements = list(action)
        if any(isinstance(element, Record) for element in elements):
            return
        text = "".join(el.text for el in elements if isinstance(el, Text)).strip()
        if not text:
            return
        try:
            audio = await asyncio.to_thread(self.render_wav, text, {})
        except Exception:
            logger.exception("Failed to render Animalese audio for %s", sid)
            return
        if not audio:
            return
        record = Record(
            record="base64://" + base64.b64encode(audio).decode("ascii"),
            name="animalese.wav",
            mime="audio/wav",
        )
        try:
            await self.ctx.send_message_chain(
                sid, MessageChain([record]), bot=self._event_bot(event)
            )
        except Exception:
            logger.exception("Failed to send Animalese voice message to %s", sid)

    @staticmethod
    def _event_bot(event):
        try:
            return event.bot
        except Exception:
            return None

    def _session_enabled(self, sid: str) -> bool:
        raw = self.plugin_cfg.get("sessions") or []
        if not isinstance(raw, list):
            return False
        sessions = [
            entry.strip() for entry in raw if isinstance(entry, str) and entry.strip()
        ]
        return ListAccessPolicy.from_lists(
            "allow_list", allow_list=sessions
        ).allows(sid)

    # ---- paths and bank resolution ----
    def _resolve_path(self, value: str) -> Path:
        text = str(value or "").strip()
        if not text:
            return Path()
        path = Path(text)
        if path.is_absolute():
            return path
        for base in (self.root, self.data_dir):
            candidate = base / path
            if candidate.exists():
                return candidate
        if not path.suffix:
            for base in (self.root / "profiles", self.data_dir / "profiles"):
                candidate = base / f"{path.name}.json"
                if candidate.is_file():
                    return candidate
        return self.root / path

    def _bank_root(self) -> Path | None:
        raw = str(self.plugin_cfg.get("bank_root") or "").strip()
        if not raw:
            return None
        path = self._resolve_path(raw)
        return path if path.is_dir() else None

    def _bank_dir(self, profile: VoiceProfile) -> Path | None:
        """Return the bank directory a preset declares, or None when absent."""
        if not profile.bank:
            return None
        declared = Path(profile.bank)
        candidates: list[Path] = []
        if declared.is_absolute():
            candidates.append(declared)
        else:
            candidates.append(self.root / "profiles" / declared)
            candidates.append(self.data_dir / "profiles" / declared)
            candidates.append(self.data_dir / "banks" / declared.name)
        root = self._bank_root()
        if root is not None:
            candidates.append(root / declared.name)
            candidates.append(root / "banks" / declared.name)
        for candidate in candidates:
            if (candidate / "manifest.json").is_file():
                return candidate
        return None

    def _bank(self, profile: VoiceProfile, bank_dir: Path | None = None) -> Bank:
        path = bank_dir if bank_dir is not None else self._bank_dir(profile)
        if path is None:
            name = Path(profile.bank).name if profile.bank else ""
            if name and name not in self._warned_banks:
                self._warned_banks.add(name)
                logger.warning("Voice bank [%s] not found, using procedural voice", name)
            return ProceduralBank()
        key = str(path)
        cached = self._bank_cache.get(key)
        if cached is not None:
            return cached
        try:
            bank: Bank = WavBank(path, fallback=ProceduralBank())
        except Exception:
            logger.exception("Failed to load voice bank, using procedural: %s", path)
            return ProceduralBank()
        self._bank_cache[key] = bank
        return bank

    # ---- config ----
    def _voice(self, params: dict[str, Any]) -> tuple[VoiceProfile, Path | None]:
        raw_profile = str(
            params.get("profile") or self.plugin_cfg.get("profile") or ""
        ).strip()
        profile = VoiceProfile()
        if raw_profile:
            path = self._resolve_path(raw_profile)
            if path.is_file():
                try:
                    profile = VoiceProfile.load(path)
                except Exception as exc:
                    # A broken profile file must not unload the plugin; a JSON
                    # payload that is not an object raises AttributeError here.
                    logger.warning("Profile unreadable, using defaults: %s (%s)", path, exc)
            else:
                logger.warning("Profile not found, using defaults: %s", path)
        raw_bank = str(params.get("bank") or self.plugin_cfg.get("bank") or "").strip()
        if raw_bank:
            profile = replace(profile, bank=str(self._resolve_path(raw_bank)))
        updates: dict[str, Any] = {}
        for key in ("pitch_hz", "speed", "pitch_jitter", "tone_amount", "pause_scale", "gain"):
            value = params.get(key, self.plugin_cfg.get(key))
            if value not in (None, ""):
                updates[key] = value
        timbre = params.get("timbre", self.plugin_cfg.get("timbre"))
        if timbre not in (None, ""):
            if str(timbre) in TIMBRES:
                updates["timbre"] = str(timbre)
            else:
                logger.warning("Unknown timbre ignored: %s", timbre)
        if updates:
            try:
                profile = VoiceProfile.from_dict({**profile.to_dict(), **updates})
            except (TypeError, ValueError) as exc:
                # An out-of-range config value must not take the whole plugin down.
                logger.warning("Ignoring invalid voice settings: %s", exc)
        return profile, self._bank_dir(profile)

    # ---- rendering ----
    def render_wav(self, text: str, params: dict[str, Any]) -> bytes:
        clean = str(text or "").strip()
        if not clean:
            return b""
        profile, bank_dir = self._voice(params)
        score = ScoreBuilder().build(clean)
        if not score:
            return b""
        return render_bytes(score, self._bank(profile, bank_dir), profile=profile)

    # ---- page: previews ----
    def _profile_paths(self) -> list[Path]:
        paths: list[Path] = []
        seen: set[str] = set()
        for base in (self.root / "profiles", self.data_dir / "profiles"):
            if not base.is_dir():
                continue
            for path in sorted(base.glob("*.json")):
                if path.stem in seen:
                    continue
                seen.add(path.stem)
                paths.append(path)
        return paths

    def _preview_path(self, entry_id: str) -> Path:
        return self.data_dir / "assets" / "previews" / f"{entry_id}.json"

    def preview_entries(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        current, current_bank = self._voice({})
        entries.append(
            self._entry(
                CURRENT_PREVIEW,
                "当前配置",
                "plugin config",
                current,
                current_bank,
                allow_fallback=True,
            )
        )
        for path in self._profile_paths():
            try:
                profile = VoiceProfile.load(path)
            except Exception:
                continue
            bank_dir = self._bank_dir(profile)
            if profile.bank and bank_dir is None:
                # Presets whose bank is not installed stay off the page.
                continue
            entries.append(
                self._entry(
                    path.stem,
                    profile.name or path.stem,
                    bank_dir.name if bank_dir else "procedural",
                    profile,
                    bank_dir,
                )
            )
        return entries

    def _entry(
        self,
        entry_id: str,
        name: str,
        source: str,
        profile: VoiceProfile,
        bank_dir: Path | None,
        allow_fallback: bool = False,
    ) -> dict[str, Any]:
        missing = bool(profile.bank) and bank_dir is None and not allow_fallback
        fallback = bool(profile.bank) and bank_dir is None
        return {
            "id": entry_id,
            "name": name,
            "source": source,
            "pitch_hz": profile.pitch_hz,
            "speed": profile.speed,
            "timbre": profile.timbre,
            "bank": Path(profile.bank).name if profile.bank else "",
            "available": not missing,
            "fallback": fallback,
            "reason": "音库缺失" if missing else "",
            "preview": (not missing) and self._preview_path(entry_id).is_file(),
        }

    def render_preview(self, entry_id: str) -> bytes | None:
        if entry_id == CURRENT_PREVIEW:
            profile, bank_dir = self._voice({})
        else:
            path = next(
                (p for p in self._profile_paths() if p.stem == entry_id), None
            )
            if path is None:
                return None
            profile = VoiceProfile.load(path)
            bank_dir = self._bank_dir(profile)
            if profile.bank and bank_dir is None:
                return None
        score = ScoreBuilder().build(PREVIEW_TEXT)
        if not score:
            return None
        return render_bytes(score, self._bank(profile, bank_dir), profile=profile)

    def _refresh_previews(self) -> None:
        if self._stopped or self._previews is None:
            return
        if self._preview_task is not None and not self._preview_task.done():
            self._preview_task.cancel()
        self._preview_task = asyncio.create_task(
            self._previews.render_all(), name="animalese-previews-refresh"
        )

    # ---- page: banks ----
    def _load_feed(self) -> None:
        source = str(self.plugin_cfg.get("bank_feed") or "").strip()
        self._feed_error = ""
        self._feed = []
        if not source:
            return
        try:
            self._feed = load_feed(source)
        except Exception as exc:
            self._feed_error = str(exc)
            logger.warning("Failed to read bank catalog (%s): %s", source, exc)

    def installed_banks(self) -> list[dict[str, Any]]:
        banks: list[dict[str, Any]] = []
        roots = [self.root / "banks", self.data_dir / "banks"]
        configured = self._bank_root()
        if configured is not None:
            roots.append(configured)
        seen: set[str] = set()
        for base in roots:
            if not base.is_dir():
                continue
            for manifest_path in sorted(base.glob("*/manifest.json")):
                name = manifest_path.parent.name
                if name in seen:
                    continue
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                seen.add(name)
                banks.append(
                    {
                        "id": name,
                        "voice": str(manifest.get("voice") or ""),
                        "units": len(manifest.get("units") or {}),
                        "base_hz": manifest.get("base_hz"),
                        "path": str(manifest_path.parent),
                    }
                )
        return banks

    @staticmethod
    def dependency_state() -> dict[str, bool]:
        import importlib.util

        return {
            name: importlib.util.find_spec(name) is not None
            for name in ("edge_tts", "miniaudio", "pyworld")
        }

    def available_sources(self) -> list[dict[str, str]]:
        deps = self.dependency_state()
        edge_ready = deps["edge_tts"] and deps["miniaudio"]
        sources: list[dict[str, str]] = []
        for voice in list_edge_voices():
            sources.append(
                {
                    "id": "edge:" + voice["id"],
                    "label": voice["id"],
                    "kind": "edge",
                    "voice": voice["id"],
                    "hint": "联网生成" if edge_ready else "需先安装依赖",
                    "ready": "1" if edge_ready else "",
                }
            )
        for voice in list_sapi_voices():
            sources.append(
                {
                    "id": "sapi:" + voice["id"],
                    "label": voice["id"],
                    "kind": "sapi",
                    "voice": voice["id"],
                    "hint": voice.get("culture", "") + " · 离线",
                }
            )
        return sources

    def _cached_sources(self) -> list[dict[str, str]]:
        if self._sources is None:
            self._sources = self.available_sources()
        return self._sources

    def _ensure_profile(self, bank_id: str) -> None:
        path = self.data_dir / "profiles" / f"{bank_id}.json"
        if path.is_file():
            return
        payload = {
            "name": bank_id,
            "bank": f"../banks/{bank_id}",
            "pitch_hz": 380,
            "speed": 13,
            "pitch_jitter": 0.2,
            "tone_amount": 0.35,
            "pause_scale": 1.0,
            "gain": 0.9,
            "timbre": "bank",
            "seed": 0,
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            logger.warning("Failed to write preset: %s", path)

    def _start_bake(self, kind: str, voice: str, bank_id: str) -> None:
        if kind == "sapi" and os.name != "nt":
            raise RuntimeError("系统语音烘焙只在 Windows 上可用")
        if kind not in ("sapi", "edge"):
            raise RuntimeError(f"不支持的音库来源: {kind}")
        if not voice:
            raise RuntimeError("没有选择语音")
        # The id becomes a directory name and a preset file name.
        clean_id = str(bank_id).strip()
        if not _SAFE_BANK_ID.fullmatch(clean_id):
            raise RuntimeError("音库名称只能包含字母、数字、下划线和连字符")
        self._job = {
            "id": clean_id,
            "kind": kind,
            "voice": voice,
            "stage": "准备",
            "done": 0,
            "total": 0,
            "error": "",
        }
        self._job_task = asyncio.create_task(
            self._run_bake(kind, voice, clean_id), name="animalese-bake"
        )

    async def _run_bake(self, kind: str, voice: str, bank_id: str) -> None:
        target = self.data_dir / "banks" / bank_id
        try:
            def on_progress(done: int, total: int, syllable: str) -> None:
                self._job.update(
                    {"stage": "合成 " + syllable, "done": done, "total": total}
                )

            summary = await asyncio.to_thread(
                bake, kind, voice, target, progress=on_progress
            )
            await asyncio.to_thread(self._ensure_profile, bank_id)
            self._job.update(
                {
                    "stage": "完成",
                    "done": summary["units"],
                    "total": summary["units"],
                    "error": "",
                }
            )
            self._last_result = bank_id
            self._last_error = ""
            logger.info("Voice bank baked: %s (%d units)", bank_id, summary["units"])
        except Exception as exc:
            logger.exception("Voice bank bake failed")
            self._job.update({"stage": "失败", "error": str(exc)})
            self._last_error = str(exc)
            self._last_result = ""
        finally:
            self._job_task = None
            self._bank_cache.clear()
            self._refresh_previews()

    async def _run_install(self, request: dict[str, Any]) -> None:
        banks_dir = self.data_dir / "banks"
        name = str(request.get("name") or "")
        try:
            if request.get("url"):
                bank_id = await asyncio.to_thread(
                    install_from_url,
                    str(request["url"]),
                    banks_dir,
                    sha256=str(request.get("sha256") or ""),
                    name=name,
                )
            else:
                payload = base64.b64decode(str(request["zip"]), validate=True)
                bank_id = await asyncio.to_thread(
                    install_zip, payload, banks_dir, name=name
                )
            await asyncio.to_thread(self._ensure_profile, bank_id)
            self._last_result = bank_id
            self._last_error = ""
            logger.info("Voice bank installed: %s", bank_id)
        except (BankInstallError, OSError, ValueError) as exc:
            self._last_error = str(exc)
            self._last_result = ""
            logger.warning("Voice bank install failed: %s", exc)
        finally:
            self._job_task = None
            self._bank_cache.clear()
            self._refresh_previews()

    # ---- page and APIs ----
    @register.page(
        "/gallery",
        menu=PageMenu(
            label={"zh": "动物语", "en": "Animalese"}, icon="Microphone", order=120
        ),
    )
    def gallery(self) -> PluginPage:
        return PluginPage.from_folder("./ui")

    @register.api("GET", "/voices")
    async def api_voices(self) -> dict:
        entries = await asyncio.to_thread(self.preview_entries)
        return {
            "demo": PREVIEW_TEXT,
            "rate": PREVIEW_RATE,
            "profiles": entries,
            "generated": sum(1 for entry in entries if entry.get("preview")),
            "expected": len(entries),
            "missing": sorted(
                {
                    entry["bank"]
                    for entry in entries
                    if entry.get("reason") and entry.get("bank")
                }
            ),
        }

    @register.api("GET", "/preview/{entry_id}")
    async def api_preview(self, entry_id: str) -> dict:
        if not _SAFE_ENTRY_ID.fullmatch(entry_id):
            raise HTTPException(status_code=400, detail="invalid preview id")
        path = self._preview_path(entry_id)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="preview not ready")
        text = await asyncio.to_thread(path.read_text, "utf-8")
        return json.loads(text)

    @register.api("GET", "/banks")
    async def api_banks(self) -> dict:
        installed = await asyncio.to_thread(self.installed_banks)
        sources = await asyncio.to_thread(self._cached_sources)
        installed_ids = {bank["id"] for bank in installed}
        return {
            "installed": installed,
            "sources": sources,
            "deps": self.dependency_state(),
            "job": dict(self._job),
            "feed": [
                {**item, "installed": item["id"] in installed_ids}
                for item in self._feed
            ],
            "feed_source": str(self.plugin_cfg.get("bank_feed") or ""),
            "feed_error": self._feed_error,
            "bank_root": str(self._bank_root() or ""),
            "result": self._last_result,
            "error": self._last_error,
        }

    @register.api("POST", "/banks/install")
    async def api_install(self, payload: dict) -> dict:
        request = payload if isinstance(payload, dict) else {}
        if self._job_task is not None and not self._job_task.done():
            raise HTTPException(status_code=409, detail="已有任务在跑")
        if request.get("bake"):
            spec = request.get("bake") or {}
            try:
                self._start_bake(
                    str(spec.get("kind") or "sapi"),
                    str(spec.get("voice") or ""),
                    str(spec.get("id") or "sapi-bank"),
                )
            except RuntimeError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"ok": True}
        if not request.get("zip") and not request.get("url"):
            raise HTTPException(status_code=400, detail="缺少 zip 或 url")
        url = str(request.get("url") or "")
        if url and not url.lower().startswith(("http://", "https://")):
            # A local catalog resolves its entries to filesystem paths, so only
            # the paths that catalog declares may be read, never one the page
            # invents.
            if url not in {item["url"] for item in self._feed}:
                raise HTTPException(
                    status_code=400, detail="只支持 http/https 链接或目录里声明的本地路径"
                )
        self._job = {}
        self._job_task = asyncio.create_task(
            self._run_install(request), name="animalese-install"
        )
        return {"ok": True}
