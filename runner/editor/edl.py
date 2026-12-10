"""AI Video Editing Agent — Edit Decision List (EDL) & Smart Trim Engine.

Supports 5 Editing Modes:
1. `strict_script` — Preserve locked scene order & target timeline durations.
2. `voice_driven`  — Cut points driven by voiceover content & speech duration.
3. `music_driven`  — Snap cut points cleanly onto detected music beats.
4. `hybrid`        — Prioritize voiceover content, snapping gently to nearby beats & emotion.
5. `documentary`   — Default hard cuts, strict continuity, pacing & subject accuracy.

Supports Source Trim Presets:
- `muse`:        10s source clip → use first 8.0s by default (configurable).
- `flow_veo`:    8s source clip → use up to 8.0s.
- `custom`:      User-defined max/min clip duration and trim bounds.

Every EDL entry includes all 17 required fields:
scene_id, source_video, source_in, source_out, timeline_in, timeline_out,
voiceover_file, voiceover_in, voiceover_out, music_track, music_in, music_out,
transition, audio_gain, ducking, reason_for_selection, confidence_score.
"""
from __future__ import annotations

from typing import Any

from .music_analysis import MusicAnalysisService

EDITING_MODES = ("strict_script", "voice_driven", "music_driven", "hybrid", "documentary")

TRIM_PRESETS: dict[str, dict[str, Any]] = {
    "muse": {"label": "Muse (10s nguồn → dùng 8s đầu)", "expected_source_sec": 10.0, "default_use_sec": 8.0, "trim_start": 0.0},
    "flow_veo": {"label": "Google Flow / Veo (8s nguồn)", "expected_source_sec": 8.0, "default_use_sec": 8.0, "trim_start": 0.0},
    "custom": {"label": "Tùy chỉnh theo dự án", "expected_source_sec": None, "default_use_sec": None, "trim_start": 0.0},
}


def _nearest_beat(target_time: float, beats: list[float], max_shift: float = 0.35) -> float:
    if not beats:
        return target_time
    closest = min(beats, key=lambda b: abs(b - target_time))
    return closest if abs(closest - target_time) <= max_shift else target_time


def _choose_trim_window(
    clip: dict[str, Any],
    desired_dur: float,
    *,
    preset: str = "custom",
    custom_trim_max: float | None = None,
) -> tuple[float, float]:
    """Select natural in/out window on a source clip without cutting mid-action when shot boundaries exist."""
    source_dur = max(0.2, float(clip.get("duration") or desired_dur))
    preset_cfg = TRIM_PRESETS.get(preset, TRIM_PRESETS["custom"])
    usable_max = source_dur
    if preset == "muse" and source_dur >= 9.0:
        usable_max = min(source_dur, float(preset_cfg["default_use_sec"]))
    elif preset == "flow_veo" and source_dur >= 7.8:
        usable_max = min(source_dur, float(preset_cfg["default_use_sec"]))
    elif custom_trim_max and custom_trim_max > 0.5:
        usable_max = min(source_dur, float(custom_trim_max))

    src_in = 0.0
    if usable_max <= desired_dur:
        return round(src_in, 3), round(usable_max, 3)

    # Video longer than voiceover: prefer stopping near a detected shot boundary if one lies close to desired_dur
    cuts = [float(c) for c in (clip.get("shot_boundaries") or []) if 0.5 < float(c) <= usable_max]
    for cut in cuts:
        if abs(cut - desired_dur) <= 0.65:
            return round(src_in, 3), round(cut, 3)
    return round(src_in, 3), round(min(usable_max, desired_dur), 3)


def generate_edl(
    *,
    alignments: list[dict[str, Any]],
    match_report: dict[str, Any],
    music_report: dict[str, Any] | None = None,
    mode: str = "documentary",
    trim_preset: str = "custom",
    custom_trim_max: float | None = None,
    allow_transitions: bool = False,
    allow_freeze_frame: bool = False,
    allow_speed_adjust: bool = False,
    lock_timeline_duration: bool = False,
    target_project_duration: float | None = None,
    voice_gain_db: float = 0.0,
    music_gain_db: float = -16.0,
    ducking_db: float = -12.0,
    original_audio_mode: str = "mute",
) -> dict[str, Any]:
    """Generate a full, editable Edit Decision List before any render happens."""
    edit_mode = mode if mode in EDITING_MODES else "documentary"
    tracks = list((music_report or {}).get("tracks") or [])
    match_by_scene = {m["scene_id"]: m for m in (match_report or {}).get("matches") or []}

    entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    timeline_cursor = 0.0
    music_cursor_by_track: dict[str, float] = {}
    chapter_track_map: dict[int, dict[str, Any] | None] = {}

    for idx, aln in enumerate(alignments):
        sid = aln["scene_id"]
        chapter = int(aln.get("chapter") or 1)
        has_voice = bool(aln.get("voice_file"))
        desired_dur = max(0.5, float(aln.get("duration") or 6.0))

        # Select chapter background music track from user-supplied tracks only
        if chapter not in chapter_track_map:
            chapter_track_map[chapter] = MusicAnalysisService.recommend_for_chapter(
                tracks, has_dense_voiceover=has_voice
            )
        m_track = chapter_track_map[chapter]
        m_path = m_track["path"] if m_track else ""
        beats = list((m_track or {}).get("beat_positions") or [])

        # Snap target cut point to beat in music_driven / hybrid modes (never breaking locked timeline)
        if not lock_timeline_duration and beats and edit_mode in ("music_driven", "hybrid"):
            max_shift = 0.45 if edit_mode == "music_driven" else 0.22
            snapped_end = _nearest_beat(timeline_cursor + desired_dur, beats, max_shift=max_shift)
            if snapped_end - timeline_cursor >= 0.5:
                desired_dur = round(snapped_end - timeline_cursor, 3)

        match = match_by_scene.get(sid) or {}
        selected = match.get("selected_clip")
        broll_clips = list(match.get("broll_clips") or [])

        # Default hard cut for documentary / strict_script; optional dissolve only if explicitly allowed
        if idx == 0:
            transition = "none"
        elif edit_mode in ("documentary", "strict_script") or not allow_transitions:
            transition = "hard_cut"
        else:
            transition = "dip_to_black"  # mờ qua đen 0,35s (render hỗ trợ thật)

        if not selected:
            t_in = round(timeline_cursor, 3)
            t_out = round(timeline_cursor + desired_dur, 3)
            m_in, m_out = _advance_music(m_track, desired_dur, music_cursor_by_track)
            warnings.append(f"{sid}: MISSING ASSET — cần chọn clip thay thế hoặc thêm video vào thư mục.")
            entries.append({
                "entry_id": f"EDL_{len(entries) + 1:03d}",
                "scene_id": sid,
                "chapter": chapter,
                "track": "V1",
                "status": "MISSING ASSET",
                "source_video": "",
                "source_duration": 0.0,
                "source_in": 0.0,
                "source_out": 0.0,
                "selected_clip_duration": 0.0,
                "timeline_in": t_in,
                "timeline_out": t_out,
                "timeline_duration": round(t_out - t_in, 3),
                "voiceover_file": aln.get("voice_file", ""),
                "voiceover_in": float(aln.get("voice_start", 0.0)),
                "voiceover_out": float(aln.get("voice_end", 0.0)),
                "voiceover_duration": round(max(0.0, float(aln.get("voice_end", 0.0)) - float(aln.get("voice_start", 0.0))), 3),
                "music_track": m_path,
                "music_in": m_in,
                "music_out": m_out,
                "transition": transition,
                "audio_gain": {"voice_db": voice_gain_db, "music_db": music_gain_db, "original_mode": original_audio_mode},
                "ducking": {"enabled": has_voice and bool(m_path), "reduction_db": ducking_db},
                "speed_factor": 1.0,
                "freeze_tail_sec": 0.0,
                "reason_for_selection": match.get("reason") or "MISSING ASSET",
                "confidence_score": 0.0,
            })
            timeline_cursor = t_out
            continue

        src_in, src_out = _choose_trim_window(
            selected, desired_dur, preset=trim_preset, custom_trim_max=custom_trim_max
        )
        clip_used = round(src_out - src_in, 3)
        remaining = round(desired_dur - clip_used, 3)
        speed_factor = 1.0
        freeze_tail = 0.0
        extra_note = ""

        # Voiceover longer than video:
        # 1. Try B-roll clips first; 2. Optional gentle speed adjust; 3. Optional freeze frame; 4. Flag asset shortage.
        sub_segments: list[tuple[dict[str, Any], float, float, float, float, str]] = []
        if remaining > 0.35 and broll_clips:
            sub_segments.append((selected, src_in, src_out, clip_used, 1.0, match.get("reason", "")))
            rem = remaining
            for br in broll_clips:
                if rem <= 0.15:
                    break
                br_dur = min(rem, float(br.get("duration") or rem))
                sub_segments.append((
                    {"path": br["clip_path"], "name": br["clip_name"], "duration": br["duration"]},
                    0.0,
                    round(br_dur, 3),
                    round(br_dur, 3),
                    1.0,
                    f"B-roll bổ sung thời lượng cho {sid} ({br['clip_name']}).",
                ))
                rem = round(rem - br_dur, 3)
            if rem > 0.35:
                warnings.append(f"{sid}: Lời thoại dài hơn tổng clip + B-roll {rem:.1f}s.")
                # Keep timeline aligned to voiceover on last segment if freeze/speed permitted
                if allow_freeze_frame:
                    freeze_tail = rem
                    extra_note = f" (giữ khung hình cuối {rem:.1f}s theo cấu hình cho phép)"
                    last = sub_segments[-1]
                    sub_segments[-1] = (last[0], last[1], last[2], round(last[3] + rem, 3), last[4], last[5] + extra_note)
        else:
            if remaining > 0.35:
                if allow_speed_adjust and clip_used / desired_dur >= 0.72:
                    speed_factor = round(clip_used / desired_dur, 3)
                    extra_note = f" (giảm tốc nhẹ {speed_factor}x theo cấu hình cho phép)"
                elif allow_freeze_frame:
                    freeze_tail = remaining
                    extra_note = f" (giữ khung hình cuối {remaining:.1f}s theo cấu hình cho phép)"
                else:
                    warnings.append(
                        f"{sid}: Lời thoại ({desired_dur:.1f}s) dài hơn video ({clip_used:.1f}s) {remaining:.1f}s — thiếu clip bổ sung."
                    )
            # Thời lượng trên timeline phải đúng bằng đoạn hình thật render ra (nguồn / tốc độ + giữ khung cuối)
            tl_seg_dur = (clip_used / speed_factor) + freeze_tail
            sub_segments.append((selected, src_in, src_out, round(tl_seg_dur, 3), speed_factor, match.get("reason", "") + extra_note))

        vo_cursor = float(aln.get("voice_start", 0.0))
        vo_end_all = float(aln.get("voice_end", 0.0))
        for seg_idx, (seg_clip, s_in, s_out, tl_dur, spd, reason) in enumerate(sub_segments):
            t_in = round(timeline_cursor, 3)
            t_out = round(timeline_cursor + tl_dur, 3)
            m_in, m_out = _advance_music(m_track, tl_dur, music_cursor_by_track)
            v_in = round(vo_cursor, 3) if has_voice else 0.0
            v_out = round(min(vo_end_all, vo_cursor + tl_dur), 3) if has_voice else 0.0
            vo_cursor = v_out
            is_last = seg_idx == len(sub_segments) - 1
            entries.append({
                "entry_id": f"EDL_{len(entries) + 1:03d}",
                "scene_id": sid,
                "chapter": chapter,
                "track": "V1" if seg_idx == 0 else "V2",
                "status": "OK",
                "source_video": seg_clip["path"],
                "source_duration": round(float(seg_clip.get("duration") or (s_out - s_in)), 3),
                "source_in": s_in,
                "source_out": s_out,
                "selected_clip_duration": round(s_out - s_in, 3),
                "timeline_in": t_in,
                "timeline_out": t_out,
                "timeline_duration": round(t_out - t_in, 3),
                "voiceover_file": aln.get("voice_file", ""),
                "voiceover_in": v_in,
                "voiceover_out": v_out,
                "voiceover_duration": round(max(0.0, v_out - v_in), 3),
                "music_track": m_path,
                "music_in": m_in,
                "music_out": m_out,
                "transition": transition if seg_idx == 0 else "hard_cut",
                "audio_gain": {"voice_db": voice_gain_db, "music_db": music_gain_db, "original_mode": original_audio_mode},
                "ducking": {"enabled": has_voice and bool(m_path), "reduction_db": ducking_db},
                "speed_factor": spd,
                "freeze_tail_sec": round(freeze_tail, 3) if is_last else 0.0,
                "reason_for_selection": reason,
                "confidence_score": round(float(match.get("score") or 0.0), 3),
            })
            timeline_cursor = t_out

    if lock_timeline_duration and target_project_duration and abs(timeline_cursor - target_project_duration) > 0.5:
        warnings.append(
            f"Dự án khóa thời lượng {target_project_duration:.1f}s nhưng tổng EDL hiện tại là {timeline_cursor:.1f}s (không tự ý ép cắt/kéo)."
        )

    return {
        "mode": edit_mode,
        "trim_preset": trim_preset,
        "lock_timeline_duration": bool(lock_timeline_duration),
        "target_project_duration": target_project_duration,
        "total_duration": round(timeline_cursor, 3),
        "entry_count": len(entries),
        "missing_count": sum(1 for e in entries if e["status"] == "MISSING ASSET"),
        "warnings": warnings,
        "entries": entries,
    }


def _advance_music(
    track: dict[str, Any] | None,
    seg_dur: float,
    cursor_map: dict[str, float],
) -> tuple[float, float]:
    if not track or float(track.get("duration") or 0.0) <= 0.1:
        return 0.0, 0.0
    path = track["path"]
    dur = float(track["duration"])
    cur = cursor_map.get(path, 0.0) % dur
    end = cur + seg_dur
    if end > dur:
        cur = 0.0
        end = min(dur, seg_dur)
    cursor_map[path] = round(end, 3)
    return round(cur, 3), round(end, 3)
