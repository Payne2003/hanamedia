"""Bộ lệnh sửa timeline dạng JSON — dùng chung cho giao diện, API `/api/editor/ops` và Agent CLI (Codex / Claude Code).

Agent không bao giờ chạy lệnh shell để sửa video: nó chỉ ghi danh sách thao tác (edit_ops.json), app kiểm tra từng thao tác
rồi áp vào timeline. Cả lô áp kiểu "tất cả hoặc không" và chỉ chiếm 1 bước Undo.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .inputs import AUDIO_EXTS, VIDEO_EXTS
from .timeline import MultitrackTimeline

MAX_OPS = 200

# Mô tả từng thao tác (dùng cho tài liệu gửi Agent và để báo lỗi rõ ràng)
OP_SPECS: dict[str, dict[str, Any]] = {
    "trim": {"required": ["clip_id"], "optional": ["source_in", "source_out"],
             "doc": "Cắt đầu / đuôi clip: source_in, source_out là giây tính trên file nguồn."},
    "split": {"required": ["clip_id", "at"], "optional": [],
              "doc": "Tách clip tại `at` giây tính từ đầu đoạn đang dùng của clip."},
    "replace": {"required": ["clip_id", "source"], "optional": ["source_in", "source_out"],
                "doc": "Thay nguồn clip bằng video khác: `source` là tên file trong video_catalog hoặc đường dẫn đầy đủ."},
    "move_scene": {"required": ["scene_id", "index"], "optional": [],
                   "doc": "Dời cả cảnh (hình + B-roll + thoại + nhạc) tới vị trí `index` (0 = đầu phim)."},
    "delete_clip": {"required": ["clip_id"], "optional": [],
                    "doc": "Xóa 1 clip (các clip sau dồn lên)."},
    "delete_scene": {"required": ["scene_id"], "optional": [],
                     "doc": "Xóa cả cảnh: hình, B-roll, thoại, nhạc, âm gốc của cảnh đó."},
    "speed": {"required": ["clip_id", "factor"], "optional": [],
              "doc": "Đổi tốc độ clip hình, factor 0.5–2.0 (1.0 = bình thường)."},
    "freeze": {"required": ["clip_id", "seconds"], "optional": [],
               "doc": "Giữ khung hình cuối của clip thêm `seconds` giây (0–10)."},
    "transition": {"required": ["clip_id", "type"], "optional": [],
                   "doc": "Chuyển cảnh vào clip: hard_cut | fade_from_black | dip_to_black."},
    "track": {"required": ["track_id"], "optional": ["muted", "solo", "volume_db"],
              "doc": "Bật / tắt tiếng, solo, âm lượng (dB, -60…12) cả track V1–V3, A1–A4."},
    "gain": {"required": ["clip_id", "db"], "optional": [],
             "doc": "Âm lượng riêng 1 clip âm thanh (A1–A4), dB -60…12."},
    "add_audio": {"required": ["track_id", "source", "scene_id"], "optional": ["offset", "source_in", "duration", "gain_db"],
                  "doc": "Thêm SFX (A4) hoặc nhạc (A2) vào cảnh, `offset` giây tính từ đầu cảnh."},
}

# Thao tác cấp dự án (service xử lý trước các thao tác timeline)
PROJECT_OPS: dict[str, dict[str, Any]] = {
    "replan": {"optional": ["mode", "trim_preset", "allow_transitions", "allow_freeze_frame", "allow_speed_adjust",
                            "allow_reuse", "original_audio_mode", "ducking_db", "music_gain_db", "character_refs"],
               "doc": "Lập lại toàn bộ kế hoạch dựng (EDL + timeline) với tùy chọn mới. Chỉ được là thao tác ĐẦU TIÊN."},
}


class OpError(ValueError):
    pass


def _num(op: dict[str, Any], key: str, *, default: float | None = None) -> float | None:
    if key not in op or op[key] is None:
        return default
    try:
        return float(op[key])
    except (TypeError, ValueError):
        raise OpError(f"`{key}` phải là số.") from None


def validate_ops(ops: Any) -> list[dict[str, Any]]:
    if isinstance(ops, dict) and isinstance(ops.get("ops"), list):
        ops = ops["ops"]
    if not isinstance(ops, list):
        raise OpError("Danh sách thao tác phải là mảng JSON (hoặc {\"ops\": [...]}).")
    if not ops:
        raise OpError("Danh sách thao tác trống.")
    if len(ops) > MAX_OPS:
        raise OpError(f"Tối đa {MAX_OPS} thao tác mỗi lần.")
    out = []
    for n, op in enumerate(ops, 1):
        if not isinstance(op, dict):
            raise OpError(f"Thao tác #{n} không phải object JSON.")
        name = str(op.get("op") or "")
        if name in PROJECT_OPS:
            if n != 1:
                raise OpError(f"Thao tác #{n} `{name}` chỉ được đặt đầu danh sách.")
            out.append(op)
            continue
        spec = OP_SPECS.get(name)
        if not spec:
            raise OpError(f"Thao tác #{n}: `{name or '(trống)'}` không hỗ trợ. Có: {', '.join(list(OP_SPECS) + list(PROJECT_OPS))}.")
        missing = [k for k in spec["required"] if op.get(k) in (None, "")]
        if missing:
            raise OpError(f"Thao tác #{n} `{name}` thiếu: {', '.join(missing)}.")
        out.append(op)
    return out


def apply_ops(
    tl: MultitrackTimeline,
    ops: list[dict[str, Any]],
    *,
    resolve_media: Callable[[str, frozenset[str]], tuple[str, float]],
) -> list[str]:
    """Áp lô thao tác (đã validate) lên timeline. Lỗi ở bất kỳ thao tác nào → khôi phục nguyên trạng và báo lỗi."""
    done: list[str] = []
    tl.begin_batch()
    try:
        for n, op in enumerate(ops, 1):
            name = op["op"]
            if name in PROJECT_OPS:
                continue
            try:
                done.append(_apply_one(tl, op, resolve_media))
            except (KeyError, ValueError, TypeError) as exc:
                raise OpError(f"Thao tác #{n} `{name}`: {str(exc).strip(chr(39))}") from None
    except Exception:
        tl.end_batch(rollback=True)
        raise
    tl.end_batch()
    return done


def _apply_one(tl: MultitrackTimeline, op: dict[str, Any], resolve_media) -> str:
    name = op["op"]
    if name == "trim":
        tl.trim_clip(op["clip_id"], source_in=_num(op, "source_in"), source_out=_num(op, "source_out"))
        return f"Trim {op['clip_id']}"
    if name == "split":
        tl.split_clip(op["clip_id"], float(_num(op, "at")))
        return f"Tách {op['clip_id']} tại {op['at']}s"
    if name == "replace":
        tid, _i, clip = tl._find_clip(op["clip_id"])
        exts = VIDEO_EXTS if tid in ("V1", "V2", "V3") else AUDIO_EXTS
        path, media_dur = resolve_media(str(op["source"]), exts)
        src_in = _num(op, "source_in", default=0.0) or 0.0
        src_out = _num(op, "source_out")
        if src_out is None:
            want = max(0.2, float(clip["timeline_out"]) - float(clip["timeline_in"]))
            src_out = src_in + want
        if media_dur > 0:
            if src_in >= media_dur - 0.1:
                raise OpError(f"source_in {src_in}s vượt quá độ dài file ({media_dur:.2f}s).")
            src_out = min(src_out, media_dur)
        tl.replace_clip(op["clip_id"], path, source_in=src_in, source_out=src_out)
        return f"Thay {op['clip_id']} → {Path(path).name}"
    if name == "move_scene":
        tl.move_scene(str(op["scene_id"]), int(_num(op, "index")))
        return f"Dời cảnh {op['scene_id']} tới vị trí {op['index']}"
    if name == "delete_clip":
        tl.ripple_delete(op["clip_id"])
        return f"Xóa clip {op['clip_id']}"
    if name == "delete_scene":
        tl.delete_scene(str(op["scene_id"]))
        return f"Xóa cảnh {op['scene_id']}"
    if name == "speed":
        tl.set_clip_timing(op["clip_id"], speed_factor=_num(op, "factor"))
        return f"Tốc độ {op['clip_id']} = {op['factor']}x"
    if name == "freeze":
        tl.set_clip_timing(op["clip_id"], freeze_tail_sec=_num(op, "seconds"))
        return f"Giữ khung cuối {op['clip_id']} {op['seconds']}s"
    if name == "transition":
        tl.set_transition(op["clip_id"], str(op["type"]))
        return f"Chuyển cảnh {op['clip_id']} = {op['type']}"
    if name == "track":
        muted = op.get("muted")
        solo = op.get("solo")
        tl.set_track_control(str(op["track_id"]), muted=None if muted is None else bool(muted),
                             solo=None if solo is None else bool(solo), volume_db=_num(op, "volume_db"))
        return f"Track {op['track_id']}"
    if name == "gain":
        tl.set_clip_gain(op["clip_id"], float(_num(op, "db")))
        return f"Âm lượng {op['clip_id']} = {op['db']} dB"
    if name == "add_audio":
        path, media_dur = resolve_media(str(op["source"]), AUDIO_EXTS)
        src_in = _num(op, "source_in", default=0.0) or 0.0
        dur = _num(op, "duration", default=None)
        if dur is None:
            dur = max(0.1, (media_dur - src_in) if media_dur > 0 else 2.0)
        if media_dur > 0:
            dur = min(dur, max(0.1, media_dur - src_in))
        tl.add_audio_clip(str(op["track_id"]), path, scene_id=str(op["scene_id"]), offset_sec=_num(op, "offset", default=0.0) or 0.0,
                          source_in=src_in, duration_sec=dur, gain_db=_num(op, "gain_db", default=-10.0))
        return f"Thêm {Path(path).name} vào {op['track_id']} cảnh {op['scene_id']}"
    raise OpError(f"Thao tác không hỗ trợ: {name}")


def ops_reference() -> str:
    """Bảng thao tác dạng Markdown cho tài liệu Agent."""
    lines = []
    for name, spec in {**OP_SPECS, **PROJECT_OPS}.items():
        req = ", ".join(spec.get("required", [])) or "—"
        opt = ", ".join(spec.get("optional", [])) or "—"
        lines.append(f"- `{name}` — bắt buộc: {req}; tùy chọn: {opt}. {spec['doc']}")
    return "\n".join(lines)
