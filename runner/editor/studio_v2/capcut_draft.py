"""Real CapCut Desktop Draft Project Generator (Supplemental Non-Destructive Draft Adapter).

Safety & Integrity Rules:
- NEVER modifies an existing or currently open CapCut draft folder.
- Always creates a brand-new timestamped subfolder `<project_slug>_hana_<YYYYMMDD_HHMMSS>`.
- Uses microsecond integer math derived from the frame-accurate EDL (zero float drift).
- Writes valid CapCut Desktop `draft_content.json`, `draft_meta_info.json`, and `subtitles.srt`
  containing all V1 video cuts, A1 voiceover sync, A2 ducked background music, and T1 subtitles.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

US_PER_SEC = 1_000_000

ASPECT_DIMENSIONS: dict[str, tuple[int, int]] = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "21:9": (2560, 1080),
}


def _sec_to_us(sec: float) -> int:
    return max(0, int(round(float(sec or 0.0) * US_PER_SEC)))


def _db_to_linear(db: float) -> float:
    val = math.pow(10.0, float(db or 0.0) / 20.0)
    return round(max(0.0, min(2.0, val)), 4)


def _slugify(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", str(name or "HanaProject")).strip("_")
    return (s or "HanaProject")[:48]


def _fmt_srt_ts(sec: float) -> str:
    ms_total = max(0, int(round(float(sec or 0.0) * 1000)))
    h = ms_total // 3_600_000
    m = (ms_total % 3_600_000) // 60_000
    s = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(subtitles: list[dict[str, Any]], dest_path: Path) -> Path:
    lines: list[str] = []
    for idx, sub in enumerate(subtitles, start=1):
        txt = str(sub.get("text") or "").strip()
        if not txt:
            continue
        start = float(sub.get("start") or 0.0)
        end = max(start + 0.1, float(sub.get("end") or (start + 2.0)))
        lines.append(str(idx))
        lines.append(f"{_fmt_srt_ts(start)} --> {_fmt_srt_ts(end)}")
        lines.append(txt)
        lines.append("")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text("\n".join(lines), encoding="utf-8")
    return dest_path


def detect_capcut_drafts_root(configured_dir: str = "", fallback_dir: str | Path = "") -> Path:
    """Resolve destination root for new CapCut drafts without touching any existing draft."""
    if configured_dir:
        p = Path(configured_dir).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        return p.resolve()
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = []
        if local_app:
            candidates.append(Path(local_app) / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft")
        for drive in ("D:", "C:", "E:"):
            candidates.append(Path(f"{drive}/Capcut/CapCut Drafts"))
            candidates.append(Path(f"{drive}/CapCut/CapCut Drafts"))
            candidates.append(Path(f"{drive}/CapCut Drafts"))
        for cand in candidates:
            try:
                if cand.is_dir():
                    return cand.resolve()
            except OSError:
                continue
    fb = Path(fallback_dir).expanduser() if fallback_dir else Path.cwd() / "capcut_drafts"
    fb.mkdir(parents=True, exist_ok=True)
    return fb.resolve()


def create_capcut_draft(
    *,
    project_name: str,
    edl: dict[str, Any],
    drafts_root: str | Path,
    subtitles: list[dict[str, Any]] | None = None,
    aspect_ratio: str = "16:9",
    fps: int = 30,
) -> dict[str, Any]:
    """Create a brand-new CapCut Desktop draft folder populated with V1 video, A1 voice, A2 music, and T1 subtitles."""
    root = Path(drafts_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)

    ts_tag = time.strftime("%Y%m%d_%H%M%S")
    folder_name = f"{_slugify(project_name)}_hana_{ts_tag}"
    draft_dir = root / folder_name
    suffix = 1
    while draft_dir.exists():
        draft_dir = root / f"{folder_name}_{suffix}"
        suffix += 1
    draft_dir.mkdir(parents=True, exist_ok=False)

    width, height = ASPECT_DIMENSIONS.get(str(aspect_ratio or "16:9"), (1920, 1080))
    fps_val = max(24, min(60, int(fps or 30)))

    clips = list((edl or {}).get("clips") or [])
    mat_videos: list[dict[str, Any]] = []
    mat_audios: list[dict[str, Any]] = []
    mat_speeds: list[dict[str, Any]] = []
    mat_texts: list[dict[str, Any]] = []

    v1_segments: list[dict[str, Any]] = []
    a1_segments: list[dict[str, Any]] = []
    a2_segments: list[dict[str, Any]] = []
    t1_segments: list[dict[str, Any]] = []

    video_mat_by_path: dict[str, str] = {}
    audio_mat_by_path: dict[str, str] = {}
    max_end_us = 0

    for clip in clips:
        track = str(clip.get("target_track") or "V1").upper()
        src_path = str(clip.get("source_path") or "").strip()
        if not src_path:
            continue
        norm_path = str(Path(src_path).expanduser())
        src_start_us = _sec_to_us(clip.get("source_start", 0.0))
        src_end_us = _sec_to_us(clip.get("source_end", 0.0))
        src_dur_us = max(100_000, src_end_us - src_start_us)
        tl_start_us = _sec_to_us(clip.get("timeline_start", 0.0))
        tl_end_us = _sec_to_us(clip.get("timeline_end", 0.0))
        tl_dur_us = max(100_000, tl_end_us - tl_start_us)
        max_end_us = max(max_end_us, tl_start_us + tl_dur_us)

        speed_val = max(0.25, min(4.0, float(clip.get("playback_speed") or 1.0)))
        speed_id = uuid.uuid4().hex.upper()
        mat_speeds.append({
            "curve_speed": None,
            "id": speed_id,
            "mode": 0,
            "speed": speed_val,
            "type": "speed",
        })

        raw_gain = clip.get("audio_gain")
        if isinstance(raw_gain, dict):
            if track.startswith("V"):
                gain_db = float(raw_gain.get("original_db", raw_gain.get("gain_db", 0.0)))
            elif track == "A2":
                gain_db = float(raw_gain.get("gain_db", raw_gain.get("music_db", -16.0)))
            else:
                gain_db = float(raw_gain.get("gain_db", raw_gain.get("voice_db", 0.0)))
        else:
            gain_db = float(raw_gain or 0.0)
        vol_linear = _db_to_linear(gain_db)

        if track.startswith("V"):
            mat_id = video_mat_by_path.get(norm_path)
            if not mat_id:
                mat_id = uuid.uuid4().hex.upper()
                video_mat_by_path[norm_path] = mat_id
                mat_videos.append({
                    "id": mat_id,
                    "type": "video",
                    "path": norm_path,
                    "material_name": Path(norm_path).name,
                    "duration": max(src_end_us, src_dur_us),
                    "width": width,
                    "height": height,
                    "has_audio": True,
                    "category_name": "local",
                })
            seg = {
                "id": uuid.uuid4().hex.upper(),
                "material_id": mat_id,
                "source_timerange": {"start": src_start_us, "duration": src_dur_us},
                "target_timerange": {"start": tl_start_us, "duration": tl_dur_us},
                "speed": speed_val,
                "volume": vol_linear,
                "extra_material_refs": [speed_id],
                "clip": {
                    "alpha": 1.0,
                    "flip": {"horizontal": False, "vertical": False},
                    "rotation": 0.0,
                    "scale": {"x": 1.0, "y": 1.0},
                    "transform": {"x": 0.0, "y": 0.0},
                },
                "visible": True,
                "enable_adjust": True,
                "enable_lut": True,
            }
            v1_segments.append(seg)
        elif track.startswith("A"):
            mat_id = audio_mat_by_path.get(norm_path)
            if not mat_id:
                mat_id = uuid.uuid4().hex.upper()
                audio_mat_by_path[norm_path] = mat_id
                mat_audios.append({
                    "id": mat_id,
                    "type": "music" if track == "A2" else "extract_music",
                    "path": norm_path,
                    "name": Path(norm_path).name,
                    "duration": max(src_end_us, src_dur_us),
                    "category_name": "local",
                })
            seg = {
                "id": uuid.uuid4().hex.upper(),
                "material_id": mat_id,
                "source_timerange": {"start": src_start_us, "duration": src_dur_us},
                "target_timerange": {"start": tl_start_us, "duration": tl_dur_us},
                "speed": speed_val,
                "volume": vol_linear,
                "extra_material_refs": [speed_id],
                "visible": True,
            }
            if track == "A2":
                a2_segments.append(seg)
            else:
                a1_segments.append(seg)

    subs_list = list(subtitles or [])
    for sub in subs_list:
        txt = str(sub.get("text") or "").strip()
        if not txt:
            continue
        st_us = _sec_to_us(sub.get("start", 0.0))
        en_us = max(st_us + 200_000, _sec_to_us(sub.get("end", float(sub.get("start", 0.0)) + 2.0)))
        max_end_us = max(max_end_us, en_us)
        tid = uuid.uuid4().hex.upper()
        mat_texts.append({
            "id": tid,
            "type": "subtitle",
            "content": json.dumps({
                "text": txt,
                "styles": [{"fill": {"content": {"solid": {"color": [1.0, 1.0, 1.0]}}}, "size": 7.0, "range": [0, len(txt)]}],
            }, ensure_ascii=False),
            "alignment": 1,
            "font_size": 7.0,
        })
        t1_segments.append({
            "id": uuid.uuid4().hex.upper(),
            "material_id": tid,
            "target_timerange": {"start": st_us, "duration": en_us - st_us},
            "clip": {
                "alpha": 1.0,
                "rotation": 0.0,
                "scale": {"x": 1.0, "y": 1.0},
                "transform": {"x": 0.0, "y": -0.78},
            },
            "visible": True,
        })

    tracks: list[dict[str, Any]] = [
        {"id": uuid.uuid4().hex.upper(), "type": "video", "attribute": 0, "flag": 0, "segments": v1_segments},
    ]
    if a1_segments:
        tracks.append({"id": uuid.uuid4().hex.upper(), "type": "audio", "attribute": 0, "flag": 0, "segments": a1_segments})
    if a2_segments:
        tracks.append({"id": uuid.uuid4().hex.upper(), "type": "audio", "attribute": 0, "flag": 0, "segments": a2_segments})
    if t1_segments:
        tracks.append({"id": uuid.uuid4().hex.upper(), "type": "text", "attribute": 0, "flag": 0, "segments": t1_segments})

    draft_id = uuid.uuid4().hex.upper()
    now_us = int(time.time() * US_PER_SEC)

    draft_content = {
        "id": draft_id,
        "name": folder_name,
        "version": 360000,
        "new_version": "110.0.0",
        "fps": float(fps_val),
        "duration": max_end_us,
        "canvas_config": {"width": width, "height": height, "ratio": "original"},
        "config": {"maintrack_adsorb": True, "subtitle_sync": True},
        "materials": {
            "videos": mat_videos,
            "audios": mat_audios,
            "texts": mat_texts,
            "speeds": mat_speeds,
            "transitions": [],
            "video_effects": [],
            "canvases": [],
            "sound_channel_mappings": [],
            "material_animations": [],
        },
        "tracks": tracks,
        "platform": {"os": "windows", "app_source": "cc"},
    }

    draft_meta = {
        "draft_id": draft_id,
        "draft_name": folder_name,
        "draft_fold_path": str(draft_dir).replace("\\", "/"),
        "draft_root_path": str(root).replace("\\", "/"),
        "draft_removable_storage_device": "",
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_duration": max_end_us,
        "draft_materials": [
            {"type": 0, "value": [{"file_Path": v["path"], "duration": v["duration"], "extra_info": v["material_name"]} for v in mat_videos]},
            {"type": 1, "value": [{"file_Path": a["path"], "duration": a["duration"], "extra_info": a["name"]} for a in mat_audios]},
        ],
    }

    (draft_dir / "draft_content.json").write_text(json.dumps(draft_content, ensure_ascii=False, indent=2), encoding="utf-8")
    (draft_dir / "draft_meta_info.json").write_text(json.dumps(draft_meta, ensure_ascii=False, indent=2), encoding="utf-8")
    srt_path = write_srt(subs_list, draft_dir / "subtitles.srt") if subs_list else None

    return {
        "ok": True,
        "draft_id": draft_id,
        "draft_name": folder_name,
        "draft_dir": str(draft_dir),
        "draft_content_path": str(draft_dir / "draft_content.json"),
        "srt_path": str(srt_path) if srt_path else "",
        "video_clips": len(v1_segments),
        "voice_clips": len(a1_segments),
        "music_clips": len(a2_segments),
        "subtitle_clips": len(t1_segments),
        "duration_sec": round(max_end_us / float(US_PER_SEC), 3),
    }
