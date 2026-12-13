"""Media Validation Engine for Downloaded & Generated AI Outputs (Section XIX).

Guarantees:
1. Rejects 0-byte files, `.part`/`.crdownload`/`.tmp` partial downloads, and HTML/JSON error pages saved with `.mp4`/`.png` extensions.
2. Video validation via `imageio-ffmpeg` (`runner/video_tools.ffmpeg()`):
   - Container, video codec, audio codec, width, height, computed aspect ratio, actual duration vs requested duration,
     FPS, video stream count, audio stream presence, SHA-256, and a real 1-frame decode test (`-frames:v 1 -f null -`).
3. Image validation via Pillow (`Image.open().verify()` + full pixel `.load()`):
   - Format, color mode, width, height, computed aspect ratio, file size, SHA-256.
4. NEVER auto-upscales or stretches low-resolution outputs to pretend a higher resolution succeeded.
"""
from __future__ import annotations

import hashlib
import math
import re
import time
import uuid
from pathlib import Path
from typing import Any

from ..video_tools import VideoError, ffmpeg
from ..video_tools import run as run_ffmpeg

PARTIAL_SUFFIXES = frozenset({".part", ".crdownload", ".tmp", ".download"})
HTML_ERROR_SIGNATURES = (b"<!doctype html", b"<html", b"<?xml", b'{"error":')


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def format_aspect_ratio(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return ""
    g = math.gcd(width, height)
    w, h = width // g, height // g
    # Map common near-standard aspect ratios (e.g. 854x480 -> 16:9)
    ratio = width / height
    for std_w, std_h in ((16, 9), (9, 16), (1, 1), (4, 3), (3, 4), (21, 9)):
        if abs(ratio - (std_w / std_h)) <= 0.03:
            return f"{std_w}:{std_h}"
    return f"{w}:{h}"


def _looks_like_error_payload(head: bytes) -> bool:
    stripped = head.lstrip()[:64].lower()
    return any(stripped.startswith(sig) for sig in HTML_ERROR_SIGNATURES)


class MediaValidator:
    """Validates video and image files and persists verified metadata to SQLite `automation_media_metadata`."""

    def __init__(self, store=None):
        self.store = store

    def validate_image(
        self,
        file_path: str | Path,
        *,
        min_width: int = 16,
        min_height: int = 16,
        job_id: str = "",
        output_id: str = "",
    ) -> dict[str, Any]:
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            return {"ok": False, "error_code": "FILE_MISSING", "error": f"Không tìm thấy file ảnh: {path.name}"}
        if path.suffix.lower() in PARTIAL_SUFFIXES:
            return {"ok": False, "error_code": "PARTIAL_FILE", "error": f"File ảnh chưa tải xong ({path.suffix})."}
        size = path.stat().st_size
        if size <= 0:
            return {"ok": False, "error_code": "EMPTY_FILE", "error": "File ảnh rỗng (0 byte)."}

        with open(path, "rb") as fh:
            head = fh.read(256)
        if _looks_like_error_payload(head):
            return {"ok": False, "error_code": "HTML_ERROR_PAGE", "error": "File tải về là trang lỗi HTML/JSON, không phải ảnh."}

        try:
            from PIL import Image

            with Image.open(path) as img_verify:
                img_verify.verify()
            with Image.open(path) as img:
                img.load()
                width, height = int(img.width), int(img.height)
                fmt = str(img.format or "").upper()
                color_mode = str(img.mode or "")
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error_code": "CORRUPT_IMAGE", "error": f"Ảnh bị hỏng hoặc không giải mã được: {exc}"}

        if width < min_width or height < min_height:
            return {
                "ok": False,
                "error_code": "DIMENSIONS_TOO_SMALL",
                "error": f"Kích thước ảnh {width}x{height} nhỏ hơn mức tối thiểu {min_width}x{min_height}.",
            }

        sha = compute_sha256(path)
        aspect = format_aspect_ratio(width, height)
        meta = {
            "ok": True,
            "media_type": "image",
            "container": fmt.lower(),
            "format": fmt,
            "color_mode": color_mode,
            "width": width,
            "height": height,
            "aspect_ratio": aspect,
            "file_size": size,
            "sha256": sha,
            "decode_ok": True,
        }
        if self.store is not None:
            self._persist_metadata(job_id=job_id, output_id=output_id, meta=meta)
        return meta

    def validate_video(
        self,
        file_path: str | Path,
        *,
        requested_duration: float = 0.0,
        duration_tolerance_s: float = 2.0,
        strict_duration: bool = False,
        job_id: str = "",
        output_id: str = "",
    ) -> dict[str, Any]:
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            return {"ok": False, "error_code": "FILE_MISSING", "error": f"Không tìm thấy file video: {path.name}"}
        if path.suffix.lower() in PARTIAL_SUFFIXES:
            return {"ok": False, "error_code": "PARTIAL_FILE", "error": f"File video đang tải dở ({path.suffix})."}
        size = path.stat().st_size
        if size < 256:
            return {"ok": False, "error_code": "EMPTY_FILE", "error": f"File video quá nhỏ hoặc rỗng ({size} bytes)."}

        with open(path, "rb") as fh:
            head = fh.read(256)
        if _looks_like_error_payload(head):
            return {"ok": False, "error_code": "HTML_ERROR_PAGE", "error": "File tải về là trang lỗi HTML/JSON, không phải video."}

        try:
            exe = ffmpeg()
        except VideoError as exc:
            return {"ok": False, "error_code": "FFMPEG_MISSING", "error": str(exc)}

        # 1. Inspect container, streams, codecs, dimensions, FPS, duration
        probe_proc = run_ffmpeg([exe, "-hide_banner", "-i", str(path)], 45)
        stderr = probe_proc.stderr or ""

        container_m = re.search(r"Input #0,\s*([a-zA-Z0-9_,]+),\s*from", stderr)
        container = container_m.group(1) if container_m else path.suffix.lstrip(".").lower()

        v_stream = re.search(
            r"Stream #\S+:\s*Video:\s*([a-zA-Z0-9_]+).*?,\s*(\d{2,5})x(\d{2,5})(?:.*?,\s*(\d+(?:\.\d+)?)\s*fps)?",
            stderr,
        )
        if not v_stream:
            return {"ok": False, "error_code": "NO_VIDEO_STREAM", "error": "File không chứa luồng video hợp lệ."}

        video_codec = v_stream.group(1).lower()
        width = int(v_stream.group(2))
        height = int(v_stream.group(3))
        fps = float(v_stream.group(4)) if v_stream.group(4) else 0.0

        a_stream = re.search(r"Stream #\S+:\s*Audio:\s*([a-zA-Z0-9_]+)", stderr)
        has_audio = bool(a_stream)
        audio_codec = a_stream.group(1).lower() if a_stream else ""

        dur_m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
        duration = (
            int(dur_m.group(1)) * 3600 + int(dur_m.group(2)) * 60 + float(dur_m.group(3))
            if dur_m
            else 0.0
        )
        if duration <= 0.05:
            return {"ok": False, "error_code": "ZERO_DURATION", "error": "Video có thời lượng bằng 0 giây."}

        # 2. Decode at least 1 real video frame to detect truncated / corrupt NAL units
        decode_proc = run_ffmpeg([exe, "-v", "error", "-i", str(path), "-frames:v", "1", "-f", "null", "-"], 45)
        if decode_proc.returncode != 0:
            err_line = (decode_proc.stderr or "").strip().splitlines()
            return {
                "ok": False,
                "error_code": "DECODE_FAILED",
                "error": f"Giải mã khung hình video thất bại: {(err_line[0] if err_line else 'corrupt stream')[:200]}",
            }

        duration_match = True
        duration_warning = ""
        if requested_duration > 0:
            diff = abs(duration - float(requested_duration))
            if diff > duration_tolerance_s:
                duration_match = False
                duration_warning = (
                    f"Thời lượng thực tế ({duration:.2f}s) lệch so với yêu cầu ({requested_duration:.2f}s)."
                )
                if strict_duration:
                    return {
                        "ok": False,
                        "error_code": "DURATION_MISMATCH",
                        "actual_duration": round(duration, 3),
                        "requested_duration": float(requested_duration),
                        "error": duration_warning,
                    }

        sha = compute_sha256(path)
        meta = {
            "ok": True,
            "media_type": "video",
            "container": container,
            "video_codec": video_codec,
            "audio_codec": audio_codec,
            "width": width,
            "height": height,
            "aspect_ratio": format_aspect_ratio(width, height),
            "duration": round(duration, 3),
            "requested_duration": float(requested_duration or 0.0),
            "duration_match": duration_match,
            "duration_warning": duration_warning,
            "fps": round(fps, 3),
            "has_video": True,
            "has_audio": has_audio,
            "file_size": size,
            "sha256": sha,
            "decode_ok": True,
        }
        if self.store is not None:
            self._persist_metadata(job_id=job_id, output_id=output_id, meta=meta)
        return meta

    def validate(self, file_path: str | Path, *, media_type: str = "auto", **kwargs: Any) -> dict[str, Any]:
        path = Path(file_path)
        mtype = media_type.lower()
        if mtype == "auto":
            if path.suffix.lower() in (".mp4", ".webm", ".mov", ".mkv"):
                mtype = "video"
            else:
                mtype = "image"
        if mtype == "video":
            return self.validate_video(path, **kwargs)
        return self.validate_image(path, **kwargs)

    def _persist_metadata(self, *, job_id: str, output_id: str, meta: dict[str, Any]) -> str:
        meta_id = "mm_" + uuid.uuid4().hex[:14]
        with self.store.connect() as db:
            db.execute(
                """INSERT INTO automation_media_metadata
                   (metadata_id, output_id, job_id, media_type, container, video_codec, audio_codec,
                    color_mode, width, height, aspect_ratio, duration_sec, requested_duration_sec,
                    fps, has_video, has_audio, file_size, sha256, decode_ok, validation_error, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    meta_id,
                    output_id,
                    job_id,
                    meta.get("media_type", ""),
                    meta.get("container", ""),
                    meta.get("video_codec", ""),
                    meta.get("audio_codec", ""),
                    meta.get("color_mode", ""),
                    int(meta.get("width") or 0),
                    int(meta.get("height") or 0),
                    meta.get("aspect_ratio", ""),
                    float(meta.get("duration") or 0.0),
                    float(meta.get("requested_duration") or 0.0),
                    float(meta.get("fps") or 0.0),
                    1 if meta.get("has_video", meta.get("media_type") == "video") else 0,
                    1 if meta.get("has_audio") else 0,
                    int(meta.get("file_size") or 0),
                    meta.get("sha256", ""),
                    1 if meta.get("decode_ok") else 0,
                    meta.get("duration_warning", ""),
                    time.time(),
                ),
            )
        return meta_id
