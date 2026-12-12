"""Unified Editor Command Engine — Single Source of Truth for BOTH UI interactions and AI Agents.

Every timeline mutation performed by mouse/keyboard in the PySide6 UI calls the EXACT SAME command
functions that Codex / Claude Code invoke when constructing a versioned draft.

Strict invariants enforced on every command:
- All clip, track, asset, and effect preset IDs are validated.
- Locked tracks reject ALL mutating operations (add, move in/out, trim, split, delete, update).
- Timecodes and source_in/source_out bounds are clamped/validated against real media durations.
- Never executes arbitrary shell commands from AI or user text.
"""
from __future__ import annotations

import copy
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any

from .. import video_tools
from .schema import (
    ASPECT_RATIOS,
    EFFECT_PRESETS,
    KEYFRAME_PROPERTIES,
    TRACK_KINDS,
    compute_timeline_duration,
    find_clip,
    find_track,
    validate_effect_params,
)


class CommandError(ValueError):
    """Raised when a timeline command violates validation, bounds, or track lock rules."""


# Full schema catalogue exposed to AI adapters (Claude Code / Codex) and tests
COMMAND_SPECS: dict[str, dict[str, Any]] = {
    "read_timeline": {"mutates": False, "desc": "Đọc toàn bộ tracks, clips, thời lượng, tỷ lệ khung và trạng thái khóa/tắt tiếng."},
    "read_library": {"mutates": False, "desc": "Đọc danh sách tài nguyên (video, ảnh, âm thanh) hiện có trong thư viện."},
    "search_library": {"mutates": False, "desc": "Tìm tài nguyên theo từ khóa `query` và loại `kind` (video|image|audio)."},
    "detect_silence": {"mutates": False, "desc": "Phân tích khoảng lặng (FFmpeg silencedetect) cho `clip_id` hoặc `asset_id`."},
    "set_aspect_ratio": {"mutates": True, "desc": "Đổi tỷ lệ khung hình `aspect_ratio` (16:9, 9:16, 1:1)."},
    "add_clip": {"mutates": True, "desc": "Thêm media từ `asset_id` vào `track_id` tại mốc `start` (tùy chọn `source_in`, `source_out`, `duration`, `volume_db`)."},
    "add_text": {"mutates": True, "desc": "Thêm clip văn bản/phụ đề vào `track_id` (mặc định T1) với `text`, `start`, `duration`, `x`, `y`, `font_size`, `color`, `bg_color`, `bold`."},
    "add_effect": {"mutates": True, "desc": "Thêm hiệu ứng preset hợp lệ (`preset_id`) vào `track_id` (mặc định FX1) tại `start`, `duration`, `params`."},
    "move_clip": {"mutates": True, "desc": "Di chuyển `clip_id` sang mốc `start` mới và/hoặc `target_track_id` mới."},
    "trim_clip": {"mutates": True, "desc": "Cắt đầu/cuối `clip_id` với `start`, `duration`, `source_in`, `source_out` (kiểm tra giới hạn nguồn)."},
    "split_clip": {"mutates": True, "desc": "Tách `clip_id` làm 2 clip tại mốc thời gian `at_time` trên timeline."},
    "delete_clips": {"mutates": True, "desc": "Xóa danh sách `clip_ids` khỏi timeline."},
    "ripple_delete": {"mutates": True, "desc": "Xóa danh sách `clip_ids` và tự động dồn các clip phía sau trên cùng track lên lấp khoảng trống."},
    "duplicate_clips": {"mutates": True, "desc": "Nhân bản danh sách `clip_ids` (tùy chọn `offset_sec`)."},
    "paste_clips": {"mutates": True, "desc": "Dán danh sách `clips` đã sao chép vào mốc `at_time`."},
    "update_clip": {"mutates": True, "desc": "Cập nhật thuộc tính `fields` của `clip_id` (volume_db, muted, x, y, scale, opacity, text, font_size, color, bg_color, bold, align, params, speed, fade_in, fade_out, duration, name)."},
    "set_keyframe": {"mutates": True, "desc": "Đặt keyframe cho `clip_id` tại `offset` (giây tính từ đầu clip) với thuộc tính `prop` (opacity|scale|x|y|volume_db) và giá trị `value`."},
    "remove_keyframe": {"mutates": True, "desc": "Xóa keyframe của `clip_id` theo `prop` và `offset` (hoặc xóa toàn bộ keyframe nếu bỏ trống `prop`)."},
    "set_track_state": {"mutates": True, "desc": "Đổi trạng thái track `track_id`: `locked`, `muted`, `visible`, `volume_db`, `name`."},
    "add_track": {"mutates": True, "desc": "Thêm track mới theo loại `kind` (video|audio|text|effect) và `name`."},
    "remove_leading_silence": {"mutates": True, "desc": "Tự phát hiện khoảng lặng đầu của `clip_id` (hoặc clip đầu trên `track_id`) rồi trim bỏ và kéo sát về mốc đầu."},
    "duck_audio": {"mutates": True, "desc": "Giảm âm lượng nhạc nền (`track_id` mặc định A2 hoặc `clip_id`) xuống mức `duck_db` (mặc định -18 dB) dưới giọng nói."},
    "add_note": {"mutates": True, "desc": "Thêm ghi chú review tại `timecode` với nội dung `text`."},
}


def _float(val: Any, name: str, *, lo: float | None = None, hi: float | None = None) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        raise CommandError(f"Tham số '{name}' phải là số hợp lệ.") from None
    if num != num:
        raise CommandError(f"Tham số '{name}' không hợp lệ (NaN).")
    if lo is not None and num < lo:
        raise CommandError(f"Tham số '{name}' ({num}) nhỏ hơn giới hạn tối thiểu ({lo}).")
    if hi is not None and num > hi:
        raise CommandError(f"Tham số '{name}' ({num}) vượt quá giới hạn tối đa ({hi}).")
    return round(num, 4)


def _require_unlocked(track: dict[str, Any]) -> None:
    if track.get("locked"):
        raise CommandError(f"Track '{track.get('id')}' ({track.get('name', '')}) đang bị khóa — hãy mở khóa trước khi chỉnh sửa.")


def _compatible_track(clip_kind: str, track_kind: str) -> bool:
    if clip_kind in ("video", "image"):
        return track_kind == "video"
    return clip_kind == track_kind


def _asset_lookup(library: dict[str, Any] | None, asset_id: str) -> dict[str, Any] | None:
    for a in (library or {}).get("assets") or []:
        if a.get("asset_id") == asset_id:
            return a
    return None


def _sort_track_clips(track: dict[str, Any]) -> None:
    track["clips"].sort(key=lambda c: (float(c.get("start") or 0.0), str(c.get("clip_id") or "")))


def detect_media_silences(media_path: str | Path, *, threshold_db: float = -35.0, min_duration: float = 0.25) -> list[dict[str, float]]:
    """Run real FFmpeg silencedetect on a local audio/video file (no shell, safe argv list)."""
    p = Path(str(media_path or ""))
    if not p.is_file():
        return []
    ff = video_tools.ffmpeg()
    if not ff:
        return []
    cmd = [
        ff, "-hide_banner", "-nostats", "-i", str(p),
        "-af", f"silencedetect=noise={float(threshold_db):.1f}dB:d={max(0.05, float(min_duration)):.2f}",
        "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    silences: list[dict[str, float]] = []
    cur_start: float | None = None
    for line in (proc.stderr or "").splitlines():
        m_st = re.search(r"silence_start:\s*([0-9.]+)", line)
        if m_st:
            cur_start = float(m_st.group(1))
            continue
        m_en = re.search(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", line)
        if m_en:
            end_s = float(m_en.group(1))
            dur_s = float(m_en.group(2))
            st_s = cur_start if cur_start is not None else max(0.0, end_s - dur_s)
            silences.append({"start": round(st_s, 3), "end": round(end_s, 3), "duration": round(dur_s, 3)})
            cur_start = None
    return silences


def execute_command(
    timeline: dict[str, Any],
    cmd_type: str,
    params: dict[str, Any] | None = None,
    *,
    library: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
    notes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute ONE validated command against `timeline` (in-place when mutating).

    Returns a structured result dict: `{"ok": True, "type": cmd_type, "mutated": bool, ...}`.
    Raises `CommandError` on ANY validation failure (leaving `timeline` untouched when called through a transaction).
    """
    ctype = str(cmd_type or "").strip()
    if ctype not in COMMAND_SPECS:
        raise CommandError(f"Lệnh không được hỗ trợ: '{ctype}'.")
    p = dict(params or {})

    # ---- READ COMMANDS ----
    if ctype == "read_timeline":
        return {
            "ok": True,
            "type": ctype,
            "mutated": False,
            "aspect_ratio": (meta or {}).get("aspect_ratio", "16:9"),
            "duration": compute_timeline_duration(timeline),
            "tracks": copy.deepcopy(timeline.get("tracks") or []),
        }

    if ctype == "read_library":
        return {
            "ok": True,
            "type": ctype,
            "mutated": False,
            "assets": copy.deepcopy((library or {}).get("assets") or []),
            "effect_presets": list(EFFECT_PRESETS.values()),
        }

    if ctype == "search_library":
        q = str(p.get("query") or "").strip().lower()
        kind = str(p.get("kind") or "").strip().lower()
        hits = []
        for a in (library or {}).get("assets") or []:
            if kind and str(a.get("kind") or "").lower() != kind:
                continue
            hay = f"{a.get('name', '')} {a.get('path', '')} {a.get('author', '')}".lower()
            if not q or q in hay:
                hits.append(dict(a))
        return {"ok": True, "type": ctype, "mutated": False, "assets": hits}

    if ctype == "detect_silence":
        path_str = ""
        cid = str(p.get("clip_id") or "")
        aid = str(p.get("asset_id") or "")
        if cid:
            _t, c = find_clip(timeline, cid)
            if not c:
                raise CommandError(f"Không tìm thấy clip '{cid}'.")
            path_str = str(c.get("source_path") or "")
        elif aid:
            a = _asset_lookup(library, aid)
            if not a:
                raise CommandError(f"Không tìm thấy tài nguyên '{aid}'.")
            path_str = str(a.get("path") or "")
        else:
            raise CommandError("Cần chỉ định clip_id hoặc asset_id để dò khoảng lặng.")
        thr = float(p.get("threshold_db") if p.get("threshold_db") is not None else -35.0)
        mind = float(p.get("min_silence_sec") if p.get("min_silence_sec") is not None else 0.25)
        sil = detect_media_silences(path_str, threshold_db=thr, min_duration=mind)
        return {"ok": True, "type": ctype, "mutated": False, "silences": sil}

    # ---- MUTATING COMMANDS ----
    if ctype == "set_aspect_ratio":
        ar = str(p.get("aspect_ratio") or "").strip()
        if ar not in ASPECT_RATIOS:
            raise CommandError(f"Tỷ lệ khung hình không hợp lệ: '{ar}'. Hỗ trợ: 16:9, 9:16, 1:1.")
        if meta is not None:
            meta["aspect_ratio"] = ar
        return {"ok": True, "type": ctype, "mutated": True, "aspect_ratio": ar}

    if ctype == "add_track":
        kind = str(p.get("kind") or "video").strip().lower()
        if kind not in TRACK_KINDS:
            raise CommandError(f"Loại track không hợp lệ: '{kind}'.")
        prefix = {"video": "V", "audio": "A", "text": "T", "effect": "FX"}[kind]
        existing = {t["id"] for t in timeline.get("tracks") or []}
        idx = 1
        while f"{prefix}{idx}" in existing:
            idx += 1
        tid = f"{prefix}{idx}"
        name = str(p.get("name") or f"{kind.title()} {idx}").strip()[:60]
        new_track = {"id": tid, "name": name, "kind": kind, "locked": False, "muted": False, "visible": True, "volume_db": 0.0, "clips": []}
        timeline["tracks"].append(new_track)
        return {"ok": True, "type": ctype, "mutated": True, "track": copy.deepcopy(new_track)}

    if ctype == "set_track_state":
        tid = str(p.get("track_id") or "")
        track = find_track(timeline, tid)
        if not track:
            raise CommandError(f"Không tìm thấy track '{tid}'.")
        if "locked" in p:
            track["locked"] = bool(p["locked"])
        if "muted" in p:
            track["muted"] = bool(p["muted"])
        if "visible" in p:
            track["visible"] = bool(p["visible"])
        if "volume_db" in p and p["volume_db"] is not None:
            track["volume_db"] = _float(p["volume_db"], "volume_db", lo=-60.0, hi=12.0)
        if "name" in p and str(p["name"] or "").strip():
            track["name"] = str(p["name"]).strip()[:60]
        return {"ok": True, "type": ctype, "mutated": True, "track": copy.deepcopy(track)}

    if ctype == "add_clip":
        aid = str(p.get("asset_id") or "")
        asset = _asset_lookup(library, aid)
        if not asset:
            raise CommandError(f"Không tìm thấy tài nguyên '{aid}' trong thư viện.")
        kind = str(asset.get("kind") or "video")
        default_tid = "A1" if kind == "audio" else "V1"
        tid = str(p.get("track_id") or default_tid)
        track = find_track(timeline, tid)
        if not track:
            raise CommandError(f"Không tìm thấy track '{tid}'.")
        _require_unlocked(track)
        if not _compatible_track(kind, track["kind"]):
            raise CommandError(f"Không thể đặt tài nguyên loại '{kind}' lên track '{tid}' (loại '{track['kind']}').")

        src_dur = float(asset.get("duration") or (5.0 if kind == "image" else 1.0))
        if kind == "image":
            src_dur = max(src_dur, 60.0)
        start = _float(p.get("start") if p.get("start") is not None else compute_timeline_duration({"tracks": [track]}), "start", lo=0.0)
        src_in = _float(p.get("source_in") if p.get("source_in") is not None else 0.0, "source_in", lo=0.0, hi=max(0.0, src_dur - 0.05))
        if p.get("source_out") is not None:
            src_out = _float(p["source_out"], "source_out", lo=src_in + 0.05, hi=src_dur)
            dur = round(src_out - src_in, 4)
        elif p.get("duration") is not None:
            max_dur = 3600.0 if kind == "image" else max(0.05, src_dur - src_in)
            dur = _float(p["duration"], "duration", lo=0.05, hi=max_dur)
            src_out = round(src_in + dur, 4)
        else:
            dur = round(min(5.0, src_dur) if kind == "image" else max(0.05, src_dur - src_in), 4)
            src_out = round(src_in + dur, 4)

        vol = _float(p.get("volume_db") if p.get("volume_db") is not None else track.get("volume_db", 0.0), "volume_db", lo=-60.0, hi=12.0)
        clip = {
            "clip_id": str(p.get("clip_id") or f"clip_{uuid.uuid4().hex[:8]}"),
            "track_id": tid,
            "kind": kind,
            "name": str(p.get("name") or asset.get("name") or "Clip")[:120],
            "asset_id": aid,
            "source_path": str(asset.get("path") or ""),
            "start": round(start, 3),
            "duration": round(dur, 3),
            "source_in": round(src_in, 3),
            "source_out": round(src_out, 3),
            "source_duration": round(src_dur, 3),
            "volume_db": vol,
            "muted": bool(p.get("muted", False)),
            "fade_in": _float(p.get("fade_in") or 0.0, "fade_in", lo=0.0, hi=10.0),
            "fade_out": _float(p.get("fade_out") or 0.0, "fade_out", lo=0.0, hi=10.0),
            "speed": _float(p.get("speed") if p.get("speed") is not None else 1.0, "speed", lo=0.25, hi=4.0),
            "x": _float(p.get("x") if p.get("x") is not None else 0.5, "x", lo=0.0, hi=1.0),
            "y": _float(p.get("y") if p.get("y") is not None else 0.5, "y", lo=0.0, hi=1.0),
            "scale": _float(p.get("scale") if p.get("scale") is not None else 1.0, "scale", lo=0.1, hi=4.0),
            "opacity": _float(p.get("opacity") if p.get("opacity") is not None else 1.0, "opacity", lo=0.0, hi=1.0),
        }
        track["clips"].append(clip)
        _sort_track_clips(track)
        return {"ok": True, "type": ctype, "mutated": True, "clip": copy.deepcopy(clip)}

    if ctype == "add_text":
        tid = str(p.get("track_id") or "T1")
        track = find_track(timeline, tid)
        if not track:
            raise CommandError(f"Không tìm thấy track văn bản '{tid}'.")
        _require_unlocked(track)
        if track["kind"] != "text":
            raise CommandError(f"Track '{tid}' không phải track văn bản.")
        text = str(p.get("text") or "").strip()
        if not text:
            raise CommandError("Nội dung văn bản không được để trống.")
        start = _float(p.get("start") if p.get("start") is not None else 0.0, "start", lo=0.0)
        dur = _float(p.get("duration") if p.get("duration") is not None else 3.0, "duration", lo=0.1, hi=3600.0)
        clip = {
            "clip_id": str(p.get("clip_id") or f"txt_{uuid.uuid4().hex[:8]}"),
            "track_id": tid,
            "kind": "text",
            "name": str(p.get("name") or text[:32]),
            "asset_id": "",
            "source_path": "",
            "start": round(start, 3),
            "duration": round(dur, 3),
            "source_in": 0.0,
            "source_out": round(dur, 3),
            "source_duration": round(dur, 3),
            "text": text[:500],
            "font_size": int(_float(p.get("font_size") if p.get("font_size") is not None else 44, "font_size", lo=12, hi=160)),
            "color": str(p.get("color") or "#FFFFFF")[:16],
            "bg_color": str(p.get("bg_color") or "#00000099")[:16],
            "align": str(p.get("align") or "center") if str(p.get("align") or "center") in ("left", "center", "right") else "center",
            "bold": bool(p.get("bold", True)),
            "x": _float(p.get("x") if p.get("x") is not None else 0.5, "x", lo=0.05, hi=0.95),
            "y": _float(p.get("y") if p.get("y") is not None else 0.80, "y", lo=0.05, hi=0.95),
            "scale": _float(p.get("scale") if p.get("scale") is not None else 1.0, "scale", lo=0.2, hi=3.0),
            "opacity": _float(p.get("opacity") if p.get("opacity") is not None else 1.0, "opacity", lo=0.0, hi=1.0),
            "volume_db": 0.0,
            "muted": False,
        }
        track["clips"].append(clip)
        _sort_track_clips(track)
        return {"ok": True, "type": ctype, "mutated": True, "clip": copy.deepcopy(clip)}

    if ctype == "add_effect":
        tid = str(p.get("track_id") or "FX1")
        track = find_track(timeline, tid)
        if not track:
            raise CommandError(f"Không tìm thấy track hiệu ứng '{tid}'.")
        _require_unlocked(track)
        if track["kind"] != "effect":
            raise CommandError(f"Track '{tid}' không phải track hiệu ứng.")
        preset_id = str(p.get("preset_id") or "").strip()
        validated_params = validate_effect_params(preset_id, p.get("params") if isinstance(p.get("params"), dict) else None)
        spec = EFFECT_PRESETS[preset_id]
        start = _float(p.get("start") if p.get("start") is not None else 0.0, "start", lo=0.0)
        dur = _float(p.get("duration") if p.get("duration") is not None else 3.0, "duration", lo=0.1, hi=3600.0)
        clip = {
            "clip_id": str(p.get("clip_id") or f"fx_{uuid.uuid4().hex[:8]}"),
            "track_id": tid,
            "kind": "effect",
            "name": str(p.get("name") or spec["name"]),
            "preset_id": preset_id,
            "params": validated_params,
            "asset_id": "",
            "source_path": "",
            "start": round(start, 3),
            "duration": round(dur, 3),
            "source_in": 0.0,
            "source_out": round(dur, 3),
            "source_duration": round(dur, 3),
            "volume_db": 0.0,
            "muted": False,
        }
        track["clips"].append(clip)
        _sort_track_clips(track)
        return {"ok": True, "type": ctype, "mutated": True, "clip": copy.deepcopy(clip)}

    if ctype == "move_clip":
        cid = str(p.get("clip_id") or "")
        src_track, clip = find_clip(timeline, cid)
        if not src_track or not clip:
            raise CommandError(f"Không tìm thấy clip '{cid}'.")
        _require_unlocked(src_track)
        new_start = _float(p.get("start") if p.get("start") is not None else clip["start"], "start", lo=0.0)
        target_tid = str(p.get("target_track_id") or src_track["id"])
        dst_track = find_track(timeline, target_tid)
        if not dst_track:
            raise CommandError(f"Không tìm thấy track đích '{target_tid}'.")
        _require_unlocked(dst_track)
        if not _compatible_track(clip["kind"], dst_track["kind"]):
            raise CommandError(f"Không thể chuyển clip '{clip['kind']}' sang track '{target_tid}' (loại '{dst_track['kind']}').")
        clip["start"] = round(new_start, 3)
        if dst_track["id"] != src_track["id"]:
            src_track["clips"] = [c for c in src_track["clips"] if c["clip_id"] != cid]
            clip["track_id"] = dst_track["id"]
            dst_track["clips"].append(clip)
        _sort_track_clips(dst_track)
        return {"ok": True, "type": ctype, "mutated": True, "clip": copy.deepcopy(clip)}

    if ctype == "trim_clip":
        cid = str(p.get("clip_id") or "")
        track, clip = find_clip(timeline, cid)
        if not track or not clip:
            raise CommandError(f"Không tìm thấy clip '{cid}'.")
        _require_unlocked(track)
        kind = clip["kind"]
        src_dur = float(clip.get("source_duration") or clip.get("duration") or 1.0)
        cur_start = float(clip["start"])
        cur_dur = float(clip["duration"])
        cur_in = float(clip.get("source_in") or 0.0)
        cur_out = float(clip.get("source_out") or (cur_in + cur_dur))

        new_start = _float(p["start"], "start", lo=0.0) if p.get("start") is not None else cur_start
        new_in = _float(p["source_in"], "source_in", lo=0.0) if p.get("source_in") is not None else cur_in
        new_out = _float(p["source_out"], "source_out", lo=0.05) if p.get("source_out") is not None else cur_out

        # If caller trimmed left edge by shifting start without explicit source_in on video/audio:
        if p.get("start") is not None and p.get("source_in") is None and p.get("duration") is not None and kind in ("video", "audio"):
            delta = new_start - cur_start
            new_in = max(0.0, round(cur_in + delta, 4))

        if p.get("duration") is not None and p.get("source_out") is None:
            new_dur = _float(p["duration"], "duration", lo=0.05)
            new_out = round(new_in + new_dur, 4)
        else:
            new_dur = round(new_out - new_in, 4)

        if kind in ("video", "audio"):
            if new_in < 0.0 or new_out > src_dur + 0.05:
                raise CommandError(f"Điểm cắt [{new_in:.2f}s..{new_out:.2f}s] vượt quá độ dài nguồn ({src_dur:.2f}s).")
            new_out = min(new_out, src_dur)
            new_dur = round(new_out - new_in, 4)
        if new_dur < 0.05:
            raise CommandError("Thời lượng clip sau khi cắt phải lớn hơn hoặc bằng 0.05 giây.")

        clip["start"] = round(new_start, 3)
        clip["duration"] = round(new_dur, 3)
        clip["source_in"] = round(new_in, 3)
        clip["source_out"] = round(new_out, 3)
        _sort_track_clips(track)
        return {"ok": True, "type": ctype, "mutated": True, "clip": copy.deepcopy(clip)}

    if ctype == "split_clip":
        cid = str(p.get("clip_id") or "")
        track, clip = find_clip(timeline, cid)
        if not track or not clip:
            raise CommandError(f"Không tìm thấy clip '{cid}'.")
        _require_unlocked(track)
        at_time = _float(p.get("at_time"), "at_time", lo=0.0)
        st = float(clip["start"])
        en = st + float(clip["duration"])
        if not (st + 0.05 < at_time < en - 0.05):
            raise CommandError(f"Playhead ({at_time:.2f}s) phải nằm bên trong clip [{st:.2f}s..{en:.2f}s] (cách hai đầu ít nhất 0.05s).")
        left_dur = round(at_time - st, 3)
        right_dur = round(en - at_time, 3)
        orig_in = float(clip.get("source_in") or 0.0)
        speed = float(clip.get("speed") or 1.0)
        split_src = round(orig_in + left_dur * speed, 3)
        orig_out = float(clip.get("source_out") or (orig_in + float(clip["duration"]) * speed))

        right_clip = copy.deepcopy(clip)
        right_clip["clip_id"] = f"{clip['kind'][:3]}_{uuid.uuid4().hex[:8]}"
        right_clip["start"] = round(at_time, 3)
        right_clip["duration"] = right_dur
        if clip["kind"] in ("video", "audio"):
            right_clip["source_in"] = min(split_src, orig_out)
            right_clip["source_out"] = orig_out
        else:
            right_clip["source_in"] = 0.0
            right_clip["source_out"] = right_dur

        clip["duration"] = left_dur
        if clip["kind"] in ("video", "audio"):
            clip["source_out"] = min(split_src, orig_out)
        else:
            clip["source_out"] = left_dur

        track["clips"].append(right_clip)
        _sort_track_clips(track)
        return {"ok": True, "type": ctype, "mutated": True, "left": copy.deepcopy(clip), "right": copy.deepcopy(right_clip)}

    if ctype == "delete_clips":
        ids = p.get("clip_ids") if isinstance(p.get("clip_ids"), list) else ([p["clip_id"]] if p.get("clip_id") else [])
        ids = [str(i) for i in ids if str(i)]
        if not ids:
            raise CommandError("Chưa chọn clip nào để xóa.")
        targets: list[tuple[dict[str, Any], str]] = []
        for cid in ids:
            t, c = find_clip(timeline, cid)
            if not t or not c:
                raise CommandError(f"Không tìm thấy clip '{cid}'.")
            _require_unlocked(t)
            targets.append((t, cid))
        for t, cid in targets:
            t["clips"] = [c for c in t["clips"] if c["clip_id"] != cid]
        return {"ok": True, "type": ctype, "mutated": True, "deleted": ids}

    if ctype == "ripple_delete":
        ids = p.get("clip_ids") if isinstance(p.get("clip_ids"), list) else ([p["clip_id"]] if p.get("clip_id") else [])
        ids = [str(i) for i in ids if str(i)]
        if not ids:
            raise CommandError("Chưa chọn clip nào để xóa dồn (Ripple Delete).")
        by_track: dict[str, list[dict[str, Any]]] = {}
        for cid in ids:
            t, c = find_clip(timeline, cid)
            if not t or not c:
                raise CommandError(f"Không tìm thấy clip '{cid}'.")
            _require_unlocked(t)
            by_track.setdefault(t["id"], []).append(c)
        for tid, del_clips in by_track.items():
            t = find_track(timeline, tid)
            if not t:
                continue
            # Sort right-to-left so shifting downstream clips never compounds incorrectly
            del_sorted = sorted(del_clips, key=lambda x: float(x.get("start") or 0.0), reverse=True)
            del_set = {x["clip_id"] for x in del_sorted}
            for dc in del_sorted:
                dc_start = float(dc.get("start") or 0.0)
                dc_dur = float(dc.get("duration") or 0.0)
                for rem in t["clips"]:
                    if rem["clip_id"] in del_set:
                        continue
                    rs = float(rem.get("start") or 0.0)
                    if rs >= dc_start + dc_dur - 0.001:
                        rem["start"] = round(max(0.0, rs - dc_dur), 3)
            t["clips"] = [c for c in t["clips"] if c["clip_id"] not in del_set]
            _sort_track_clips(t)
        return {"ok": True, "type": ctype, "mutated": True, "deleted": ids}

    if ctype == "duplicate_clips":
        ids = p.get("clip_ids") if isinstance(p.get("clip_ids"), list) else ([p["clip_id"]] if p.get("clip_id") else [])
        ids = [str(i) for i in ids if str(i)]
        if not ids:
            raise CommandError("Chưa chọn clip nào để nhân bản.")
        offset = p.get("offset_sec")
        created: list[dict[str, Any]] = []
        for cid in ids:
            t, c = find_clip(timeline, cid)
            if not t or not c:
                raise CommandError(f"Không tìm thấy clip '{cid}'.")
            _require_unlocked(t)
            dup = copy.deepcopy(c)
            dup["clip_id"] = f"{c['kind'][:3]}_{uuid.uuid4().hex[:8]}"
            shift = float(offset) if offset is not None else float(c["duration"])
            dup["start"] = round(max(0.0, float(c["start"]) + shift), 3)
            t["clips"].append(dup)
            _sort_track_clips(t)
            created.append(copy.deepcopy(dup))
        return {"ok": True, "type": ctype, "mutated": True, "clips": created}

    if ctype == "paste_clips":
        raw_clips = p.get("clips") if isinstance(p.get("clips"), list) else []
        if not raw_clips:
            raise CommandError("Clipboard chưa có clip nào để dán.")
        at_time = _float(p.get("at_time") if p.get("at_time") is not None else 0.0, "at_time", lo=0.0)
        min_start = min(float(c.get("start") or 0.0) for c in raw_clips)
        created = []
        for c in raw_clips:
            tid = str(c.get("track_id") or "")
            t = find_track(timeline, tid)
            if not t:
                # Fallback to first matching kind track
                kind = str(c.get("kind") or "video")
                t = next((tr for tr in timeline.get("tracks") or [] if _compatible_track(kind, tr["kind"])), None)
            if not t:
                raise CommandError(f"Không tìm thấy track phù hợp để dán clip '{c.get('name', '')}'.")
            _require_unlocked(t)
            dup = copy.deepcopy(c)
            dup["clip_id"] = f"{dup.get('kind', 'clp')[:3]}_{uuid.uuid4().hex[:8]}"
            dup["track_id"] = t["id"]
            dup["start"] = round(max(0.0, at_time + (float(c.get("start") or 0.0) - min_start)), 3)
            t["clips"].append(dup)
            _sort_track_clips(t)
            created.append(copy.deepcopy(dup))
        return {"ok": True, "type": ctype, "mutated": True, "clips": created}

    if ctype == "update_clip":
        cid = str(p.get("clip_id") or "")
        track, clip = find_clip(timeline, cid)
        if not track or not clip:
            raise CommandError(f"Không tìm thấy clip '{cid}'.")
        _require_unlocked(track)
        fields = p.get("fields") if isinstance(p.get("fields"), dict) else {k: v for k, v in p.items() if k != "clip_id"}
        if "name" in fields:
            clip["name"] = str(fields["name"] or clip["name"]).strip()[:120]
        if "volume_db" in fields and fields["volume_db"] is not None:
            clip["volume_db"] = _float(fields["volume_db"], "volume_db", lo=-60.0, hi=12.0)
        if "muted" in fields:
            clip["muted"] = bool(fields["muted"])
        if "x" in fields and fields["x"] is not None:
            clip["x"] = _float(fields["x"], "x", lo=0.0, hi=1.0)
        if "y" in fields and fields["y"] is not None:
            clip["y"] = _float(fields["y"], "y", lo=0.0, hi=1.0)
        if "scale" in fields and fields["scale"] is not None:
            clip["scale"] = _float(fields["scale"], "scale", lo=0.1, hi=4.0)
        if "opacity" in fields and fields["opacity"] is not None:
            clip["opacity"] = _float(fields["opacity"], "opacity", lo=0.0, hi=1.0)
        if "fade_in" in fields and fields["fade_in"] is not None:
            clip["fade_in"] = _float(fields["fade_in"], "fade_in", lo=0.0, hi=10.0)
        if "fade_out" in fields and fields["fade_out"] is not None:
            clip["fade_out"] = _float(fields["fade_out"], "fade_out", lo=0.0, hi=10.0)
        if "speed" in fields and fields["speed"] is not None:
            clip["speed"] = _float(fields["speed"], "speed", lo=0.25, hi=4.0)
        if "duration" in fields and fields["duration"] is not None:
            max_dur = 3600.0
            if clip["kind"] in ("video", "audio"):
                src_dur = float(clip.get("source_duration") or clip["duration"])
                max_dur = max(0.05, src_dur - float(clip.get("source_in") or 0.0))
            nd = _float(fields["duration"], "duration", lo=0.05, hi=max_dur)
            clip["duration"] = round(nd, 3)
            clip["source_out"] = round(float(clip.get("source_in") or 0.0) + nd, 3)
        if clip["kind"] == "text":
            if "text" in fields:
                txt = str(fields["text"] or "").strip()
                if not txt:
                    raise CommandError("Nội dung chữ không được để trống.")
                clip["text"] = txt[:500]
                clip["name"] = txt[:32]
            if "font_size" in fields and fields["font_size"] is not None:
                clip["font_size"] = int(_float(fields["font_size"], "font_size", lo=12, hi=160))
            if "color" in fields and fields["color"]:
                clip["color"] = str(fields["color"])[:16]
            if "bg_color" in fields and fields["bg_color"] is not None:
                clip["bg_color"] = str(fields["bg_color"])[:16]
            if "align" in fields and fields["align"] in ("left", "center", "right"):
                clip["align"] = fields["align"]
            if "bold" in fields:
                clip["bold"] = bool(fields["bold"])
        if clip["kind"] == "effect" and "params" in fields and isinstance(fields["params"], dict):
            clip["params"] = validate_effect_params(clip.get("preset_id", ""), fields["params"])
        return {"ok": True, "type": ctype, "mutated": True, "clip": copy.deepcopy(clip)}

    if ctype == "set_keyframe":
        cid = str(p.get("clip_id") or "")
        track, clip = find_clip(timeline, cid)
        if not track or not clip:
            raise CommandError(f"Không tìm thấy clip '{cid}'.")
        _require_unlocked(track)
        prop = str(p.get("prop") or "opacity").strip()
        if prop not in KEYFRAME_PROPERTIES:
            raise CommandError(f"Thuộc tính keyframe không hỗ trợ: '{prop}'. Hỗ trợ: {', '.join(KEYFRAME_PROPERTIES)}.")
        lo, hi = KEYFRAME_PROPERTIES[prop]
        dur = max(0.05, float(clip.get("duration") or 1.0))
        offset = _float(p.get("offset") if p.get("offset") is not None else 0.0, "offset", lo=0.0, hi=dur)
        val = _float(p.get("value"), "value", lo=lo, hi=hi)
        kfs = [k for k in (clip.get("keyframes") or []) if isinstance(k, dict)]
        # Replace existing keyframe within 20ms on the same property
        kfs = [k for k in kfs if not (k.get("prop") == prop and abs(float(k.get("offset") or 0.0) - offset) <= 0.02)]
        kfs.append({"prop": prop, "offset": round(offset, 3), "value": val})
        kfs.sort(key=lambda k: (str(k.get("prop")), float(k.get("offset") or 0.0)))
        clip["keyframes"] = kfs
        return {"ok": True, "type": ctype, "mutated": True, "clip": copy.deepcopy(clip)}

    if ctype == "remove_keyframe":
        cid = str(p.get("clip_id") or "")
        track, clip = find_clip(timeline, cid)
        if not track or not clip:
            raise CommandError(f"Không tìm thấy clip '{cid}'.")
        _require_unlocked(track)
        prop = str(p.get("prop") or "").strip()
        kfs = [k for k in (clip.get("keyframes") or []) if isinstance(k, dict)]
        if not prop:
            clip["keyframes"] = []
        elif p.get("offset") is None:
            clip["keyframes"] = [k for k in kfs if k.get("prop") != prop]
        else:
            offset = _float(p.get("offset"), "offset", lo=0.0)
            clip["keyframes"] = [
                k for k in kfs if not (k.get("prop") == prop and abs(float(k.get("offset") or 0.0) - offset) <= 0.05)
            ]
        return {"ok": True, "type": ctype, "mutated": True, "clip": copy.deepcopy(clip)}

    if ctype == "remove_leading_silence":
        cid = str(p.get("clip_id") or "")
        if cid:
            track, clip = find_clip(timeline, cid)
        else:
            tid = str(p.get("track_id") or "V1")
            track = find_track(timeline, tid)
            clip = (track["clips"][0] if (track and track.get("clips")) else None)
        if not track or not clip:
            raise CommandError("Không tìm thấy clip để cắt khoảng lặng đầu.")
        _require_unlocked(track)
        thr = float(p.get("threshold_db") if p.get("threshold_db") is not None else -35.0)
        mind = float(p.get("min_silence_sec") if p.get("min_silence_sec") is not None else 0.2)
        silences = detect_media_silences(clip.get("source_path", ""), threshold_db=thr, min_duration=mind)
        cut_sec = 0.0
        cur_in = float(clip.get("source_in") or 0.0)
        cur_out = float(clip.get("source_out") or (cur_in + float(clip["duration"])))
        for s in silences:
            if s["start"] <= cur_in + 0.15 and s["end"] > cur_in + 0.05:
                cut_sec = min(s["end"] - cur_in, max(0.0, (cur_out - cur_in) - 0.15))
                break
        if cut_sec <= 0.05:
            return {"ok": True, "type": ctype, "mutated": False, "trimmed_sec": 0.0, "note": "Không phát hiện khoảng lặng đầu đáng kể."}
        new_in = round(cur_in + cut_sec, 3)
        new_dur = round(max(0.1, cur_out - new_in), 3)
        clip["source_in"] = new_in
        clip["duration"] = new_dur
        return {"ok": True, "type": ctype, "mutated": True, "clip": copy.deepcopy(clip), "trimmed_sec": round(cut_sec, 3)}

    if ctype == "duck_audio":
        duck_db = _float(p.get("duck_db") if p.get("duck_db") is not None else -18.0, "duck_db", lo=-60.0, hi=0.0)
        cid = str(p.get("clip_id") or "")
        changed: list[str] = []
        if cid:
            track, clip = find_clip(timeline, cid)
            if not track or not clip:
                raise CommandError(f"Không tìm thấy clip âm thanh '{cid}'.")
            _require_unlocked(track)
            clip["volume_db"] = duck_db
            changed.append(cid)
        else:
            tid = str(p.get("track_id") or "A2")
            track = find_track(timeline, tid)
            if not track:
                raise CommandError(f"Không tìm thấy track nhạc '{tid}'.")
            _require_unlocked(track)
            track["volume_db"] = duck_db
            for c in track.get("clips") or []:
                c["volume_db"] = duck_db
                changed.append(c["clip_id"])
        return {"ok": True, "type": ctype, "mutated": True, "duck_db": duck_db, "clips_updated": changed}

    if ctype == "add_note":
        tc = _float(p.get("timecode") if p.get("timecode") is not None else 0.0, "timecode", lo=0.0)
        text = str(p.get("text") or "").strip()
        if not text:
            raise CommandError("Nội dung ghi chú không được để trống.")
        note = {
            "note_id": f"note_{uuid.uuid4().hex[:8]}",
            "timecode": round(tc, 3),
            "text": text[:600],
            "author": str(p.get("author") or "user"),
            "resolved": False,
            "draft_id": str(p.get("draft_id") or ""),
            "created_at": round(float(p.get("created_at") or __import__("time").time()), 3),
        }
        if notes is not None:
            notes.append(note)
        return {"ok": True, "type": ctype, "mutated": True, "note": note}

    raise CommandError(f"Chưa xử lý lệnh '{ctype}'.")
