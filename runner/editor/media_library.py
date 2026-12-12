"""Media Library Engine — Local Folder/File Scanner, Thumbnails, Real Audio Waveforms,
and Online Public Asset Search (Wikimedia Commons & Licensed GitHub Repos).

Strict Safety Rules:
- Local library works 100% offline without touching network.
- Online search always surfaces asset type, author, source, and explicit license before import.
- Online import ONLY accepts supported media formats (video/image/audio) or validated effect presets.
- NEVER downloads or executes code/scripts from external repositories.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import struct
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from PIL import Image

from .. import video_tools
from .schema import (
    EFFECT_PRESETS,
    SUPPORTED_AUDIO_EXTS,
    SUPPORTED_IMAGE_EXTS,
    SUPPORTED_VIDEO_EXTS,
    validate_effect_params,
)

MAX_ONLINE_BYTES = 100 * 1024 * 1024  # 100 MB safety cap
USER_AGENT = "HanaMediaVideoEditor/3.0 (https://github.com/Payne2003/hanamedia)"


def classify_media_path(path: str | Path) -> str | None:
    ext = Path(str(path)).suffix.lower()
    if ext in SUPPORTED_VIDEO_EXTS:
        return "video"
    if ext in SUPPORTED_IMAGE_EXTS:
        return "image"
    if ext in SUPPORTED_AUDIO_EXTS:
        return "audio"
    return None


def _probe_media_ff(path: Path) -> dict[str, Any]:
    """Probe duration, width, height, and audio presence using FFmpeg (works even without ffprobe)."""
    info = {"duration": 0.0, "width": 0, "height": 0, "has_audio": False}
    try:
        pr = video_tools.probe(path)
        if isinstance(pr, dict):
            info["duration"] = round(float(pr.get("duration") or 0.0), 3)
            info["width"] = int(pr.get("width") or 0)
            info["height"] = int(pr.get("height") or 0)
    except Exception:
        pass

    ff = video_tools.ffmpeg()
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if ff:
        try:
            proc = subprocess.run(
                [ff, "-hide_banner", "-i", str(path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=12,
                creationflags=no_win,
            )
            stderr = proc.stderr or ""
            if info["duration"] <= 0.0:
                m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
                if m_dur:
                    info["duration"] = round(int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3)), 3)
            if info["width"] <= 0:
                m_dim = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", stderr)
                if m_dim:
                    info["width"] = int(m_dim.group(1))
                    info["height"] = int(m_dim.group(2))
            info["has_audio"] = bool(re.search(r"Stream\s+#\d+:\d+.*Audio:", stderr))
        except (OSError, subprocess.TimeoutExpired):
            pass
    return info


def extract_waveform(path: Path, bins: int = 48) -> list[float]:
    """Extract real normalized audio peak waveform (0.0..1.0) using FFmpeg PCM decoding."""
    ff = video_tools.ffmpeg()
    if not ff or not path.is_file():
        return []
    try:
        proc = subprocess.run(
            [ff, "-v", "error", "-i", str(path), "-ac", "1", "-ar", "4000", "-f", "s16le", "-"],
            capture_output=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = proc.stdout or b""
        n_samples = len(raw) // 2
        if n_samples < 8:
            return []
        samples = struct.unpack(f"<{n_samples}h", raw[:n_samples * 2])
        bins = max(8, min(128, int(bins)))
        step = max(1, n_samples // bins)
        peaks = []
        for i in range(bins):
            chunk = samples[i * step:(i + 1) * step]
            if not chunk:
                peaks.append(0.0)
            else:
                pk = max(abs(x) for x in chunk) / 32768.0
                peaks.append(round(min(1.0, pk), 3))
        top = max(peaks) if peaks else 0.0
        if top > 0.05:
            peaks = [round(min(1.0, v / top), 3) for v in peaks]
        return peaks
    except (OSError, subprocess.TimeoutExpired, struct.error):
        return []


def generate_thumbnail(path: Path, kind: str, thumbs_dir: Path, duration: float = 0.0) -> str:
    """Generate and cache a crisp 240x135 JPEG thumbnail for video/image assets."""
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    try:
        st = path.stat()
        key = hashlib.sha1(f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode(), usedforsecurity=False).hexdigest()[:16]
    except OSError:
        key = uuid.uuid4().hex[:16]
    out = thumbs_dir / f"{key}.jpg"
    if out.is_file():
        return str(out)

    if kind == "image":
        try:
            with Image.open(path) as img:
                im = img.convert("RGB")
                im.thumbnail((240, 160), Image.Resampling.LANCZOS)
                im.save(out, format="JPEG", quality=84)
            return str(out)
        except OSError:
            return ""

    if kind == "video":
        ff = video_tools.ffmpeg()
        if not ff:
            return ""
        seek = min(max(0.0, duration * 0.15), 2.0) if duration > 0.3 else 0.0
        try:
            subprocess.run(
                [ff, "-v", "error", "-y", "-ss", f"{seek:.2f}", "-i", str(path), "-frames:v", "1",
                 "-vf", "scale=240:-2:flags=lanczos", "-q:v", "5", str(out)],
                capture_output=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if out.is_file():
                return str(out)
        except (OSError, subprocess.TimeoutExpired):
            return ""
    return ""


def probe_asset(
    path: str | Path,
    thumbs_dir: Path,
    *,
    source: str = "local",
    author: str = "",
    license_name: str = "local",
    source_url: str = "",
) -> dict[str, Any]:
    """Build a complete library asset record with real duration, thumbnail, and waveform."""
    p = Path(str(path)).expanduser().resolve()
    if not p.is_file():
        raise ValueError(f"Không tìm thấy tệp media: {p}")
    kind = classify_media_path(p)
    if not kind:
        raise ValueError(f"Định dạng tệp chưa được hỗ trợ: {p.suffix}")

    width, height, duration, has_audio = 0, 0, 5.0, False
    waveform: list[float] = []
    if kind == "image":
        try:
            with Image.open(p) as im:
                width, height = im.size
        except OSError:
            pass
    else:
        meta = _probe_media_ff(p)
        duration = max(0.1, float(meta["duration"] or 1.0))
        width = int(meta["width"] or 0)
        height = int(meta["height"] or 0)
        has_audio = bool(meta["has_audio"]) or kind == "audio"
        if has_audio:
            waveform = extract_waveform(p, bins=48)

    thumb = generate_thumbnail(p, kind, thumbs_dir, duration=duration)
    return {
        "asset_id": f"ast_{uuid.uuid4().hex[:8]}",
        "kind": kind,
        "name": p.name,
        "path": str(p),
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "has_audio": has_audio,
        "thumbnail_path": thumb,
        "waveform": waveform,
        "source": source,
        "author": author,
        "license": license_name,
        "source_url": source_url,
    }


def scan_folder_assets(folder: str | Path, thumbs_dir: Path, *, recursive: bool = False, limit: int = 300) -> list[dict[str, Any]]:
    """Scan a local directory for all supported videos, images, and audio files (100% offline)."""
    root = Path(str(folder or "")).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Thư mục không tồn tại: {root}")
    iterator = root.rglob("*") if recursive else root.iterdir()
    files = sorted(
        (p for p in iterator if p.is_file() and classify_media_path(p) is not None),
        key=lambda p: p.name.lower(),
    )[:limit]
    assets: list[dict[str, Any]] = []
    for f in files:
        try:
            assets.append(probe_asset(f, thumbs_dir, source="local", license_name="local"))
        except ValueError:
            continue
    return assets


# ---------------------------------------------------------------------------
# Online Asset Discovery: Wikimedia Commons + Licensed GitHub Repos
# ---------------------------------------------------------------------------
def _strip_html(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", str(raw or ""))
    return re.sub(r"\s+", " ", html.unescape(txt)).strip()


def _http_get_json(url: str, *, timeout: int = 12) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def search_wikimedia_commons(query: str, *, kind: str = "all", limit: int = 12) -> list[dict[str, Any]]:
    """Search Wikimedia Commons public API for openly licensed images, audio, and videos."""
    q = str(query or "").strip()
    if not q:
        return []
    limit = max(1, min(24, int(limit or 12)))
    filetype_hint = {"video": "filetype:video", "audio": "filetype:audio", "image": "filetype:bitmap"}.get(kind, "")
    full_q = f"{q} {filetype_hint}".strip()
    params = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrnamespace": "6",  # File: namespace
        "gsrsearch": full_q,
        "gsrlimit": str(limit),
        "prop": "imageinfo",
        "iiprop": "url|mime|size|extmetadata|dimensions",
        "iiurlwidth": "320",
    })
    url = f"https://commons.wikimedia.org/w/api.php?{params}"
    data = _http_get_json(url, timeout=12)
    pages = ((data or {}).get("query") or {}).get("pages") or {}
    results: list[dict[str, Any]] = []
    for page in pages.values():
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        ii = infos[0]
        dl_url = str(ii.get("url") or "")
        mime = str(ii.get("mime") or "").lower()
        asset_kind = classify_media_path(urllib.parse.urlsplit(dl_url).path)
        if not asset_kind:
            if mime.startswith("image/"):
                asset_kind = "image"
            elif mime.startswith("audio/"):
                asset_kind = "audio"
            elif mime.startswith("video/"):
                asset_kind = "video"
            else:
                continue
        if kind != "all" and asset_kind != kind:
            continue
        ext_meta = ii.get("extmetadata") or {}
        author = _strip_html((ext_meta.get("Artist") or {}).get("value") or "") or "Wikimedia Contributor"
        lic = _strip_html((ext_meta.get("LicenseShortName") or {}).get("value") or "") or "Wikimedia Commons License"
        title = str(page.get("title") or "").replace("File:", "").strip()
        results.append({
            "online_id": f"wm_{page.get('pageid', uuid.uuid4().hex[:6])}",
            "title": title,
            "kind": asset_kind,
            "author": author[:80],
            "source": "Wikimedia Commons",
            "license": lic[:60],
            "preview_url": str(ii.get("thumburl") or dl_url),
            "download_url": dl_url,
            "source_url": str(ii.get("descriptionurl") or dl_url),
            "mime": mime,
            "size_bytes": int(ii.get("size") or 0),
            "width": int(ii.get("width") or 0),
            "height": int(ii.get("height") or 0),
            "duration": float(ii.get("duration") or 0.0),
        })
    return results


def search_github_assets(query_or_url: str, *, limit: int = 10) -> list[dict[str, Any]]:
    """Inspect a public GitHub repo URL or search licensed GitHub repos for supported media files / effect preset JSONs.

    NEVER downloads or executes code — only lists supported media formats or validated preset JSON schemas.
    """
    q = str(query_or_url or "").strip()
    if not q:
        return []
    m_repo = re.match(r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$", q)
    if m_repo:
        owner, repo = m_repo.group(1), m_repo.group(2)
        repo_info = _http_get_json(f"https://api.github.com/repos/{owner}/{repo}", timeout=12)
        lic_obj = repo_info.get("license") or {}
        spdx = str(lic_obj.get("spdx_id") or "").strip()
        if not spdx or spdx.upper() == "NOASSERTION":
            raise ValueError(f"Kho GitHub {owner}/{repo} không có giấy phép SPDX rõ ràng — bị chặn nhập.")
        branch = str(repo_info.get("default_branch") or "main")
        tree = _http_get_json(f"https://api.github.com/repos/{owner}/{repo}/git/trees/{branch}?recursive=1", timeout=12)
        results: list[dict[str, Any]] = []
        for entry in (tree.get("tree") or []):
            if entry.get("type") != "blob":
                continue
            fpath = str(entry.get("path") or "")
            asset_kind = classify_media_path(fpath)
            is_preset = fpath.lower().endswith(".json") and "preset" in fpath.lower()
            if not asset_kind and not is_preset:
                continue
            raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{urllib.parse.quote(fpath)}"
            results.append({
                "online_id": f"gh_{hashlib.sha1(raw_url.encode(), usedforsecurity=False).hexdigest()[:10]}",
                "title": Path(fpath).name,
                "kind": "effect_preset" if is_preset else asset_kind,
                "author": owner,
                "source": f"GitHub ({owner}/{repo})",
                "license": spdx,
                "preview_url": raw_url if asset_kind == "image" else "",
                "download_url": raw_url,
                "source_url": f"https://github.com/{owner}/{repo}/blob/{branch}/{fpath}",
                "mime": "",
                "size_bytes": int(entry.get("size") or 0),
                "duration": 0.0,
            })
            if len(results) >= limit:
                break
        return results

    # General GitHub repo search for openly licensed media/preset repositories
    params = urllib.parse.urlencode({"q": f"{q} in:name,description,topics", "sort": "stars", "per_page": str(min(10, limit))})
    data = _http_get_json(f"https://api.github.com/search/repositories?{params}", timeout=12)
    results = []
    for r in (data.get("items") or []):
        lic_obj = r.get("license") or {}
        spdx = str(lic_obj.get("spdx_id") or "").strip()
        if not spdx or spdx.upper() == "NOASSERTION":
            continue  # Only surface repositories with an explicit SPDX license!
        full_name = str(r.get("full_name") or "")
        html_url = str(r.get("html_url") or "")
        results.append({
            "online_id": f"ghrepo_{r.get('id', '')}",
            "title": full_name,
            "kind": "github_repo",
            "author": str((r.get("owner") or {}).get("login") or ""),
            "source": "GitHub",
            "license": spdx,
            "preview_url": str((r.get("owner") or {}).get("avatar_url") or ""),
            "download_url": html_url,
            "source_url": html_url,
            "description": str(r.get("description") or "")[:180],
            "size_bytes": 0,
            "duration": 0.0,
        })
    return results


def search_online_assets(query: str, *, provider: str = "wikimedia", kind: str = "all", limit: int = 12) -> dict[str, Any]:
    """Search supported public online sources gracefully (offline-safe)."""
    prov = str(provider or "wikimedia").strip().lower()
    try:
        if prov == "github" or str(query or "").strip().startswith("https://github.com/"):
            items = search_github_assets(query, limit=limit)
            return {"ok": True, "provider": "github", "items": items, "offline": False}
        items = search_wikimedia_commons(query, kind=kind, limit=limit)
        return {"ok": True, "provider": "wikimedia", "items": items, "offline": False}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {
            "ok": False,
            "provider": prov,
            "items": [],
            "offline": True,
            "error": f"Không thể kết nối nguồn trực tuyến (thư viện cục bộ vẫn hoạt động bình thường): {str(exc)[:180]}",
        }
    except ValueError as exc:
        return {"ok": False, "provider": prov, "items": [], "offline": False, "error": str(exc)}


def import_online_asset(item: dict[str, Any], cache_dir: Path, thumbs_dir: Path) -> dict[str, Any]:
    """Download a verified online media file or validate an online effect preset safely (NO code execution)."""
    url = str(item.get("download_url") or "").strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("https", "http"):
        raise ValueError("URL tài nguyên trực tuyến không hợp lệ.")
    host = (parsed.hostname or "").lower()
    allowed_hosts = ("upload.wikimedia.org", "commons.wikimedia.org", "raw.githubusercontent.com")
    if not any(host == h or host.endswith("." + h) for h in allowed_hosts):
        raise ValueError(f"Chỉ hỗ trợ nhập trực tiếp từ Wikimedia Commons hoặc GitHub Raw (host '{host}' bị từ chối).")

    kind = str(item.get("kind") or "")
    if kind == "github_repo":
        raise ValueError("Hãy mở kho GitHub này để xem các tệp media/preset được hỗ trợ bên trong.")

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read(MAX_ONLINE_BYTES + 1)
    if len(raw) > MAX_ONLINE_BYTES:
        raise ValueError("Tệp trực tuyến vượt quá giới hạn an toàn 100 MB.")

    if kind == "effect_preset":
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError(f"Tệp preset JSON không hợp lệ: {exc}") from None
        if not isinstance(obj, dict) or str(obj.get("preset_id") or "") not in EFFECT_PRESETS:
            raise ValueError("Preset phải tham chiếu `preset_id` nằm trong danh sách hiệu ứng được hỗ trợ (không chạy mã ngoài).")
        validated = validate_effect_params(obj["preset_id"], obj.get("params") if isinstance(obj.get("params"), dict) else None)
        return {
            "kind": "effect_preset",
            "preset_id": obj["preset_id"],
            "name": str(obj.get("name") or item.get("title") or EFFECT_PRESETS[obj["preset_id"]]["name"])[:80],
            "params": validated,
            "author": str(item.get("author") or ""),
            "source": str(item.get("source") or ""),
            "license": str(item.get("license") or ""),
        }

    ext = Path(parsed.path).suffix.lower()
    if classify_media_path("x" + ext) is None:
        raise ValueError(f"Định dạng '{ext or 'không rõ'}' không được editor hỗ trợ.")

    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(str(item.get("title") or Path(parsed.path).name)).stem)[:60] or "asset"
    dest = cache_dir / f"{safe_stem}_{uuid.uuid4().hex[:6]}{ext}"
    dest.write_bytes(raw)

    return probe_asset(
        dest,
        thumbs_dir,
        source=str(item.get("source") or "online"),
        author=str(item.get("author") or ""),
        license_name=str(item.get("license") or ""),
        source_url=str(item.get("source_url") or url),
    )
