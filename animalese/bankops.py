"""Install a voice bank from a zip the page handed to assets/incoming/.

The host only lets a plugin page write into its own assets/ directory, so
"download a bank" is split in two: the page drops a .zip (or a .url.txt with a
zip URL) into assets/incoming/, and the plugin (which owns the filesystem and
may use the network when the manifest declares it) installs it into banks/.

Nothing here is host-specific; the same functions back the animalese-bank CLI.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

MAX_ZIP_BYTES = 200 * 1024 * 1024
MAX_FILES = 4000


class BankInstallError(RuntimeError):
    pass


def _safe_members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    infos = archive.infolist()
    if len(infos) > MAX_FILES:
        raise BankInstallError(f"压缩包文件太多（{len(infos)} > {MAX_FILES}）")
    total = sum(i.file_size for i in infos)
    if total > MAX_ZIP_BYTES:
        raise BankInstallError("压缩包解压后过大")
    for info in infos:
        name = info.filename.replace("\\\\", "/")
        parts = [p for p in name.split("/") if p]
        if not parts or name.startswith("/") or ".." in parts:
            raise BankInstallError(f"压缩包含非法路径: {info.filename}")
        mode = info.external_attr >> 16
        if mode and (mode & 0o170000) == 0o120000:
            raise BankInstallError(f"压缩包含符号链接: {info.filename}")
    return infos


def _bank_root(extracted: Path) -> Path:
    if (extracted / "manifest.json").is_file():
        return extracted
    dirs = [p for p in extracted.iterdir() if p.is_dir()]
    if len(dirs) == 1 and (dirs[0] / "manifest.json").is_file():
        return dirs[0]
    raise BankInstallError("包里没有 manifest.json（应在根目录或唯一子目录）")


def _validate(root: Path) -> dict:
    import json

    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BankInstallError(f"manifest.json 读不出来: {exc}") from exc
    units = manifest.get("units")
    if not isinstance(units, dict) or not units:
        raise BankInstallError("manifest.json 里没有 units")
    for key, entry in list(units.items())[:3]:
        rel = entry if isinstance(entry, str) else str((entry or {}).get("file", ""))
        if not rel or not (root / rel).is_file():
            raise BankInstallError(f"缺少单元文件: {rel or key}")
    return manifest


def install_zip(zip_bytes: bytes, banks_dir: Path, *, name: str = "") -> str:
    """Unpack a bank zip into banks_dir; returns the installed bank id."""
    banks_dir = Path(banks_dir)
    banks_dir.mkdir(parents=True, exist_ok=True)
    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise BankInstallError("不是有效的 zip") from exc
    with archive:
        _safe_members(archive)
        staging = banks_dir.parent / f".staging-{abs(hash(zip_bytes)) % 100000}"
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        try:
            archive.extractall(staging)
            root = _bank_root(staging)
            _validate(root)
            bank_id = (name or root.name or "bank").strip() or "bank"
            bank_id = "".join(c for c in bank_id if c.isalnum() or c in "-_") or "bank"
            target = banks_dir / bank_id
            if target.exists():
                shutil.rmtree(target)
            shutil.move(str(root), str(target))
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return bank_id


def _fetch(url: str, timeout: float = 30.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "echo-animalese/0.2"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def load_feed(source: str) -> list[dict]:
    """读取音库目录（catalog）。source 可以是 http(s) 链接或本地 catalog.json。"""
    text = source.strip()
    if not text:
        return []
    if text.lower().startswith(("http://", "https://")):
        raw = _fetch(text).decode("utf-8", "replace")
        base = urllib.parse.urljoin(text, ".")
    else:
        path = Path(text)
        raw = path.read_text(encoding="utf-8")
        base = str(path.parent)
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise BankInstallError(f"目录不是合法 JSON: {exc}") from exc
    items = payload.get("banks") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise BankInstallError("目录里没有 banks 数组")
    entries: list[dict] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        url = str(item.get("url") or "")
        if url and not url.lower().startswith(("http://", "https://")):
            url = urllib.parse.urljoin(base + "/", url) if base.startswith("http") else str(Path(base) / url)
        entries.append(
            {
                "id": str(item["id"]),
                "name": str(item.get("name") or item["id"]),
                "voice": str(item.get("voice") or ""),
                "units": int(item.get("units") or 0),
                "size": int(item.get("size") or 0),
                "sha256": str(item.get("sha256") or ""),
                "license": str(item.get("license") or ""),
                "url": url,
            }
        )
    return entries


def install_from_url(url: str, banks_dir: Path, *, sha256: str = "", name: str = "") -> str:
    if not url:
        raise BankInstallError("没有下载地址")
    if url.lower().startswith(("http://", "https://")):
        payload = _fetch(url, timeout=120.0)
    else:
        payload = Path(url).read_bytes()
    if sha256 and hashlib.sha256(payload).hexdigest().lower() != sha256.lower():
        raise BankInstallError("sha256 不匹配")
    return install_zip(payload, banks_dir, name=name)


def download_zip(url: str, timeout: float = 60.0) -> bytes:
    if not url.lower().startswith(("http://", "https://")):
        raise BankInstallError("只支持 http/https 链接")
    request = urllib.request.Request(url, headers={"User-Agent": "echo-animalese/0.2"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(MAX_ZIP_BYTES + 1)
    if len(data) > MAX_ZIP_BYTES:
        raise BankInstallError("下载体积超限")
    return data
