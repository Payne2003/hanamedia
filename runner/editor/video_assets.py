"""Video Asset Analysis Engine — FFmpeg Metadata, Shot Boundary Detection, Keyframe Hashing & Catalog.

Analyzes an entire video folder:
- Filename, Duration, Resolution, FPS, Aspect Ratio, Codec, Audio Streams, Corrupted File detection.
- Shot Boundaries via FFmpeg scene-change filter (`select='gt(scene,0.30)'`).
- Frame sampling + perceptual dHash via PIL for real Duplicate Clip detection & visual quality metrics
  (brightness, black-frame ratio, sharpness estimate).
- Builds searchable Video Asset Catalog supporting out-of-order filenames and reporting analysis capability honestly.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageStat

from .. import video_tools
from .inputs import VIDEO_EXTS, scan_media_folder


def _fingerprint(path: Path) -> str:
    st = path.stat()
    h = hashlib.sha256(f"{path.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode("utf-8"))
    with path.open("rb") as fh:
        h.update(fh.read(65536))
    return h.hexdigest()[:24]


def _aspect_label(w: int, h: int) -> str:
    if w <= 0 or h <= 0:
        return "unknown"
    ratio = w / h
    for label, target in (("16:9", 16 / 9), ("9:16", 9 / 16), ("1:1", 1.0), ("21:9", 21 / 9), ("4:3", 4 / 3), ("3:4", 3 / 4)):
        if abs(ratio - target) < 0.06:
            return label
    g = math.gcd(w, h)
    return f"{w // g}:{h // g}"


def _probe_video_full(path: Path) -> dict[str, Any]:
    """Read full stream metadata using bundled FFmpeg -i output."""
    exe = video_tools.ffmpeg()
    res = video_tools.run([exe, "-hide_banner", "-i", str(path)], timeout=45)
    err = res.stderr or ""
    v_match = re.search(r"Stream #\S+.*?Video:\s*([a-zA-Z0-9_]+).*?,\s*(\d{2,5})x(\d{2,5})(?:[^,\n]*)", err)
    if not v_match:
        return {"corrupted": True, "error": "No readable video stream found."}
    codec = v_match.group(1)
    width, height = int(v_match.group(2)), int(v_match.group(3))
    fps_m = re.search(r"(\d+(?:\.\d+)?)\s*fps", err)
    fps = round(float(fps_m.group(1)), 3) if fps_m else 0.0
    dur_m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    duration = int(dur_m[1]) * 3600 + int(dur_m[2]) * 60 + float(dur_m[3]) if dur_m else 0.0
    audio_streams = len(re.findall(r"Stream #\S+.*?Audio:", err))
    return {
        "corrupted": duration <= 0.05 or width <= 0 or height <= 0,
        "error": "" if duration > 0.05 else "Zero/invalid video duration.",
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": fps,
        "aspect_ratio": _aspect_label(width, height),
        "codec": codec,
        "audio_streams": audio_streams,
        "has_audio": audio_streams > 0,
    }


def _sample_keyframe_metrics(path: Path, duration: float) -> dict[str, Any]:
    """Extract midpoint keyframe via FFmpeg pipe into PIL for perceptual hash + brightness/contrast quality."""
    exe = video_tools.ffmpeg()
    seek = max(0.0, min(duration * 0.5, max(0.0, duration - 0.1)))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        [exe, "-hide_banner", "-v", "error", "-ss", f"{seek:.3f}", "-i", str(path), "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
        capture_output=True,
        timeout=30,
        creationflags=flags,
    )
    if proc.returncode != 0 or not proc.stdout:
        return {"dhash": "", "brightness": 0.0, "contrast": 0.0, "visual_quality": 0.3, "black_frame": True}
    try:
        img = Image.open(io.BytesIO(proc.stdout)).convert("L")
        stat = ImageStat.Stat(img)
        brightness = round(stat.mean[0] / 255.0, 3)
        contrast = round(stat.stddev[0] / 128.0, 3)
        # 8x8 dHash (64-bit perceptual hash for duplicate clip detection)
        small = img.resize((9, 8), Image.Resampling.BILINEAR)
        px = list(small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata())
        bits = []
        for row in range(8):
            for col in range(8):
                bits.append("1" if px[row * 9 + col] > px[row * 9 + col + 1] else "0")
        dhash = f"{int(''.join(bits), 2):016x}"
        black = brightness < 0.04 and contrast < 0.05
        quality = 0.2 if black else round(min(1.0, 0.55 + 0.3 * min(1.0, contrast) + 0.15 * (1.0 - abs(brightness - 0.48))), 3)
        return {"dhash": dhash, "brightness": brightness, "contrast": contrast, "visual_quality": quality, "black_frame": black}
    except Exception:
        return {"dhash": "", "brightness": 0.0, "contrast": 0.0, "visual_quality": 0.3, "black_frame": False}


def _detect_shot_boundaries(path: Path, threshold: float = 0.32) -> list[float]:
    """Detect internal shot cuts via FFmpeg scene filter."""
    exe = video_tools.ffmpeg()
    res = video_tools.run(
        [exe, "-hide_banner", "-i", str(path), "-vf", f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"],
        timeout=60,
    )
    cuts = []
    for m in re.finditer(r"pts_time:([0-9.]+)", res.stderr or ""):
        t = round(float(m.group(1)), 3)
        if not cuts or t - cuts[-1] >= 0.4:
            cuts.append(t)
    return cuts[:100]


def _hamming_hex(a: str, b: str) -> int:
    if not a or not b or len(a) != len(b):
        return 64
    return (int(a, 16) ^ int(b, 16)).bit_count()


def _semantic_tokens_from_metadata(path: Path, sidecar_desc: str = "") -> list[str]:
    stem = re.sub(r"[_\-.]+", " ", path.stem)
    text = f"{stem} {sidecar_desc}".lower()
    return sorted({tok for tok in re.findall(r"[a-zA-Z0-9\u00C0-\u024F\u1E00-\u1EFF]+", text) if len(tok) > 1})


class VideoAssetCatalogService:
    """Catalogs and caches video asset metadata, shot cuts, perceptual hashes, and duplicates."""

    def __init__(self, cache_dir: str | Path):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def analyze_clip(self, path: str | Path, *, detect_shots: bool = True, descriptions: dict[str, str] | None = None) -> dict[str, Any]:
        target = Path(path).expanduser().resolve()
        if not target.is_file():
            raise ValueError(f"Không tìm thấy video: {target}")
        fp = _fingerprint(target)
        cache_path = self.cache_dir / f"video_{fp}.json"
        sidecar = (descriptions or {}).get(target.name) or (descriptions or {}).get(str(target)) or ""
        if not sidecar and target.with_suffix(".txt").is_file():
            try:
                sidecar = target.with_suffix(".txt").read_text(encoding="utf-8-sig", errors="replace").strip()[:1000]
            except OSError:
                sidecar = ""

        if cache_path.is_file() and not sidecar:
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if cached.get("fingerprint") == fp:
                    cached["cached"] = True
                    return cached
            except (OSError, ValueError):
                pass

        meta = _probe_video_full(target)
        if meta["corrupted"]:
            return {
                "fingerprint": fp,
                "path": str(target),
                "name": target.name,
                **meta,
                "shot_boundaries": [],
                "dhash": "",
                "visual_quality": 0.0,
                "semantic_description": sidecar,
                "semantic_tokens": _semantic_tokens_from_metadata(target, sidecar),
                "duplicate_of": "",
                "analysis_mode": "local_ffmpeg_probe_and_keyframes",
                "cached": False,
            }

        frame = _sample_keyframe_metrics(target, meta["duration"])
        shots = _detect_shot_boundaries(target) if detect_shots and meta["duration"] <= 600 else []
        res_score = 1.0 if meta["height"] >= 1080 else (0.85 if meta["height"] >= 720 else 0.65)
        visual_quality = round(0.6 * frame["visual_quality"] + 0.4 * res_score, 3)

        result = {
            "fingerprint": fp,
            "path": str(target),
            "name": target.name,
            **meta,
            "shot_boundaries": shots,
            "dhash": frame["dhash"],
            "brightness": frame["brightness"],
            "contrast": frame["contrast"],
            "black_frame": frame["black_frame"],
            "visual_quality": visual_quality,
            "motion_quality": "estimated_stable" if len(shots) <= 2 else "multi_cut",
            "semantic_description": sidecar or re.sub(r"[_\-]+", " ", target.stem),
            "semantic_tokens": _semantic_tokens_from_metadata(target, sidecar),
            "duplicate_of": "",
            "analysis_mode": "local_ffmpeg_probe_and_keyframes",
            "vision_limitation_note": (
                "Chế độ phân tích cục bộ (FFprobe + dò điểm cắt + lấy mẫu khung hình + mô tả đi kèm). "
                "Để nhận diện ngữ nghĩa sâu hơn trên video không có tên/mô tả, kết nối Vision Model."
            ),
            "cached": False,
            "analyzed_at": time.time(),
        }
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(cache_path)
        return result

    def catalog_folder(
        self,
        folder: str | Path,
        *,
        detect_shots: bool = True,
        descriptions: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        files = scan_media_folder(folder, VIDEO_EXTS)
        clips: list[dict[str, Any]] = []
        seen_hashes: list[tuple[str, str]] = []
        for item in files:
            clip = self.analyze_clip(item["path"], detect_shots=detect_shots, descriptions=descriptions)
            clip["chapter_hint"] = item["chapter_hint"]
            clip["scene_hint"] = item["scene_hint"]
            dh = clip.get("dhash") or ""
            if dh and not clip.get("corrupted"):
                dup = next((name for name, prev_h in seen_hashes if _hamming_hex(dh, prev_h) <= 4), "")
                if dup:
                    clip["duplicate_of"] = dup
                else:
                    seen_hashes.append((clip["name"], dh))
            clips.append(clip)
        corrupted = [c["name"] for c in clips if c.get("corrupted")]
        duplicates = [c["name"] for c in clips if c.get("duplicate_of")]
        return {
            "folder": str(Path(folder).expanduser().resolve()),
            "clip_count": len(clips),
            "usable_count": sum(1 for c in clips if not c.get("corrupted")),
            "corrupted_files": corrupted,
            "duplicate_clips": duplicates,
            "analysis_mode": "local_ffmpeg_probe_and_keyframes",
            "clips": clips,
        }
