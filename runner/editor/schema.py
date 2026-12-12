"""Canonical Data Schema, Validated Effect Presets, Text Templates & Legacy Project Migration
for the rebuilt HanaMedia AI Video Editor (`hanamedia.editor.v3`).
"""
from __future__ import annotations

import copy
import time
import uuid
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "hanamedia.editor.v3"

ASPECT_RATIOS: dict[str, tuple[int, int]] = {
    "16:9": (1280, 720),
    "9:16": (720, 1280),
    "1:1": (1080, 1080),
}

EXPORT_RESOLUTIONS: dict[str, dict[str, tuple[int, int]]] = {
    "720p": {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (720, 720)},
    "1080p": {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080)},
}

SUPPORTED_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
SUPPORTED_AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}

TRACK_KINDS = ("video", "audio", "text", "effect")

DEFAULT_TRACKS: list[dict[str, Any]] = [
    {"id": "V1", "name": "Video 1", "kind": "video", "locked": False, "muted": False, "visible": True, "volume_db": 0.0, "clips": []},
    {"id": "V2", "name": "Video 2 (B-roll)", "kind": "video", "locked": False, "muted": False, "visible": True, "volume_db": 0.0, "clips": []},
    {"id": "A1", "name": "Âm thanh 1 (Giọng)", "kind": "audio", "locked": False, "muted": False, "visible": True, "volume_db": 0.0, "clips": []},
    {"id": "A2", "name": "Âm thanh 2 (Nhạc)", "kind": "audio", "locked": False, "muted": False, "visible": True, "volume_db": -12.0, "clips": []},
    {"id": "T1", "name": "Văn bản", "kind": "text", "locked": False, "muted": False, "visible": True, "volume_db": 0.0, "clips": []},
    {"id": "FX1", "name": "Hiệu ứng", "kind": "effect", "locked": False, "muted": False, "visible": True, "volume_db": 0.0, "clips": []},
]

KEYFRAME_PROPERTIES: dict[str, tuple[float, float]] = {
    "opacity": (0.0, 1.0),
    "scale": (0.1, 4.0),
    "x": (0.0, 1.0),
    "y": (0.0, 1.0),
    "volume_db": (-60.0, 12.0),
}


def evaluate_clip_property(clip: dict[str, Any], prop: str, local_offset: float, default: float) -> float:
    """Evaluate a clip property with linear keyframe interpolation at `local_offset` seconds from clip start."""
    base = float(clip.get(prop) if clip.get(prop) is not None else default)
    kfs = [
        k for k in (clip.get("keyframes") or [])
        if isinstance(k, dict) and k.get("prop") == prop and k.get("value") is not None
    ]
    if not kfs:
        return base
    kfs.sort(key=lambda k: float(k.get("offset") or 0.0))
    t = max(0.0, float(local_offset or 0.0))
    if t <= float(kfs[0].get("offset") or 0.0):
        return float(kfs[0]["value"])
    if t >= float(kfs[-1].get("offset") or 0.0):
        return float(kfs[-1]["value"])
    for i in range(len(kfs) - 1):
        t0 = float(kfs[i].get("offset") or 0.0)
        t1 = float(kfs[i + 1].get("offset") or 0.0)
        if t0 <= t <= t1:
            span = max(0.001, t1 - t0)
            alpha = (t - t0) / span
            v0 = float(kfs[i]["value"])
            v1 = float(kfs[i + 1]["value"])
            return round(v0 + (v1 - v0) * alpha, 4)
    return base


# Safe, parameter-validated built-in effect presets (NEVER loads or executes external code).
EFFECT_PRESETS: dict[str, dict[str, Any]] = {
    "cinematic_warm": {
        "preset_id": "cinematic_warm",
        "name": "Màu ấm điện ảnh",
        "category": "color",
        "description": "Tăng sắc ấm, độ tương phản và độ bão hòa nhẹ kiểu phim tài liệu.",
        "defaults": {"intensity": 0.6, "brightness": 0.02, "contrast": 1.08, "saturation": 1.15},
        "bounds": {
            "intensity": (0.0, 1.0),
            "brightness": (-0.3, 0.3),
            "contrast": (0.5, 1.8),
            "saturation": (0.0, 2.0),
        },
    },
    "cinematic_cool": {
        "preset_id": "cinematic_cool",
        "name": "Màu lạnh hiện đại",
        "category": "color",
        "description": "Tông xanh lạnh hiện đại, tương phản sắc nét cho video công nghệ.",
        "defaults": {"intensity": 0.6, "brightness": -0.02, "contrast": 1.1, "saturation": 0.92},
        "bounds": {
            "intensity": (0.0, 1.0),
            "brightness": (-0.3, 0.3),
            "contrast": (0.5, 1.8),
            "saturation": (0.0, 2.0),
        },
    },
    "bw_film": {
        "preset_id": "bw_film",
        "name": "Phim đen trắng",
        "category": "color",
        "description": "Chuyển đơn sắc tương phản cao phong cách điện ảnh cổ điển.",
        "defaults": {"contrast": 1.18, "brightness": 0.0},
        "bounds": {"contrast": (0.6, 2.0), "brightness": (-0.3, 0.3)},
    },
    "vignette": {
        "preset_id": "vignette",
        "name": "Tối viền điện ảnh",
        "category": "lens",
        "description": "Làm tối nhẹ bốn góc để tập trung ánh nhìn vào chủ thể trung tâm.",
        "defaults": {"strength": 0.55},
        "bounds": {"strength": (0.1, 1.0)},
    },
    "blur_soft": {
        "preset_id": "blur_soft",
        "name": "Làm mờ mềm",
        "category": "blur",
        "description": "Làm mờ hậu cảnh mềm (Gaussian) để làm nổi bật chữ hoặc chuyển cảnh.",
        "defaults": {"radius": 4.0},
        "bounds": {"radius": (0.5, 20.0)},
    },
    "sharpen": {
        "preset_id": "sharpen",
        "name": "Tăng độ nét",
        "category": "detail",
        "description": "Làm sắc nét chi tiết khung hình mà không gây nhiễu hạt.",
        "defaults": {"amount": 0.8},
        "bounds": {"amount": (0.1, 2.5)},
    },
    "fade_in_out": {
        "preset_id": "fade_in_out",
        "name": "Mờ dần vào / ra",
        "category": "transition",
        "description": "Mờ dần từ đen ở đầu đoạn hiệu ứng và mờ dần ra đen ở cuối.",
        "defaults": {"fade_in": 0.5, "fade_out": 0.5},
        "bounds": {"fade_in": (0.0, 5.0), "fade_out": (0.0, 5.0)},
    },
    "zoom_pulse": {
        "preset_id": "zoom_pulse",
        "name": "Phóng chậm tạo nhấn",
        "category": "motion",
        "description": "Phóng nhẹ khung hình để nhấn mạnh điểm cao trào.",
        "defaults": {"zoom": 1.08},
        "bounds": {"zoom": (1.0, 1.5)},
    },
}

TEXT_TEMPLATES: list[dict[str, Any]] = [
    {
        "template_id": "headline_yellow",
        "name": "Tiêu đề nổi bật (Vàng)",
        "text": "TIÊU ĐỀ CHÍNH",
        "font_size": 52,
        "color": "#FFD84D",
        "bg_color": "#00000099",
        "x": 0.5,
        "y": 0.22,
        "bold": True,
        "align": "center",
    },
    {
        "template_id": "subtitle_bottom",
        "name": "Phụ đề chuẩn (Dưới)",
        "text": "Tất cả bạn đang thấy",
        "font_size": 38,
        "color": "#FFFFFF",
        "bg_color": "#000000AA",
        "x": 0.5,
        "y": 0.82,
        "bold": True,
        "align": "center",
    },
    {
        "template_id": "callout_badge",
        "name": "Nhãn điểm nhấn (Xanh)",
        "text": "Điểm quan trọng",
        "font_size": 34,
        "color": "#FFFFFF",
        "bg_color": "#0266EBCC",
        "x": 0.5,
        "y": 0.5,
        "bold": True,
        "align": "center",
    },
    {
        "template_id": "lower_third",
        "name": "Chú thích góc dưới trái",
        "text": "HANA Media Studio",
        "font_size": 30,
        "color": "#F8FAFC",
        "bg_color": "#0F172ACC",
        "x": 0.28,
        "y": 0.86,
        "bold": False,
        "align": "left",
    },
]


def validate_effect_params(preset_id: str, params: dict[str, Any] | None = None) -> dict[str, float]:
    """Validate and clamp effect parameters strictly against EFFECT_PRESETS bounds."""
    spec = EFFECT_PRESETS.get(str(preset_id or ""))
    if not spec:
        raise ValueError(f"Hiệu ứng không được hỗ trợ: '{preset_id}'.")
    out = dict(spec["defaults"])
    bounds = spec.get("bounds") or {}
    for key, val in (params or {}).items():
        if key not in bounds:
            continue
        try:
            num = float(val)
        except (TypeError, ValueError):
            raise ValueError(f"Tham số hiệu ứng '{key}' phải là số hợp lệ.") from None
        lo, hi = bounds[key]
        out[key] = round(max(lo, min(hi, num)), 4)
    return out


def default_tracks() -> list[dict[str, Any]]:
    return copy.deepcopy(DEFAULT_TRACKS)


def new_project_state(
    *,
    name: str = "Dự án dựng video mới",
    aspect_ratio: str = "16:9",
    fps: float = 30.0,
    project_id: str | None = None,
) -> dict[str, Any]:
    ar = aspect_ratio if aspect_ratio in ASPECT_RATIOS else "16:9"
    now = time.time()
    return {
        "schema": SCHEMA_VERSION,
        "project_id": project_id or f"ed_{uuid.uuid4().hex[:10]}",
        "name": str(name or "Dự án dựng video mới").strip()[:120],
        "aspect_ratio": ar,
        "fps": max(15.0, min(60.0, float(fps or 30.0))),
        "version": 1,
        "library": {"assets": [], "folders": []},
        "timeline": {"tracks": default_tracks()},
        "notes": [],
        "drafts": [],
        "active_draft_id": "",
        "chat": [],
        "last_export": None,
        "created_at": now,
        "updated_at": now,
    }


def compute_timeline_duration(timeline: dict[str, Any] | None) -> float:
    """Compute total timeline duration in seconds from all clips across all tracks."""
    max_end = 0.0
    for track in (timeline or {}).get("tracks") or []:
        for clip in track.get("clips") or []:
            st = float(clip.get("start") or 0.0)
            dur = float(clip.get("duration") or 0.0)
            if st + dur > max_end:
                max_end = st + dur
    return round(max_end, 3)


def find_track(timeline: dict[str, Any], track_id: str) -> dict[str, Any] | None:
    for t in (timeline or {}).get("tracks") or []:
        if t.get("id") == track_id:
            return t
    return None


def find_clip(timeline: dict[str, Any], clip_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    for t in (timeline or {}).get("tracks") or []:
        for c in t.get("clips") or []:
            if c.get("clip_id") == clip_id:
                return t, c
    return None, None


def migrate_legacy_v1(raw: dict[str, Any]) -> dict[str, Any]:
    """Convert a legacy `hanamedia.timeline.v1` project JSON into `hanamedia.editor.v3` cleanly without data loss."""
    if raw.get("schema") == SCHEMA_VERSION:
        # Ensure all top-level keys exist
        proj = copy.deepcopy(raw)
        proj.setdefault("library", {"assets": [], "folders": []})
        proj.setdefault("timeline", {"tracks": default_tracks()})
        proj.setdefault("notes", [])
        proj.setdefault("drafts", [])
        proj.setdefault("active_draft_id", "")
        proj.setdefault("chat", [])
        proj.setdefault("version", 1)
        proj.setdefault("aspect_ratio", "16:9")
        proj.setdefault("fps", 30.0)
        return proj

    cfg = raw.get("config") if isinstance(raw.get("config"), dict) else {}
    ar = str(cfg.get("aspect_ratio") or "16:9")
    if ar not in ASPECT_RATIOS:
        ar = "16:9"
    proj = new_project_state(
        name=str(raw.get("name") or "Dự án cũ đã chuyển đổi"),
        aspect_ratio=ar,
        fps=float(cfg.get("fps") or 30.0),
        project_id=str(raw.get("project_id") or f"ed_{uuid.uuid4().hex[:10]}"),
    )
    proj["migrated_from"] = str((raw.get("timeline") or {}).get("schema") or "hanamedia.timeline.v1")
    proj["created_at"] = float(raw.get("created_at") or proj["created_at"])
    proj["updated_at"] = float(raw.get("updated_at") or proj["updated_at"])
    if raw.get("last_output"):
        proj["last_export"] = {"path": str(raw["last_output"]), "migrated": True}

    # Build assets map & migrate legacy tracks dict -> new ordered track list
    assets_by_path: dict[str, str] = {}

    def _register_asset(src: str, kind: str, dur: float) -> str:
        s = str(src or "").strip()
        if not s:
            return ""
        if s in assets_by_path:
            return assets_by_path[s]
        aid = f"ast_{uuid.uuid4().hex[:8]}"
        assets_by_path[s] = aid
        proj["library"]["assets"].append({
            "asset_id": aid,
            "kind": kind,
            "name": Path(s).name or s,
            "path": s,
            "duration": max(0.1, round(float(dur or 5.0), 3)),
            "width": 0,
            "height": 0,
            "has_audio": kind in ("video", "audio"),
            "thumbnail_path": "",
            "waveform": [],
            "source": "local",
            "author": "",
            "license": "local",
            "source_url": "",
        })
        return aid

    legacy_tl = raw.get("timeline") if isinstance(raw.get("timeline"), dict) else {}
    legacy_tracks = legacy_tl.get("tracks") if isinstance(legacy_tl.get("tracks"), dict) else {}
    track_map = {"V1": "V1", "V2": "V2", "V3": "V2", "A1": "A1", "A2": "A2", "A3": "A1", "A4": "A2"}

    for old_tid, old_track in legacy_tracks.items():
        if not isinstance(old_track, dict):
            continue
        new_tid = track_map.get(old_tid, "V1" if old_tid.startswith("V") else "A1")
        dest_track = find_track(proj["timeline"], new_tid)
        if dest_track is None:
            continue
        is_audio = dest_track["kind"] == "audio"
        for c in old_track.get("clips") or []:
            if not isinstance(c, dict):
                continue
            src = str(c.get("source") or "").strip()
            tl_in = max(0.0, float(c.get("timeline_in") or 0.0))
            tl_out = float(c.get("timeline_out") or (tl_in + 3.0))
            dur = max(0.1, round(tl_out - tl_in, 3))
            src_in = max(0.0, float(c.get("source_in") or 0.0))
            src_out = max(src_in + dur, float(c.get("source_out") or (src_in + dur)))
            kind = "audio" if is_audio else (
                "image" if Path(src).suffix.lower() in SUPPORTED_IMAGE_EXTS else "video"
            )
            aid = _register_asset(src, kind, max(src_out, dur))
            dest_track["clips"].append({
                "clip_id": str(c.get("clip_id") or f"clip_{uuid.uuid4().hex[:8]}"),
                "track_id": new_tid,
                "kind": kind,
                "name": Path(src).name if src else f"Clip {old_tid}",
                "asset_id": aid,
                "source_path": src,
                "start": round(tl_in, 3),
                "duration": dur,
                "source_in": round(src_in, 3),
                "source_out": round(src_out, 3),
                "source_duration": round(max(src_out, dur), 3),
                "volume_db": float(c.get("volume_db") if c.get("volume_db") is not None else old_track.get("volume_db", 0.0)),
                "muted": bool(c.get("muted") or old_track.get("muted")),
                "fade_in": 0.0,
                "fade_out": 0.0,
                "speed": max(0.25, min(4.0, float(c.get("speed_factor") or 1.0))),
                "x": 0.5,
                "y": 0.5,
                "scale": 1.0,
                "opacity": 1.0,
            })

    return proj
