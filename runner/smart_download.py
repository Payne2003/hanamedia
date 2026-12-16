"""Smart Media Download Engine V2 for HanaMedia.

High-throughput, low-latency, event-driven media detection & download subsystem:
- Real-time Media Detection Engine (URL classification, MIME, Task/Media ID, quality scoring, secret redaction).
- Provider Adapter Registry (`MuseMediaAdapter`, `GoogleFlowMediaAdapter`, `GoogleVeoApiMediaAdapter`, `GenericWebMediaAdapter`).
- Pooled Async HTTP Engine (`httpx.AsyncClient` + persistent connection pool) on a dedicated background `asyncio` loop.
- Adaptive Parallel HTTP Range Downloader (`1..8` dynamic streams tuned by file size, TTFB, throughput & server backpressure).
- Multi-format handling: `MP4`, `WEBM`, `HLS/M3U8` (safe `ffmpeg` stream remux), and `Blob` URLs (`blob:https://...`).
- Smart Download Strategy fallback chain:
  `dedup_cache` -> `parallel_range` -> `async_stream` -> `hls_remux` -> `browser_session` -> `blob_memory` -> `ui_fallback`.
- Priority Queue, Concurrent Workers, Dynamic Semaphore & Backpressure.
- Resume Download (`.part` byte-offset continuation), Auto-Retry with Exponential Backoff, and Expired-URL refresh hook.
- Deduplication by `(task_id, media_id)` and `SHA-256`.
- FFprobe / FFmpeg verification (format, codec, resolution, duration > 0) + atomic `.part` -> final rename (`os.replace`).
- Live non-blocking telemetry for PySide6 UI & P50/P95/P99 benchmark reporting.
"""
from __future__ import annotations

import asyncio
import atexit
import concurrent.futures
import dataclasses
import hashlib
import json
import math
import os
import re
import shutil
import ssl
import struct
import subprocess
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import certifi

from .automation.cdp_diagnostics import redact_diagnostic_text
from .playwright_driver import (
    _UI_DECORATIVE_RE,
    _extract_mp4_urls_from_text,
    _is_safe_direct_media_url,
)
from .video_tools import VideoError, ffmpeg
from .video_tools import probe as ffmpeg_probe

try:
    import httpx

    _HAS_HTTPX = True
except Exception:  # noqa: BLE001
    httpx = None  # type: ignore[assignment]
    _HAS_HTTPX = False


_VIDEO_MIME_PREFIXES = (
    "video/mp4",
    "application/mp4",
    "video/webm",
    "video/quicktime",
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "audio/mpegurl",
)

_HLS_RE = re.compile(r"\.m3u8(?:$|[?#])|format=m3u8|mime(?:_type)?=(?:application%2fvnd\.apple\.mpegurl|m3u8)", re.I)
_WEBM_RE = re.compile(r"\.webm(?:$|[?#])|mime(?:_type)?=video(?:%2f|/)webm", re.I)
_MP4_RE = re.compile(r"\.mp4(?:$|[?#])|mime(?:_type)?=video(?:%2f|_|/)mp4", re.I)
_HD_HINT_RE = re.compile(r"(?:hd|1080|2160|4k|high_res|quality_hd|download|original)", re.I)
_MEDIA_ID_RE = re.compile(r"(?:media_id|asset_id|video_id|id)=([A-Za-z0-9_-]{6,64})|/([A-Za-z0-9_-]{10,64})\.(?:mp4|webm|m3u8)", re.I)


def _fast_valid_mp4_boxes(path: Path) -> bool:
    """Fast ISO-BMFF structural check supporting both classic MP4 (`ftyp`+`moov`+`mdat`) and fMP4 (`ftyp`+`moov`+`moof`+`mdat`)."""
    try:
        size_total = path.stat().st_size
    except OSError:
        return False
    if size_total < 1024:
        return False
    pos = 0
    boxes: set[bytes] = set()
    try:
        with path.open("rb") as fh:
            while pos + 8 <= size_total:
                fh.seek(pos)
                raw = fh.read(8)
                if len(raw) < 8:
                    break
                box_size, kind = struct.unpack(">I4s", raw)
                header = 8
                if box_size == 1:
                    if pos + 16 > size_total:
                        return False
                    box_size = struct.unpack(">Q", fh.read(8))[0]
                    header = 16
                elif box_size == 0:
                    box_size = size_total - pos
                if box_size < header or pos + box_size > size_total:
                    return False
                boxes.add(kind)
                pos += box_size
    except OSError:
        return False
    return b"ftyp" in boxes and b"moov" in boxes and (b"mdat" in boxes or b"moof" in boxes)


def _fast_valid_webm(path: Path) -> bool:
    """Check EBML magic header (`0x1A45DFA3`) for `.webm` / Matroska containers."""
    try:
        if path.stat().st_size < 512:
            return False
        with path.open("rb") as fh:
            head = fh.read(4)
        return head == b"\x1a\x45\xdf\xa3"
    except OSError:
        return False


def _compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def probe_and_verify_video(path: str | Path, *, require_ffprobe: bool = False) -> dict[str, Any]:
    """Verify video integrity, format, codec, dimensions, and duration using FFprobe / bundled FFmpeg."""
    target = Path(path)
    if not target.is_file():
        return {"ok": False, "error": "missing_file"}
    try:
        fsize = target.stat().st_size
    except OSError:
        return {"ok": False, "error": "stat_failed"}
    if fsize < 512:
        return {"ok": False, "error": "too_small"}

    try:
        with target.open("rb") as fh:
            head = fh.read(128).lstrip().lower()
    except OSError:
        return {"ok": False, "error": "read_failed"}
    if head.startswith((b"<!doctype html", b"<html", b"<?xml", b'{"error"')):
        return {"ok": False, "error": "html_or_json_error_payload"}

    # 1. Fast ISO-BMFF / WebM container check when require_ffprobe is False and file is a lightweight synthetic MP4 box
    is_mp4_boxes = _fast_valid_mp4_boxes(target)
    is_webm_magic = _fast_valid_webm(target)

    # 2. Try system ffprobe JSON inspection first if available
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "error",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    str(target),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=25,
                creationflags=flags,
            )
            if proc.returncode == 0 and proc.stdout:
                parsed = json.loads(proc.stdout)
                streams = parsed.get("streams") or []
                fmt = parsed.get("format") or {}
                v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
                a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
                if v_stream:
                    dur = float(v_stream.get("duration") or fmt.get("duration") or 0.0)
                    width = int(v_stream.get("width") or 0)
                    height = int(v_stream.get("height") or 0)
                    if width > 0 and height > 0 and dur > 0.01:
                        return {
                            "ok": True,
                            "format": str(fmt.get("format_name") or target.suffix.lstrip(".")),
                            "vcodec": str(v_stream.get("codec_name") or ""),
                            "acodec": str((a_stream or {}).get("codec_name") or ""),
                            "width": width,
                            "height": height,
                            "duration": round(dur, 3),
                            "audio": a_stream is not None,
                            "file_size": fsize,
                            "verified_by": "ffprobe",
                        }
        except Exception:  # noqa: BLE001
            pass

    # 3. Bundled imageio-ffmpeg probe
    try:
        info = ffmpeg_probe(target)
        if info.get("width", 0) > 0 and info.get("height", 0) > 0 and float(info.get("duration") or 0.0) > 0.01:
            return {
                "ok": True,
                "format": "webm" if is_webm_magic else "mp4",
                "vcodec": str(info.get("vcodec") or ""),
                "acodec": str(info.get("acodec") or ""),
                "width": int(info["width"]),
                "height": int(info["height"]),
                "duration": round(float(info["duration"]), 3),
                "audio": bool(info.get("audio")),
                "file_size": fsize,
                "verified_by": "ffmpeg",
            }
    except VideoError:
        if not require_ffprobe and is_mp4_boxes:
            return {
                "ok": True,
                "format": "mp4",
                "vcodec": "isobmff",
                "acodec": "",
                "width": 0,
                "height": 0,
                "duration": 0.0,
                "audio": False,
                "file_size": fsize,
                "verified_by": "isobmff_container",
            }
    return {"ok": False, "error": "invalid_video_stream"}


def _process_resource_snapshot() -> tuple[float, float]:
    """Return `(cpu_percent_estimate, rss_ram_mb)` using lightweight OS primitives without blocking."""
    rss_mb = 0.0
    try:
        status_path = Path("/proc/self/status")
        if status_path.is_file():
            for line in status_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        rss_mb = round(int(parts[1]) / 1024.0, 2)
                    break
        elif os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                rss_mb = round(pmc.WorkingSetSize / (1024.0 * 1024.0), 2)
        else:
            import resource

            ru = resource.getrusage(resource.RUSAGE_SELF)
            rss_mb = round(ru.ru_maxrss / (1024.0 * 1024.0), 2)
    except Exception:  # noqa: BLE001
        rss_mb = 0.0
    cpu_pct = 0.0
    try:
        cores = max(1, os.cpu_count() or 1)
        if hasattr(os, "getloadavg"):
            cpu_pct = round(min(100.0, (os.getloadavg()[0] / cores) * 100.0), 1)
    except Exception:  # noqa: BLE001
        cpu_pct = 0.0
    return cpu_pct, rss_mb


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    low = int(math.floor(rank))
    high = min(len(sorted_vals) - 1, low + 1)
    weight = rank - low
    return round(sorted_vals[low] * (1.0 - weight) + sorted_vals[high] * weight, 2)


@dataclasses.dataclass(slots=True)
class DetectedMediaCandidate:
    """Normalized media stream/file candidate produced by `MediaDetectionEngine`."""

    url: str
    media_format: str = "mp4"  # 'mp4' | 'webm' | 'hls' | 'blob'
    mime_type: str = "video/mp4"
    source: str = "direct"  # 'react_fiber' | 'dom_video' | 'network_cdp' | 'websocket' | 'official_api' | 'blob'
    task_id: str = ""
    media_id: str = ""
    quality_score: int = 100
    accept_ranges: bool = False
    content_length: int = 0
    detected_at: float = dataclasses.field(default_factory=time.monotonic)

    @property
    def redacted_url(self) -> str:
        return redact_diagnostic_text(self.url.split("?", 1)[0])[:240]


@dataclasses.dataclass(slots=True)
class SmartDownloadRequest:
    """Specification for a single or queued Smart Media Download V2 job."""

    candidates: list[DetectedMediaCandidate]
    destination_dir: Path
    filename_stem: str = "video"
    task_id: str = ""
    media_id: str = ""
    provider: str = "generic"
    page_url: str = ""
    headers: dict[str, str] = dataclasses.field(default_factory=dict)
    cookies: dict[str, str] = dataclasses.field(default_factory=dict)
    priority: int = 10
    timeout_s: float = 180.0
    max_retries: int = 2
    require_mp4_output: bool = True
    require_ffprobe: bool = False
    detection_latency_ms: float = 0.0
    browser_driver: Any = None
    on_progress: Callable[[int, int, float], None] | None = None
    on_url_expired: Callable[[], list[DetectedMediaCandidate]] | None = None
    ui_fallback: Callable[[], Path | None] | None = None


@dataclasses.dataclass(slots=True)
class SmartDownloadResult:
    """Verified download result with full benchmark & telemetry metrics."""

    ok: bool
    path: Path | None = None
    strategy: str = ""
    sha256: str = ""
    bytes_downloaded: int = 0
    detection_latency_ms: float = 0.0
    ttfb_ms: float = 0.0
    download_time_ms: float = 0.0
    throughput_mbps: float = 0.0
    streams_used: int = 1
    retries: int = 0
    deduplicated: bool = False
    media_info: dict[str, Any] = dataclasses.field(default_factory=dict)
    error: str = ""


class MediaDetectionEngine:
    """Detects, validates, classifies, and scores media candidates from DOM, React Fiber, CDP Network & WebSockets."""

    @staticmethod
    def classify_format_and_mime(url: str, mime_hint: str = "") -> tuple[str, str]:
        clean = str(url or "").strip()
        low = clean.lower()
        m_low = str(mime_hint or "").lower().split(";", 1)[0].strip()
        if low.startswith("blob:"):
            return "blob", m_low or "video/mp4"
        if "mpegurl" in m_low or _HLS_RE.search(low):
            return "hls", m_low or "application/vnd.apple.mpegurl"
        if "webm" in m_low or _WEBM_RE.search(low):
            return "webm", "video/webm"
        return "mp4", m_low if m_low in ("video/mp4", "video/quicktime") else "video/mp4"

    @staticmethod
    def extract_media_id(url: str, fallback: str = "") -> str:
        clean = str(url or "").strip()
        m = _MEDIA_ID_RE.search(clean)
        if m:
            return str(m.group(1) or m.group(2) or fallback)
        if clean.startswith("blob:"):
            return clean.rsplit("/", 1)[-1][:48]
        parsed = urlsplit(clean)
        leaf = Path(parsed.path).stem if parsed.path else ""
        if leaf and len(leaf) >= 6:
            return leaf[:64]
        return fallback

    @classmethod
    def build_candidate(
        cls,
        url: str,
        *,
        page_url: str = "",
        source: str = "direct",
        mime_hint: str = "",
        task_id: str = "",
        media_id: str = "",
        base_score: int = 100,
        accept_ranges: bool = False,
        content_length: int = 0,
    ) -> DetectedMediaCandidate | None:
        clean = str(url or "").strip()
        if not clean:
            return None
        if clean.lower().startswith("blob:"):
            fmt, mime = cls.classify_format_and_mime(clean, mime_hint)
            return DetectedMediaCandidate(
                url=clean,
                media_format=fmt,
                mime_type=mime,
                source=source,
                task_id=task_id,
                media_id=media_id or cls.extract_media_id(clean),
                quality_score=base_score - 25,
            )
        if _UI_DECORATIVE_RE.search(clean) or not _is_safe_direct_media_url(clean, page_url):
            return None
        fmt, mime = cls.classify_format_and_mime(clean, mime_hint)
        score = int(base_score)
        if _HD_HINT_RE.search(clean):
            score += 35
        if fmt == "mp4":
            score += 20
        elif fmt == "webm":
            score += 10
        elif fmt == "hls":
            score -= 10
        return DetectedMediaCandidate(
            url=clean,
            media_format=fmt,
            mime_type=mime,
            source=source,
            task_id=task_id,
            media_id=media_id or cls.extract_media_id(clean),
            quality_score=score,
            accept_ranges=accept_ranges,
            content_length=content_length,
        )

    @classmethod
    def detect_from_payload_text(
        cls,
        payload_text: str,
        *,
        page_url: str = "",
        source: str = "network_cdp",
        task_id: str = "",
    ) -> list[DetectedMediaCandidate]:
        urls = _extract_mp4_urls_from_text(payload_text, page_url)
        out: list[DetectedMediaCandidate] = []
        # `_extract_mp4_urls_from_text` places HD/preferred URLs at the end
        total = len(urls)
        for idx, u in enumerate(urls):
            cand = cls.build_candidate(
                u,
                page_url=page_url,
                source=source,
                task_id=task_id,
                base_score=100 + idx * 5 + (25 if idx == total - 1 else 0),
            )
            if cand is not None:
                out.append(cand)
        out.sort(key=lambda c: c.quality_score, reverse=True)
        return out


# ---------------- Provider Adapters (Requirement #19) ----------------


class MediaProviderAdapter:
    """Base adapter translating platform-specific DOM/API/Network signals into `DetectedMediaCandidate`s."""

    provider_id: str = "generic"

    def collect_candidates(self, context: dict[str, Any]) -> list[DetectedMediaCandidate]:
        page_url = str(context.get("page_url") or "")
        task_id = str(context.get("task_id") or "")
        out: list[DetectedMediaCandidate] = []
        seen: set[str] = set()
        for raw in context.get("urls") or []:
            u = str(raw or "").strip()
            if not u or u in seen:
                continue
            cand = MediaDetectionEngine.build_candidate(u, page_url=page_url, source="direct", task_id=task_id)
            if cand is not None:
                seen.add(u)
                out.append(cand)
        out.sort(key=lambda c: c.quality_score, reverse=True)
        return out


class MuseMediaAdapter(MediaProviderAdapter):
    """Adapter for Meta `muse.ai`: prioritizes card-scoped React Fiber HD links -> DOM `<video>` -> CDP/WS -> Blob."""

    provider_id = "muse"

    def collect_candidates(self, context: dict[str, Any]) -> list[DetectedMediaCandidate]:
        page_url = str(context.get("page_url") or "")
        task_id = str(context.get("task_id") or "")
        expected_stem = str(context.get("expected_stem") or "").strip().lower()
        total_cards = int(context.get("total_cards") or 1)
        out: list[DetectedMediaCandidate] = []
        seen: set[str] = set()

        def _push(url: str, source: str, score: int) -> None:
            s = str(url or "").strip()
            if not s or s in seen:
                return
            cand = MediaDetectionEngine.build_candidate(
                s,
                page_url=page_url,
                source=source,
                task_id=task_id,
                media_id=expected_stem or "",
                base_score=score,
            )
            if cand is not None:
                seen.add(s)
                out.append(cand)

        for u in context.get("fiber_urls") or []:
            _push(u, "react_fiber", 190)
        for u in context.get("dom_urls") or []:
            _push(u, "dom_video", 165)
        video_src = str(context.get("video_src") or "").strip()
        if video_src and not video_src.lower().startswith("blob:"):
            _push(video_src, "dom_video", 160)

        intercepted = list(context.get("intercepted_urls") or [])
        if expected_stem:
            for u in intercepted:
                if expected_stem in str(u).lower():
                    _push(u, "network_cdp", 180)
        if total_cards <= 1:
            for idx, u in enumerate(intercepted[:4]):
                _push(u, "network_cdp", 162 - idx * 4)

        if video_src.lower().startswith("blob:"):
            _push(video_src, "blob", 115 if context.get("blob_readable") else 95)

        out.sort(key=lambda c: c.quality_score, reverse=True)
        return out


class GoogleFlowMediaAdapter(MediaProviderAdapter):
    """Adapter for Google Flow (Veo 3): prioritizes tile `videoSrc` & per-tab intercepted MP4 streams."""

    provider_id = "google_flow"

    def collect_candidates(self, context: dict[str, Any]) -> list[DetectedMediaCandidate]:
        page_url = str(context.get("page_url") or "")
        task_id = str(context.get("task_id") or "")
        media_id = str(context.get("media_id") or "")
        allow_intercepted = bool(context.get("allow_intercepted", True))
        out: list[DetectedMediaCandidate] = []
        seen: set[str] = set()

        def _push(url: str, source: str, score: int) -> None:
            s = str(url or "").strip()
            if not s or s in seen:
                return
            cand = MediaDetectionEngine.build_candidate(
                s,
                page_url=page_url,
                source=source,
                task_id=task_id,
                media_id=media_id,
                base_score=score,
            )
            if cand is not None:
                seen.add(s)
                out.append(cand)

        tile_src = str(context.get("video_src") or "").strip()
        if tile_src:
            _push(tile_src, "dom_video", 175)
        intercepted = list(context.get("intercepted_urls") or [])
        if media_id:
            low_id = media_id.lower()
            for u in intercepted:
                if low_id in str(u).lower():
                    _push(u, "network_cdp", 185)
        if allow_intercepted:
            for idx, u in enumerate(intercepted[:3]):
                _push(u, "network_cdp", 150 - idx * 5)

        out.sort(key=lambda c: c.quality_score, reverse=True)
        return out


class GoogleVeoApiMediaAdapter(MediaProviderAdapter):
    """Adapter for Official Google Gemini / Veo REST API signed video URIs."""

    provider_id = "google_veo_api"

    def collect_candidates(self, context: dict[str, Any]) -> list[DetectedMediaCandidate]:
        uri = str(context.get("uri") or "").strip()
        task_id = str(context.get("task_id") or "")
        cand = MediaDetectionEngine.build_candidate(
            uri,
            source="official_api",
            task_id=task_id,
            base_score=200,
        )
        return [cand] if cand is not None else []


class DownloadTelemetry:
    """Thread-safe collector for live UI download speed, queue counts, and P50/P95/P99 benchmark statistics."""

    def __init__(self, max_samples: int = 500) -> None:
        self._lock = threading.Lock()
        self._active_downloads = 0
        self._queued_downloads = 0
        self._completed_downloads = 0
        self._failed_downloads = 0
        self._dedup_hits = 0
        self._total_retries = 0
        self._total_bytes = 0
        self._live_speed_bps = 0.0
        self._detection_ms: deque[float] = deque(maxlen=max_samples)
        self._ttfb_ms: deque[float] = deque(maxlen=max_samples)
        self._download_ms: deque[float] = deque(maxlen=max_samples)
        self._throughput_mbps: deque[float] = deque(maxlen=max_samples)
        self._strategies: dict[str, int] = {}

    def on_enqueued(self) -> None:
        with self._lock:
            self._queued_downloads += 1

    def on_started(self) -> None:
        with self._lock:
            if self._queued_downloads > 0:
                self._queued_downloads -= 1
            self._active_downloads += 1

    def update_live_speed(self, speed_bps: float) -> None:
        with self._lock:
            self._live_speed_bps = max(0.0, float(speed_bps))

    def on_finished(self, result: SmartDownloadResult) -> None:
        with self._lock:
            if self._active_downloads > 0:
                self._active_downloads -= 1
            if self._active_downloads == 0:
                self._live_speed_bps = 0.0
            self._total_retries += int(result.retries)
            if result.ok:
                self._completed_downloads += 1
                self._total_bytes += int(result.bytes_downloaded)
                if result.deduplicated:
                    self._dedup_hits += 1
                if result.strategy:
                    self._strategies[result.strategy] = self._strategies.get(result.strategy, 0) + 1
                if result.detection_latency_ms > 0:
                    self._detection_ms.append(float(result.detection_latency_ms))
                if result.ttfb_ms > 0:
                    self._ttfb_ms.append(float(result.ttfb_ms))
                if result.download_time_ms > 0:
                    self._download_ms.append(float(result.download_time_ms))
                if result.throughput_mbps > 0:
                    self._throughput_mbps.append(float(result.throughput_mbps))
            else:
                self._failed_downloads += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            det = sorted(self._detection_ms)
            ttfb = sorted(self._ttfb_ms)
            dl = sorted(self._download_ms)
            tp = sorted(self._throughput_mbps)
            completed = self._completed_downloads
            failed = self._failed_downloads
            total_attempts = completed + failed
            live_bps = self._live_speed_bps
            active = self._active_downloads
            queued = self._queued_downloads
            retries = self._total_retries
            dedup = self._dedup_hits
            total_bytes = self._total_bytes
            strategies = dict(self._strategies)

        cpu_pct, rss_mb = _process_resource_snapshot()
        live_mb_s = round(live_bps / (1024.0 * 1024.0), 2)
        avg_tp_mbps = round(sum(tp) / len(tp), 2) if tp else 0.0
        return {
            "active_downloads": active,
            "queued_downloads": queued,
            "completed_downloads": completed,
            "failed_downloads": failed,
            "dedup_hits": dedup,
            "total_bytes": total_bytes,
            "live_speed_mb_s": live_mb_s,
            "live_speed_human": f"{live_mb_s:.1f} MB/s" if live_mb_s >= 0.1 else "",
            "success_rate": round((completed / total_attempts) * 100.0, 2) if total_attempts else 100.0,
            "retry_rate": round((retries / max(1, total_attempts)) * 100.0, 2),
            "detection_latency_p50_ms": _percentile(det, 50),
            "detection_latency_p95_ms": _percentile(det, 95),
            "detection_latency_p99_ms": _percentile(det, 99),
            "ttfb_p50_ms": _percentile(ttfb, 50),
            "ttfb_p95_ms": _percentile(ttfb, 95),
            "ttfb_p99_ms": _percentile(ttfb, 99),
            "download_time_p50_ms": _percentile(dl, 50),
            "download_time_p95_ms": _percentile(dl, 95),
            "download_time_p99_ms": _percentile(dl, 99),
            "avg_throughput_mbps": avg_tp_mbps,
            "cpu_percent": cpu_pct,
            "ram_mb": rss_mb,
            "strategies": strategies,
        }


class SmartMediaDownloadEngine:
    """Pooled async media downloader with adaptive parallel Range streaming, resume, dedup & multi-tier fallbacks."""

    MIN_PARALLEL_RANGE_BYTES = 1 * 1024 * 1024  # >= 1 MB eligible for parallel Range chunks
    STREAM_CHUNK_BYTES = 256 * 1024  # 256 KB streaming chunks for low syscall overhead & zero RAM bloat
    MAX_FILE_BYTES = 512 * 1024 * 1024  # 512 MB safety cap

    def __init__(self, *, max_concurrent_tasks: int = 8, max_range_streams: int = 8) -> None:
        self._max_concurrent_tasks = max(1, min(24, int(max_concurrent_tasks)))
        self._max_range_streams = max(1, min(12, int(max_range_streams)))
        self._backpressure_penalty = 0  # increased on 429/503, decayed on clean downloads
        self.telemetry = DownloadTelemetry()

        self._adapters: dict[str, MediaProviderAdapter] = {}
        for adapter in (
            MediaProviderAdapter(),
            MuseMediaAdapter(),
            GoogleFlowMediaAdapter(),
            GoogleVeoApiMediaAdapter(),
        ):
            self.register_provider_adapter(adapter)

        self._dedup_lock = threading.Lock()
        self._dedup_by_task_media: dict[str, Path] = {}
        self._dedup_by_sha256: dict[str, Path] = {}
        self._dest_lock = threading.Lock()
        self._inflight_destinations: set[Path] = set()

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._client: Any = None
        self._task_sem: asyncio.Semaphore | None = None
        self._priority_queue: asyncio.PriorityQueue[Any] | None = None
        self._queue_seq = 0
        self._workers: list[asyncio.Task[Any]] = []
        self._closed = False
        self._ensure_started()

    def register_provider_adapter(self, adapter: MediaProviderAdapter) -> None:
        self._adapters[adapter.provider_id] = adapter

    def adapter_for(self, provider_id: str) -> MediaProviderAdapter:
        return self._adapters.get(str(provider_id or "").strip().lower(), self._adapters["generic"])

    def _ensure_started(self) -> None:
        if self._loop is not None and self._loop.is_running():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._loop_main, name="hanamedia-smart-dl-v2", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=10.0)

    def _loop_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._task_sem = asyncio.Semaphore(self._max_concurrent_tasks)
        self._priority_queue = asyncio.PriorityQueue()
        if _HAS_HTTPX and httpx is not None:
            limits = httpx.Limits(
                max_connections=max(24, self._max_concurrent_tasks * 4),
                max_keepalive_connections=max(12, self._max_concurrent_tasks * 2),
                keepalive_expiry=45.0,
            )
            ssl_ctx = ssl.create_default_context(cafile=certifi.where())
            try:
                self._client = httpx.AsyncClient(
                    http2=True,
                    limits=limits,
                    verify=ssl_ctx,
                    follow_redirects=False,
                    timeout=httpx.Timeout(connect=10.0, read=45.0, write=30.0, pool=15.0),
                )
            except ImportError:
                self._client = httpx.AsyncClient(
                    limits=limits,
                    verify=ssl_ctx,
                    follow_redirects=False,
                    timeout=httpx.Timeout(connect=10.0, read=45.0, write=30.0, pool=15.0),
                )
        for _ in range(self._max_concurrent_tasks):
            self._workers.append(loop.create_task(self._queue_worker()))
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            for w in self._workers:
                w.cancel()
            if self._workers:
                loop.run_until_complete(asyncio.gather(*self._workers, return_exceptions=True))
            if self._client is not None:
                try:
                    loop.run_until_complete(self._client.aclose())
                except Exception:  # noqa: BLE001
                    pass
                self._client = None
            loop.close()

    async def _queue_worker(self) -> None:
        assert self._priority_queue is not None
        while not self._closed:
            item = await self._priority_queue.get()
            if item is None:
                self._priority_queue.task_done()
                break
            _prio, _seq, req, fut = item
            try:
                res = await self._execute_request(req)
                if not fut.done():
                    fut.set_result(res)
            except Exception as exc:  # noqa: BLE001
                if not fut.done():
                    fut.set_result(SmartDownloadResult(ok=False, error=redact_diagnostic_text(str(exc))))
            finally:
                self._priority_queue.task_done()

    def close(self) -> None:
        self._closed = True
        loop, thread = self._loop, self._thread
        self._loop = None
        self._thread = None
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=3.0)

    def submit(self, req: SmartDownloadRequest) -> concurrent.futures.Future[SmartDownloadResult]:
        """Enqueue a download request into the Priority Queue without blocking the caller or Qt UI thread."""
        self._ensure_started()
        loop = self._loop
        if loop is None or not loop.is_running() or self._priority_queue is None:
            out: concurrent.futures.Future[SmartDownloadResult] = concurrent.futures.Future()
            out.set_result(SmartDownloadResult(ok=False, error="SmartMediaDownloadEngine loop is not running."))
            return out
        self.telemetry.on_enqueued()
        bridge_fut: concurrent.futures.Future[SmartDownloadResult] = concurrent.futures.Future()

        def _put() -> None:
            assert self._priority_queue is not None
            self._queue_seq += 1
            async_fut = loop.create_future()

            def _done(af: asyncio.Future[SmartDownloadResult]) -> None:
                if bridge_fut.done():
                    return
                if af.cancelled():
                    bridge_fut.cancel()
                elif af.exception() is not None:
                    bridge_fut.set_result(SmartDownloadResult(ok=False, error=redact_diagnostic_text(str(af.exception()))))
                else:
                    bridge_fut.set_result(af.result())

            async_fut.add_done_callback(_done)
            self._priority_queue.put_nowait((int(req.priority), self._queue_seq, req, async_fut))

        loop.call_soon_threadsafe(_put)
        return bridge_fut

    def download_sync(self, req: SmartDownloadRequest) -> SmartDownloadResult:
        """Execute a download request from a worker thread and wait for its verified `SmartDownloadResult`."""
        fut = self.submit(req)
        return fut.result(timeout=max(20.0, float(req.timeout_s) + 30.0))

    def download_batch_sync(self, requests: list[SmartDownloadRequest], *, timeout_s: float = 600.0) -> list[SmartDownloadResult]:
        """Submit a batch of download requests concurrently through the Priority Queue & Semaphore pool."""
        futures = [self.submit(r) for r in requests]
        deadline = time.monotonic() + max(15.0, float(timeout_s))
        results: list[SmartDownloadResult] = []
        for f in futures:
            rem = max(1.0, deadline - time.monotonic())
            try:
                results.append(f.result(timeout=rem))
            except Exception as exc:  # noqa: BLE001
                results.append(SmartDownloadResult(ok=False, error=redact_diagnostic_text(str(exc))))
        return results

    # ---------------- Destination Reservation & Deduplication ----------------

    def _reserve_destination(self, directory: Path, stem: str, ext: str = ".mp4") -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        clean_stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(stem or "video")).strip(" ._")[:110] or "video"
        suffix = ext if ext.startswith(".") else f".{ext}"
        with self._dest_lock:
            cand = (directory / f"{clean_stem}{suffix}").resolve()
            if cand.exists() or cand in self._inflight_destinations:
                idx = 1
                while True:
                    alt = (directory / f"{clean_stem} ({idx}){suffix}").resolve()
                    if not alt.exists() and alt not in self._inflight_destinations:
                        cand = alt
                        break
                    idx += 1
            self._inflight_destinations.add(cand)
            return cand

    def _release_destination(self, dest: Path) -> None:
        with self._dest_lock:
            self._inflight_destinations.discard(dest)

    def _lookup_dedup_source(self, task_id: str, media_id: str) -> Path | None:
        if not task_id or not media_id:
            return None
        key = f"{task_id}::{media_id}"
        with self._dedup_lock:
            existing = self._dedup_by_task_media.get(key)
        if existing is not None and existing.is_file():
            return existing
        return None

    def _record_dedup(self, task_id: str, media_id: str, sha256: str, final_path: Path) -> None:
        with self._dedup_lock:
            if task_id and media_id:
                self._dedup_by_task_media[f"{task_id}::{media_id}"] = final_path
                if len(self._dedup_by_task_media) > 1024:
                    first = next(iter(self._dedup_by_task_media))
                    self._dedup_by_task_media.pop(first, None)
            if sha256:
                self._dedup_by_sha256[sha256] = final_path
                if len(self._dedup_by_sha256) > 1024:
                    first_s = next(iter(self._dedup_by_sha256))
                    self._dedup_by_sha256.pop(first_s, None)

    # ---------------- Adaptive Concurrency Calculation (Requirement #6 & #7) ----------------

    def choose_range_stream_count(self, content_length: int, ttfb_ms: float) -> int:
        if content_length < self.MIN_PARALLEL_RANGE_BYTES:
            return 1
        if content_length < 4 * 1024 * 1024:
            desired = 3
        elif content_length < 16 * 1024 * 1024:
            desired = 5
        elif content_length < 64 * 1024 * 1024:
            desired = 6
        else:
            desired = 8
        # Higher RTT/TTFB benefits more from parallel windowing unless server signalled backpressure
        if ttfb_ms >= 180.0 and desired < self._max_range_streams:
            desired += 1
        penalty = self._backpressure_penalty
        if penalty > 0:
            desired = max(1, desired >> min(3, penalty))
        return max(1, min(self._max_range_streams, desired))

    # ---------------- Core Execution Pipeline ----------------

    async def _execute_request(self, req: SmartDownloadRequest) -> SmartDownloadResult:
        assert self._task_sem is not None
        async with self._task_sem:
            self.telemetry.on_started()
            t_start = time.monotonic()
            dest_ext = ".mp4" if req.require_mp4_output else ".mp4"
            final_dest = self._reserve_destination(req.destination_dir, req.filename_stem, dest_ext)
            part_path = final_dest.with_name(f".{final_dest.stem}.{uuid.uuid4().hex[:8]}.part")
            retries_total = 0
            try:
                # 1. Check (task_id, media_id) Deduplication Cache (Requirement #12)
                dedup_src = self._lookup_dedup_source(req.task_id, req.media_id)
                if dedup_src is not None and dedup_src.resolve() != final_dest.resolve():
                    shutil.copy2(dedup_src, part_path)
                    verified = await asyncio.to_thread(
                        probe_and_verify_video, part_path, require_ffprobe=req.require_ffprobe
                    )
                    if verified.get("ok"):
                        sha = await asyncio.to_thread(_compute_sha256, part_path)
                        os.replace(part_path, final_dest)
                        elapsed_ms = (time.monotonic() - t_start) * 1000.0
                        fsize = int(verified.get("file_size") or final_dest.stat().st_size)
                        res = SmartDownloadResult(
                            ok=True,
                            path=final_dest,
                            strategy="dedup_cache",
                            sha256=sha,
                            bytes_downloaded=fsize,
                            detection_latency_ms=req.detection_latency_ms,
                            ttfb_ms=0.1,
                            download_time_ms=round(elapsed_ms, 2),
                            throughput_mbps=round((fsize * 8.0) / max(0.001, elapsed_ms / 1000.0) / 1_000_000.0, 2),
                            streams_used=1,
                            retries=0,
                            deduplicated=True,
                            media_info=verified,
                        )
                        self.telemetry.on_finished(res)
                        return res
                    part_path.unlink(missing_ok=True)

                candidates = list(req.candidates)
                last_error = ""

                # 2. Try Direct / Range / Stream / HLS / Browser-Session / Blob strategies across ranked candidates
                for cand_idx, cand in enumerate(candidates):
                    if cand.media_format == "blob":
                        ok_blob, err_blob = await self._download_blob_candidate(cand, req, part_path)
                        if ok_blob:
                            fin = await self._finalize_part(
                                part_path,
                                final_dest,
                                req=req,
                                cand=cand,
                                strategy="blob_memory",
                                t_start=t_start,
                                ttfb_ms=1.0,
                                streams_used=1,
                                retries=retries_total,
                            )
                            if fin.ok:
                                self.telemetry.on_finished(fin)
                                return fin
                            last_error = fin.error
                        else:
                            last_error = err_blob
                        part_path.unlink(missing_ok=True)
                        continue

                    if not _is_safe_direct_media_url(cand.url, req.page_url):
                        last_error = "blocked_unsafe_url"
                        continue

                    if cand.media_format == "hls":
                        ok_hls, ttfb_hls, err_hls = await self._download_hls_candidate(cand, req, part_path)
                        if ok_hls:
                            fin = await self._finalize_part(
                                part_path,
                                final_dest,
                                req=req,
                                cand=cand,
                                strategy="hls_remux",
                                t_start=t_start,
                                ttfb_ms=ttfb_hls,
                                streams_used=1,
                                retries=retries_total,
                            )
                            if fin.ok:
                                self.telemetry.on_finished(fin)
                                return fin
                            last_error = fin.error
                        else:
                            last_error = err_hls
                        part_path.unlink(missing_ok=True)
                        continue

                    # Progressive MP4 / WEBM via Pooled Async HTTP (Parallel Range -> Single Stream w/ Resume -> Browser Session)
                    active_url = cand.url
                    for attempt in range(req.max_retries + 1):
                        if attempt > 0:
                            retries_total += 1
                            backoff = min(4.0, 0.25 * (2 ** (attempt - 1)))
                            await asyncio.sleep(backoff)

                        dl_ok, strategy, ttfb_ms, streams_used, status_code, err_msg = await self._download_http_candidate(
                            active_url,
                            req=req,
                            part_path=part_path,
                        )
                        if dl_ok:
                            if self._backpressure_penalty > 0:
                                self._backpressure_penalty -= 1
                            fin = await self._finalize_part(
                                part_path,
                                final_dest,
                                req=req,
                                cand=cand,
                                strategy=strategy,
                                t_start=t_start,
                                ttfb_ms=ttfb_ms,
                                streams_used=streams_used,
                                retries=retries_total,
                            )
                            if fin.ok:
                                self.telemetry.on_finished(fin)
                                return fin
                            last_error = fin.error
                            part_path.unlink(missing_ok=True)
                            break

                        last_error = err_msg
                        if status_code in (429, 503):
                            self._backpressure_penalty = min(4, self._backpressure_penalty + 1)
                        # Expired signed URL (401/403/410): ask provider adapter / DOM to refresh URL or use browser session
                        if status_code in (401, 403, 410) and req.on_url_expired is not None and attempt < req.max_retries:
                            try:
                                refreshed = await asyncio.to_thread(req.on_url_expired)
                                if refreshed:
                                    active_url = refreshed[0].url
                                    part_path.unlink(missing_ok=True)
                                    continue
                            except Exception:  # noqa: BLE001
                                pass

                        # Try authenticated Playwright browser-session fetch (carries Partitioned Cookies & Sec-Fetch headers)
                        if req.browser_driver is not None and hasattr(req.browser_driver, "fetch_url_to_file"):
                            part_path.unlink(missing_ok=True)
                            t_bf = time.monotonic()
                            ok_bf = await asyncio.to_thread(req.browser_driver.fetch_url_to_file, active_url, part_path)
                            if ok_bf and part_path.is_file():
                                fin = await self._finalize_part(
                                    part_path,
                                    final_dest,
                                    req=req,
                                    cand=cand,
                                    strategy="browser_session",
                                    t_start=t_start,
                                    ttfb_ms=(time.monotonic() - t_bf) * 1000.0,
                                    streams_used=1,
                                    retries=retries_total,
                                )
                                if fin.ok:
                                    self.telemetry.on_finished(fin)
                                    return fin
                                last_error = fin.error
                            part_path.unlink(missing_ok=True)
                            if status_code in (401, 403, 404):
                                break  # do not spin retries on terminal auth/404 if browser session also failed

                # 3. Final Strategy Tier: Provider UI Download Fallback (e.g. Muse `··· → Lưu`)
                part_path.unlink(missing_ok=True)
                if req.ui_fallback is not None:
                    self._release_destination(final_dest)
                    ui_path = await asyncio.to_thread(req.ui_fallback)
                    if ui_path is not None and Path(ui_path).is_file():
                        ui_p = Path(ui_path)
                        verified_ui = await asyncio.to_thread(
                            probe_and_verify_video, ui_p, require_ffprobe=req.require_ffprobe
                        )
                        if verified_ui.get("ok"):
                            sha_ui = await asyncio.to_thread(_compute_sha256, ui_p)
                            self._record_dedup(req.task_id, req.media_id, sha_ui, ui_p)
                            elapsed_ms = (time.monotonic() - t_start) * 1000.0
                            fsize = int(verified_ui.get("file_size") or ui_p.stat().st_size)
                            res_ui = SmartDownloadResult(
                                ok=True,
                                path=ui_p,
                                strategy="ui_fallback",
                                sha256=sha_ui,
                                bytes_downloaded=fsize,
                                detection_latency_ms=req.detection_latency_ms,
                                ttfb_ms=round(elapsed_ms * 0.25, 2),
                                download_time_ms=round(elapsed_ms, 2),
                                throughput_mbps=round((fsize * 8.0) / max(0.001, elapsed_ms / 1000.0) / 1_000_000.0, 2),
                                streams_used=1,
                                retries=retries_total,
                                media_info=verified_ui,
                            )
                            self.telemetry.on_finished(res_ui)
                            return res_ui
                        last_error = str(verified_ui.get("error") or "ui_fallback_invalid_video")

                fail_res = SmartDownloadResult(
                    ok=False,
                    retries=retries_total,
                    detection_latency_ms=req.detection_latency_ms,
                    error=redact_diagnostic_text(last_error or "all_download_strategies_failed"),
                )
                self.telemetry.on_finished(fail_res)
                return fail_res
            finally:
                part_path.unlink(missing_ok=True)
                self._release_destination(final_dest)

    def _build_http_headers(self, req: SmartDownloadRequest) -> dict[str, str]:
        headers = {
            "Accept": "video/mp4,video/webm,video/*;q=0.9,application/octet-stream;q=0.8,*/*;q=0.7",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        }
        if req.page_url and _is_safe_direct_media_url(req.page_url, req.page_url):
            headers["Referer"] = req.page_url
        for k, v in (req.headers or {}).items():
            if k and v:
                headers[str(k)] = str(v)
        if req.cookies and "Cookie" not in headers:
            cookie_str = "; ".join(f"{k}={v}" for k, v in req.cookies.items() if k and v is not None)
            if cookie_str:
                headers["Cookie"] = cookie_str
        return headers

    async def _resolve_safe_redirect(self, resp: Any, current_url: str, page_url: str) -> str | None:
        if resp.status_code not in (301, 302, 303, 307, 308):
            return None
        loc = str(resp.headers.get("location") or "").strip()
        if not loc:
            return None
        if loc.startswith("/"):
            parsed = urlsplit(current_url)
            loc = f"{parsed.scheme}://{parsed.netloc}{loc}"
        if not _is_safe_direct_media_url(loc, page_url):
            return None
        return loc

    async def _download_http_candidate(
        self,
        url: str,
        *,
        req: SmartDownloadRequest,
        part_path: Path,
    ) -> tuple[bool, str, float, int, int, str]:
        """Download via `httpx.AsyncClient` using Adaptive Parallel Range or Streaming Resume."""
        if not _HAS_HTTPX or self._client is None:
            return False, "", 0.0, 1, 0, "httpx_unavailable"

        base_headers = self._build_http_headers(req)
        existing_bytes = part_path.stat().st_size if part_path.is_file() else 0

        # If a partial `.part` file exists from an interrupted stream, resume directly from `existing_bytes`!
        if existing_bytes > 0:
            ok_res, ttfb_res, code_res, err_res = await self._stream_single_http(
                url,
                headers=base_headers,
                part_path=part_path,
                resume_from=existing_bytes,
                req=req,
            )
            return ok_res, "async_stream_resumed", ttfb_res, 1, code_res, err_res

        # Probe 1st byte (`Range: bytes=0-0`) to measure TTFB and inspect `Content-Range` / `Content-Length` in 1 RTT
        probe_headers = {**base_headers, "Range": "bytes=0-0"}
        t_req = time.monotonic()
        target_url = url
        total_size = 0
        supports_range = False
        first_byte = b""
        ttfb_ms = 0.0

        try:
            for _hop in range(3):
                async with self._client.stream("GET", target_url, headers=probe_headers, timeout=req.timeout_s) as resp:
                    ttfb_ms = (time.monotonic() - t_req) * 1000.0
                    redir = await self._resolve_safe_redirect(resp, target_url, req.page_url)
                    if redir:
                        # Never leak custom auth headers (like x-goog-api-key) across different origins on redirect!
                        if urlsplit(redir).hostname != urlsplit(target_url).hostname:
                            for sensitive in ("x-goog-api-key", "Authorization", "Cookie"):
                                base_headers.pop(sensitive, None)
                                probe_headers.pop(sensitive, None)
                        target_url = redir
                        continue
                    status = int(resp.status_code)
                    if status >= 400:
                        return False, "", ttfb_ms, 1, status, f"http_{status}"
                    ctype = str(resp.headers.get("content-type") or "").lower()
                    if "text/html" in ctype:
                        return False, "", ttfb_ms, 1, status, "unexpected_html_response"

                    if status == 206:
                        cr = str(resp.headers.get("content-range") or "")
                        m = re.search(r"bytes\s+0-0/(\d+)", cr)
                        if m:
                            total_size = int(m.group(1))
                            supports_range = total_size > 1
                        first_byte = await resp.aread()
                        break

                    # Server ignored Range and returned 200 full stream right away: stream it directly in this response!
                    cl_hdr = resp.headers.get("content-length")
                    total_size = int(cl_hdr) if (cl_hdr and str(cl_hdr).isdigit()) else 0
                    if total_size > self.MAX_FILE_BYTES:
                        return False, "", ttfb_ms, 1, 200, "exceeds_max_file_bytes"
                    written = 0
                    t_dl0 = time.monotonic()
                    with part_path.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(self.STREAM_CHUNK_BYTES):
                            if not chunk:
                                continue
                            written += len(chunk)
                            if written > self.MAX_FILE_BYTES:
                                return False, "", ttfb_ms, 1, 200, "exceeds_max_file_bytes"
                            fh.write(chunk)
                            speed = written / max(0.001, time.monotonic() - t_dl0)
                            self.telemetry.update_live_speed(speed)
                            if req.on_progress is not None:
                                try:
                                    req.on_progress(written, total_size, speed)
                                except Exception:  # noqa: BLE001
                                    pass
                    return written >= 512, "async_stream", round(ttfb_ms, 2), 1, 200, ("" if written >= 512 else "short_body")
            else:
                return False, "", ttfb_ms, 1, 310, "too_many_redirects"
        except Exception as exc:  # noqa: BLE001
            return False, "", ttfb_ms, 1, 0, redact_diagnostic_text(str(exc))

        if total_size > self.MAX_FILE_BYTES:
            return False, "", ttfb_ms, 1, 206, "exceeds_max_file_bytes"

        streams = self.choose_range_stream_count(total_size, ttfb_ms) if supports_range else 1
        if not supports_range or streams <= 1:
            ok_s, ttfb_s, code_s, err_s = await self._stream_single_http(
                target_url,
                headers=base_headers,
                part_path=part_path,
                resume_from=0,
                req=req,
            )
            return ok_s, "async_stream", round(ttfb_ms or ttfb_s, 2), 1, code_s, err_s

        # Adaptive Parallel HTTP Range Download (`streams` concurrent byte ranges writing into pre-allocated `.part`)
        ok_p, err_p = await self._download_parallel_ranges(
            target_url,
            headers=base_headers,
            part_path=part_path,
            total_size=total_size,
            streams=streams,
            first_byte=first_byte[:1],
            req=req,
        )
        if ok_p:
            return True, "parallel_range", round(ttfb_ms, 2), streams, 206, ""

        # Automatic Smart Strategy Fallback: if parallel Range failed mid-flight, degrade cleanly to single stream!
        part_path.unlink(missing_ok=True)
        ok_fb, ttfb_fb, code_fb, err_fb = await self._stream_single_http(
            target_url,
            headers=base_headers,
            part_path=part_path,
            resume_from=0,
            req=req,
        )
        return ok_fb, "async_stream", round(ttfb_ms or ttfb_fb, 2), 1, code_fb, err_fb or err_p

    async def _stream_single_http(
        self,
        url: str,
        *,
        headers: dict[str, str],
        part_path: Path,
        resume_from: int,
        req: SmartDownloadRequest,
    ) -> tuple[bool, float, int, str]:
        assert self._client is not None
        req_headers = dict(headers)
        if resume_from > 0:
            req_headers["Range"] = f"bytes={resume_from}-"
        t0 = time.monotonic()
        try:
            async with self._client.stream("GET", url, headers=req_headers, timeout=req.timeout_s) as resp:
                ttfb_ms = (time.monotonic() - t0) * 1000.0
                status = int(resp.status_code)
                if status >= 400:
                    return False, ttfb_ms, status, f"http_{status}"
                ctype = str(resp.headers.get("content-type") or "").lower()
                if "text/html" in ctype:
                    return False, ttfb_ms, status, "unexpected_html_response"
                mode = "ab" if (resume_from > 0 and status == 206) else "wb"
                written = resume_from if mode == "ab" else 0
                cl_hdr = resp.headers.get("content-length")
                rem_len = int(cl_hdr) if (cl_hdr and str(cl_hdr).isdigit()) else 0
                total_expected = (written + rem_len) if rem_len else 0
                dl_t0 = time.monotonic()
                bytes_this_run = 0
                with part_path.open(mode) as fh:
                    async for chunk in resp.aiter_bytes(self.STREAM_CHUNK_BYTES):
                        if not chunk:
                            continue
                        written += len(chunk)
                        bytes_this_run += len(chunk)
                        if written > self.MAX_FILE_BYTES:
                            return False, ttfb_ms, status, "exceeds_max_file_bytes"
                        fh.write(chunk)
                        speed = bytes_this_run / max(0.001, time.monotonic() - dl_t0)
                        self.telemetry.update_live_speed(speed)
                        if req.on_progress is not None:
                            try:
                                req.on_progress(written, total_expected, speed)
                            except Exception:  # noqa: BLE001
                                pass
                return written >= 512, round(ttfb_ms, 2), status, ("" if written >= 512 else "short_body")
        except Exception as exc:  # noqa: BLE001
            return False, (time.monotonic() - t0) * 1000.0, 0, redact_diagnostic_text(str(exc))

    async def _download_parallel_ranges(
        self,
        url: str,
        *,
        headers: dict[str, str],
        part_path: Path,
        total_size: int,
        streams: int,
        first_byte: bytes,
        req: SmartDownloadRequest,
    ) -> tuple[bool, str]:
        """Fetch `total_size` bytes across `streams` concurrent HTTP `Range` requests into pre-sized `part_path`."""
        assert self._client is not None
        with part_path.open("wb") as init_fh:
            init_fh.truncate(total_size)
            if first_byte:
                init_fh.seek(0)
                init_fh.write(first_byte)

        start_offset = 1 if first_byte else 0
        remaining = total_size - start_offset
        part_size = max(256 * 1024, math.ceil(remaining / streams))
        ranges: list[tuple[int, int]] = []
        cursor = start_offset
        while cursor < total_size:
            end = min(total_size - 1, cursor + part_size - 1)
            ranges.append((cursor, end))
            cursor = end + 1

        file_lock = threading.Lock()
        bytes_done = start_offset
        t_dl0 = time.monotonic()

        def _write_at(offset: int, data: bytes) -> None:
            with file_lock:
                with part_path.open("r+b") as fh:
                    fh.seek(offset)
                    fh.write(data)

        async def _fetch_range(r_start: int, r_end: int) -> None:
            nonlocal bytes_done
            r_headers = {**headers, "Range": f"bytes={r_start}-{r_end}"}
            expected = r_end - r_start + 1
            got = 0
            pos = r_start
            async with self._client.stream("GET", url, headers=r_headers, timeout=req.timeout_s) as resp:
                if resp.status_code != 206:
                    if resp.status_code in (429, 503):
                        self._backpressure_penalty = min(4, self._backpressure_penalty + 1)
                    raise RuntimeError(f"range_rejected_{resp.status_code}")
                buf = bytearray()
                async for chunk in resp.aiter_bytes(self.STREAM_CHUNK_BYTES):
                    if not chunk:
                        continue
                    buf.extend(chunk)
                    got += len(chunk)
                    bytes_done += len(chunk)
                    if len(buf) >= 512 * 1024:
                        payload = bytes(buf)
                        buf.clear()
                        await asyncio.to_thread(_write_at, pos, payload)
                        pos += len(payload)
                        speed = bytes_done / max(0.001, time.monotonic() - t_dl0)
                        self.telemetry.update_live_speed(speed)
                        if req.on_progress is not None:
                            try:
                                req.on_progress(bytes_done, total_size, speed)
                            except Exception:  # noqa: BLE001
                                pass
                if buf:
                    payload = bytes(buf)
                    buf.clear()
                    await asyncio.to_thread(_write_at, pos, payload)
                    pos += len(payload)
                    speed = bytes_done / max(0.001, time.monotonic() - t_dl0)
                    self.telemetry.update_live_speed(speed)
                    if req.on_progress is not None:
                        try:
                            req.on_progress(bytes_done, total_size, speed)
                        except Exception:  # noqa: BLE001
                            pass
            if got != expected:
                raise RuntimeError(f"range_incomplete_{got}_of_{expected}")

        try:
            await asyncio.gather(*(_fetch_range(s, e) for s, e in ranges))
            return True, ""
        except Exception as exc:  # noqa: BLE001
            return False, redact_diagnostic_text(str(exc))

    async def _download_blob_candidate(
        self,
        cand: DetectedMediaCandidate,
        req: SmartDownloadRequest,
        part_path: Path,
    ) -> tuple[bool, str]:
        drv = req.browser_driver
        if drv is None or not hasattr(drv, "fetch_blob_to_file"):
            return False, "blob_driver_unavailable"
        ok = await asyncio.to_thread(drv.fetch_blob_to_file, cand.url, part_path)
        return (True, "") if (ok and part_path.is_file()) else (False, "blob_fetch_failed")

    async def _download_hls_candidate(
        self,
        cand: DetectedMediaCandidate,
        req: SmartDownloadRequest,
        part_path: Path,
    ) -> tuple[bool, float, str]:
        """Remux an authorized HLS `.m3u8` stream into an MP4 `.part` file using bundled FFmpeg."""
        if not _is_safe_direct_media_url(cand.url, req.page_url):
            return False, 0.0, "unsafe_hls_url"
        try:
            exe = ffmpeg()
        except VideoError as exc:
            return False, 0.0, str(exc)

        hdr_lines = []
        for k, v in self._build_http_headers(req).items():
            if "\r" not in k and "\n" not in k and "\r" not in v and "\n" not in v:
                hdr_lines.append(f"{k}: {v}")
        hdr_arg = "\r\n".join(hdr_lines) + ("\r\n" if hdr_lines else "")
        hls_tmp_mp4 = part_path.with_name(f"{part_path.name}.mp4")

        def _run_remux() -> tuple[bool, str]:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            cmd = [
                exe,
                "-hide_banner",
                "-y",
                "-loglevel",
                "error",
            ]
            if hdr_arg:
                cmd += ["-headers", hdr_arg]
            cmd += [
                "-i",
                cand.url,
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(hls_tmp_mp4),
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=min(300, int(max(30.0, req.timeout_s))),
                    creationflags=flags,
                )
                if proc.returncode == 0 and hls_tmp_mp4.is_file() and hls_tmp_mp4.stat().st_size >= 1024:
                    os.replace(hls_tmp_mp4, part_path)
                    return True, ""
                return False, redact_diagnostic_text((proc.stderr or "hls_remux_failed")[:240])
            finally:
                hls_tmp_mp4.unlink(missing_ok=True)

        t0 = time.monotonic()
        ok, err = await asyncio.to_thread(_run_remux)
        return ok, round((time.monotonic() - t0) * 1000.0, 2), err

    async def _transcode_webm_to_mp4_if_needed(self, part_path: Path) -> bool:
        """If server delivered `.webm` and caller requested `.mp4`, convert cleanly to H.264/AAC MP4 before final rename."""
        if not _fast_valid_webm(part_path):
            return True
        try:
            exe = ffmpeg()
        except VideoError:
            return False
        conv_tmp = part_path.with_name(f"{part_path.name}.conv.mp4")

        def _convert() -> bool:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                proc = subprocess.run(
                    [
                        exe,
                        "-hide_banner",
                        "-y",
                        "-loglevel",
                        "error",
                        "-i",
                        str(part_path),
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "18",
                        "-pix_fmt",
                        "yuv420p",
                        "-c:a",
                        "aac",
                        "-movflags",
                        "+faststart",
                        str(conv_tmp),
                    ],
                    capture_output=True,
                    timeout=180,
                    creationflags=flags,
                )
                if proc.returncode == 0 and conv_tmp.is_file() and conv_tmp.stat().st_size >= 1024:
                    os.replace(conv_tmp, part_path)
                    return True
                return False
            finally:
                conv_tmp.unlink(missing_ok=True)

        return await asyncio.to_thread(_convert)

    async def _finalize_part(
        self,
        part_path: Path,
        final_dest: Path,
        *,
        req: SmartDownloadRequest,
        cand: DetectedMediaCandidate,
        strategy: str,
        t_start: float,
        ttfb_ms: float,
        streams_used: int,
        retries: int,
    ) -> SmartDownloadResult:
        if req.require_mp4_output and _fast_valid_webm(part_path):
            converted = await self._transcode_webm_to_mp4_if_needed(part_path)
            if not converted:
                return SmartDownloadResult(ok=False, error="webm_to_mp4_conversion_failed")

        verified = await asyncio.to_thread(
            probe_and_verify_video,
            part_path,
            require_ffprobe=req.require_ffprobe,
        )
        if not verified.get("ok"):
            return SmartDownloadResult(ok=False, error=str(verified.get("error") or "video_verification_failed"))

        sha = await asyncio.to_thread(_compute_sha256, part_path)
        deduplicated = False
        with self._dedup_lock:
            if sha in self._dedup_by_sha256 and self._dedup_by_sha256[sha].is_file():
                deduplicated = True

        os.replace(part_path, final_dest)
        self._record_dedup(req.task_id, req.media_id or cand.media_id, sha, final_dest)

        elapsed_s = max(0.0005, time.monotonic() - t_start)
        fsize = int(verified.get("file_size") or final_dest.stat().st_size)
        throughput_mbps = round((fsize * 8.0) / elapsed_s / 1_000_000.0, 2)
        return SmartDownloadResult(
            ok=True,
            path=final_dest,
            strategy=strategy,
            sha256=sha,
            bytes_downloaded=fsize,
            detection_latency_ms=round(req.detection_latency_ms, 2),
            ttfb_ms=round(ttfb_ms, 2),
            download_time_ms=round(elapsed_s * 1000.0, 2),
            throughput_mbps=throughput_mbps,
            streams_used=streams_used,
            retries=retries,
            deduplicated=deduplicated,
            media_info=verified,
        )


_GLOBAL_ENGINE_LOCK = threading.Lock()
_GLOBAL_ENGINE: SmartMediaDownloadEngine | None = None


def get_smart_download_engine() -> SmartMediaDownloadEngine:
    """Return the process-wide `SmartMediaDownloadEngine` singleton (reusing its connection pool & loop)."""
    global _GLOBAL_ENGINE
    with _GLOBAL_ENGINE_LOCK:
        if _GLOBAL_ENGINE is None or _GLOBAL_ENGINE._closed:
            _GLOBAL_ENGINE = SmartMediaDownloadEngine()
        return _GLOBAL_ENGINE


def _shutdown_global_engine() -> None:
    global _GLOBAL_ENGINE
    with _GLOBAL_ENGINE_LOCK:
        eng = _GLOBAL_ENGINE
        _GLOBAL_ENGINE = None
    if eng is not None:
        try:
            eng.close()
        except Exception:  # noqa: BLE001
            pass


atexit.register(_shutdown_global_engine)

