"""AI Video Quality Control (4-Layer QC Engine).

Verifies exported video & timeline across 4 independent layers:
1. Visual QC    — Black frames (`blackdetect`), unexpected frozen frames (`freezedetect`),
                  resolution, aspect ratio, FPS, timeline gaps, duplicate clips.
2. Narrative QC — Scene coverage, missing scenes, repeated clips, chapter order, MISSING ASSET check.
3. Audio QC     — Audio stream presence, peak clipping (`volumedetect`), integrated loudness (`ebur128`),
                  unexpected long silence, A/V duration sync error.
4. Export QC    — Output file exists, readable, non-zero valid duration, expected resolution/codec/streams.

If any CRITICAL issue is detected, `passed` is False and the project MUST NOT be auto-marked completed.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .. import video_tools
from .video_assets import _probe_video_full


def _check_black_and_freeze(path: Path) -> dict[str, Any]:
    exe = video_tools.ffmpeg()
    res = video_tools.run(
        [
            exe, "-hide_banner", "-i", str(path),
            "-vf", "blackdetect=d=0.4:pix_th=0.05,freezedetect=n=-60dB:d=3.0",
            "-an", "-f", "null", "-",
        ],
        timeout=180,
    )
    err = res.stderr or ""
    blacks = [
        {"start": float(m.group(1)), "end": float(m.group(2)), "duration": float(m.group(3))}
        for m in re.finditer(r"black_start:([0-9.]+)\s+black_end:([0-9.]+)\s+black_duration:([0-9.]+)", err)
    ]
    freezes = [
        {"start": float(m.group(1)), "duration": float(m.group(2))}
        for m in re.finditer(r"freeze_start:\s*([0-9.]+).*?freeze_duration:\s*([0-9.]+)", err, re.S)
    ]
    return {"black_segments": blacks, "freeze_segments": freezes}


def _check_audio_qc(path: Path) -> dict[str, Any]:
    exe = video_tools.ffmpeg()
    res = video_tools.run(
        [
            exe, "-hide_banner", "-nostats", "-i", str(path),
            "-af", "volumedetect,ebur128=peak=true,silencedetect=noise=-45dB:d=2.5",
            "-vn", "-f", "null", "-",
        ],
        timeout=180,
    )
    err = res.stderr or ""
    max_v = re.search(r"max_volume:\s*(-?[0-9.]+)\s*dB", err)
    lufs_m = re.search(r"Integrated loudness:\s*\n\s*I:\s*(-?[0-9.]+)\s*LUFS", err)
    tp_m = re.search(r"True peak:\s*\n\s*Peak:\s*(-?[0-9.]+)\s*dBFS", err)
    silences = [
        {"start": float(m.group(1)), "end": float(m.group(2)), "duration": float(m.group(3))}
        for m in re.finditer(r"silence_start:\s*([0-9.]+).*?silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", err, re.S)
    ]
    max_db = float(max_v.group(1)) if max_v else -99.0
    lufs = float(lufs_m.group(1)) if lufs_m else -70.0
    true_peak = float(tp_m.group(1)) if tp_m else max_db
    return {
        "max_volume_db": round(max_db, 2),
        "integrated_lufs": round(lufs, 2),
        "true_peak_dbtp": round(true_peak, 2),
        "clipping": true_peak > -0.1,
        "long_silences": silences,
    }


def _video_sequence(timeline_state: dict[str, Any] | None) -> list[dict[str, Any]]:
    """V1 + V2 theo thứ tự timeline (B-roll nối tiếp, không phải khoảng trống)."""
    tracks = (timeline_state or {}).get("tracks") or {}
    items = []
    for order, tid in enumerate(("V1", "V2")):
        for pos, c in enumerate((tracks.get(tid) or {}).get("clips") or []):
            items.append((float(c.get("timeline_in") or 0.0), order, pos, c))
    items.sort(key=lambda it: it[:3])
    return [it[3] for it in items]


def run_video_qc(
    output_path: str | Path,
    *,
    timeline_state: dict[str, Any] | None = None,
    expected_width: int | None = None,
    expected_height: int | None = None,
    expected_aspect: str | None = None,
    expected_scenes: int | None = None,
    target_lufs: float = -14.0,
) -> dict[str, Any]:
    """Run all 4 QC layers and produce a structured QC Report."""
    target = Path(output_path).expanduser().resolve()
    critical_issues: list[str] = []
    warnings: list[str] = []

    # 1. Export QC
    exists = target.is_file()
    size_bytes = target.stat().st_size if exists else 0
    meta = _probe_video_full(target) if exists else {"corrupted": True, "error": "File xuất không tồn tại."}
    export_qc = {
        "file_exists": exists,
        "size_bytes": size_bytes,
        "readable": exists and not meta.get("corrupted"),
        "duration": meta.get("duration", 0.0),
        "width": meta.get("width", 0),
        "height": meta.get("height", 0),
        "fps": meta.get("fps", 0.0),
        "aspect_ratio": meta.get("aspect_ratio", "unknown"),
        "codec": meta.get("codec", ""),
        "has_video_stream": exists and not meta.get("corrupted"),
        "has_audio_stream": bool(meta.get("has_audio")),
    }
    if not exists or size_bytes == 0:
        critical_issues.append("EXPORT_CRITICAL: File video xuất không tồn tại hoặc có kích thước 0 byte.")
    elif meta.get("corrupted"):
        critical_issues.append(f"EXPORT_CRITICAL: File video không đọc được ({meta.get('error')}).")
    if expected_width and export_qc["width"] and export_qc["width"] != expected_width:
        warnings.append(f"EXPORT_WARN: Chiều rộng thực tế {export_qc['width']} khác mục tiêu {expected_width}.")
    if expected_height and export_qc["height"] and export_qc["height"] != expected_height:
        warnings.append(f"EXPORT_WARN: Chiều cao thực tế {export_qc['height']} khác mục tiêu {expected_height}.")
    if expected_aspect and export_qc["aspect_ratio"] not in (expected_aspect, "unknown"):
        warnings.append(f"EXPORT_WARN: Tỷ lệ khung hình thực tế {export_qc['aspect_ratio']} khác mục tiêu {expected_aspect}.")

    # 2. Visual QC
    bf = _check_black_and_freeze(target) if export_qc["readable"] else {"black_segments": [], "freeze_segments": []}
    gaps: list[dict[str, float]] = []
    duplicate_clips: list[str] = []
    video_seq = _video_sequence(timeline_state)
    voice_overlaps: list[dict[str, Any]] = []
    if timeline_state:
        prev_end = 0.0
        seen_src: set[str] = set()
        for c in video_seq:
            t_in = float(c.get("timeline_in") or 0.0)
            t_out = float(c.get("timeline_out") or 0.0)
            if t_in - prev_end > 0.15:
                gaps.append({"start": round(prev_end, 3), "end": round(t_in, 3)})
            prev_end = max(prev_end, t_out)
            src = str(c.get("source") or "")
            if src:
                if src in seen_src:
                    duplicate_clips.append(Path(src).name)
                seen_src.add(src)
        a1 = sorted(((timeline_state.get("tracks") or {}).get("A1") or {}).get("clips") or [],
                    key=lambda c: float(c.get("timeline_in") or 0.0))
        for a, b in zip(a1, a1[1:]):
            overlap = float(a.get("timeline_out") or 0.0) - float(b.get("timeline_in") or 0.0)
            if overlap > 0.15 and a.get("scene_id") != b.get("scene_id"):
                voice_overlaps.append({"scene_a": a.get("scene_id"), "scene_b": b.get("scene_id"), "overlap_sec": round(overlap, 3)})
    visual_qc = {
        "black_segments": bf["black_segments"],
        "freeze_segments": bf["freeze_segments"],
        "timeline_gaps": gaps,
        "voice_overlaps": voice_overlaps,
        "duplicate_clips": duplicate_clips,
        "resolution": f"{export_qc['width']}x{export_qc['height']}",
        "fps": export_qc["fps"],
        "aspect_ratio": export_qc["aspect_ratio"],
    }
    if any(b["duration"] >= 2.0 for b in bf["black_segments"]):
        warnings.append("VISUAL_WARN: Phát hiện đoạn màn hình đen kéo dài >= 2 giây.")
    if bf["freeze_segments"]:
        warnings.append(f"VISUAL_WARN: Phát hiện {len(bf['freeze_segments'])} đoạn khung hình đứng yên >= 3 giây.")
    if voice_overlaps:
        warnings.append(f"AUDIO_WARN: Lời thoại {len(voice_overlaps)} chỗ chồng lên cảnh sau (hình cảnh đã bị cắt ngắn hơn thoại).")
    if gaps:
        critical_issues.append(f"VISUAL_CRITICAL: Timeline có {len(gaps)} khoảng trống (gap) chưa lấp đầy.")

    # 3. Narrative QC
    missing_assets: list[str] = []
    scene_ids_present: list[str] = []
    chapter_out_of_order = False
    if timeline_state:
        last_ch = 0
        for c in video_seq:
            sid = str(c.get("scene_id") or "")
            if sid:
                scene_ids_present.append(sid)
            if c.get("status") == "MISSING ASSET" or not c.get("source"):
                missing_assets.append(sid or c.get("clip_id", "unknown"))
            ch = int(c.get("chapter") or 1)
            if ch < last_ch:
                chapter_out_of_order = True
            last_ch = max(last_ch, ch)
    narrative_qc = {
        "scenes_present": len(set(scene_ids_present)),
        "expected_scenes": expected_scenes,
        "missing_assets": missing_assets,
        "duplicate_clips": duplicate_clips,
        "chapter_order_valid": not chapter_out_of_order,
    }
    if missing_assets:
        critical_issues.append(f"NARRATIVE_CRITICAL: Có {len(missing_assets)} cảnh đang thiếu tài nguyên (MISSING ASSET): {', '.join(missing_assets[:5])}.")
    if chapter_out_of_order:
        warnings.append("NARRATIVE_WARN: Thứ tự chương trên timeline không tăng dần.")
    if expected_scenes and narrative_qc["scenes_present"] < expected_scenes:
        warnings.append(f"NARRATIVE_WARN: Timeline có {narrative_qc['scenes_present']}/{expected_scenes} cảnh so với kịch bản.")

    # 4. Audio QC
    if export_qc["readable"] and export_qc["has_audio_stream"]:
        audio_qc = _check_audio_qc(target)
        audio_qc["has_audio"] = True
        if audio_qc["clipping"]:
            warnings.append(f"AUDIO_WARN: True peak đạt {audio_qc['true_peak_dbtp']} dBTP (có nguy cơ clipping).")
        if audio_qc["integrated_lufs"] > -60.0 and abs(audio_qc["integrated_lufs"] - target_lufs) > 4.0:
            warnings.append(
                f"AUDIO_WARN: Độ lớn âm thanh tích hợp {audio_qc['integrated_lufs']} LUFS lệch >4 LU so với mục tiêu {target_lufs} LUFS."
            )
    else:
        audio_qc = {"has_audio": False, "clipping": False, "integrated_lufs": -70.0, "true_peak_dbtp": -99.0, "long_silences": []}
        if export_qc["readable"]:
            critical_issues.append("AUDIO_CRITICAL: File video thành phẩm không có luồng âm thanh (Audio Stream).")

    # Sync check against timeline total duration
    sync_error_sec = 0.0
    if timeline_state and export_qc["readable"]:
        tl_end = 0.0
        for c in video_seq:
            tl_end = max(tl_end, float(c.get("timeline_out") or 0.0))
        if tl_end > 0.1:
            sync_error_sec = round(abs(export_qc["duration"] - tl_end), 3)
            if sync_error_sec > 1.5:
                warnings.append(f"AUDIO_SYNC_WARN: Thời lượng xuất ({export_qc['duration']:.2f}s) lệch {sync_error_sec:.2f}s so với timeline ({tl_end:.2f}s).")
    audio_qc["av_sync_error_sec"] = sync_error_sec

    passed = len(critical_issues) == 0
    return {
        "passed": passed,
        "status": "PASSED" if passed else "FAILED_CRITICAL",
        "can_mark_completed": passed,
        "critical_issues": critical_issues,
        "warnings": warnings,
        "export_qc": export_qc,
        "visual_qc": visual_qc,
        "narrative_qc": narrative_qc,
        "audio_qc": audio_qc,
    }
