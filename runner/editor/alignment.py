"""Semantic Script & Voiceover Alignment Engine.

Maps script scenes/chapters onto existing voiceover files & timestamps using:
- Exact matching
- Fuzzy similarity (difflib.SequenceMatcher)
- Token/n-gram semantic overlap
- Monotonic sequence alignment (preserving narration order)
- Acoustic speech-segment proportional fallback when ASR transcript is unavailable (flagged for user review)

Never fabricates spoken dialogue or alters voiceover audio.
"""
from __future__ import annotations

import difflib
import re
from typing import Any

WORD_RE = re.compile(r"[a-zA-Z0-9\u00C0-\u024F\u1E00-\u1EFF]+")


def normalize_text(text: str) -> str:
    tokens = WORD_RE.findall(str(text or "").lower())
    return " ".join(tokens)


def token_set(text: str) -> set[str]:
    return {t for t in WORD_RE.findall(str(text or "").lower()) if len(t) > 1}


def text_similarity(a: str, b: str) -> float:
    na, nb = normalize_text(a), normalize_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return 0.92
    ta, tb = token_set(na), token_set(nb)
    jaccard = len(ta & tb) / max(1, len(ta | tb))
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    return round(0.55 * jaccard + 0.45 * seq, 4)


def align_script_and_voice(
    script: dict[str, Any],
    voice_report: dict[str, Any] | None,
    *,
    manual_overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Align script scenes with voiceover files & timestamps, reporting missing/extra/out-of-order lines."""
    scenes = list((script or {}).get("scenes") or [])
    voice_files = list((voice_report or {}).get("files") or [])
    overrides = manual_overrides or {}

    if not scenes:
        return {
            "alignments": [],
            "missing_lines": [],
            "extra_segments": [],
            "out_of_order": [],
            "needs_confirmation": [],
            "avg_confidence": 0.0,
            "mode": "no_script",
        }

    if not voice_files:
        # Project without voiceover: allocate script scene durations cleanly (default 8s each)
        cursor = 0.0
        rows = []
        for s in scenes:
            dur = float(s.get("duration") or 8.0)
            rows.append({
                "scene_id": s["scene_id"],
                "ordinal": s["ordinal"],
                "chapter": s.get("chapter", 1),
                "script_text": s.get("script_text", ""),
                "visual_subject": s.get("visual_subject", ""),
                "voice_file": "",
                "voice_start": round(cursor, 3),
                "voice_end": round(cursor + dur, 3),
                "duration": round(dur, 3),
                "confidence": 1.0,
                "method": "no_voiceover_script_timing",
                "needs_confirmation": False,
            })
            cursor += dur
        return {
            "alignments": rows,
            "missing_lines": [],
            "extra_segments": [],
            "out_of_order": [],
            "needs_confirmation": [],
            "avg_confidence": 1.0,
            "mode": "no_voiceover",
        }

    # Build flat list of timestamped transcript segments across all voice files (if transcripts exist)
    flat_segs: list[dict[str, Any]] = []
    for vf in voice_files:
        offset = float(vf.get("timeline_offset") or 0.0)
        for seg in vf.get("transcript_segments") or []:
            if str(seg.get("text") or "").strip():
                flat_segs.append({
                    "file": vf["path"],
                    "file_name": vf["name"],
                    "chapter_hint": vf.get("chapter_hint"),
                    "scene_hint": vf.get("scene_hint"),
                    "local_start": float(seg["start"]),
                    "local_end": float(seg["end"]),
                    "global_start": round(offset + float(seg["start"]), 3),
                    "global_end": round(offset + float(seg["end"]), 3),
                    "text": str(seg["text"]).strip(),
                })

    alignments: list[dict[str, Any]] = []
    missing_lines: list[str] = []
    out_of_order: list[dict[str, Any]] = []
    needs_confirmation: list[str] = []
    used_seg_indices: set[int] = set()

    if flat_segs:
        mode = "transcript_semantic_alignment"
        last_matched_idx = -1
        for s in scenes:
            sid = s["scene_id"]
            if sid in overrides:
                ov = dict(overrides[sid])
                alignments.append({
                    "scene_id": sid,
                    "ordinal": s["ordinal"],
                    "chapter": s.get("chapter", 1),
                    "script_text": s.get("script_text", ""),
                    "visual_subject": s.get("visual_subject", ""),
                    "voice_file": str(ov.get("voice_file") or ""),
                    "voice_start": round(float(ov.get("voice_start", 0.0)), 3),
                    "voice_end": round(float(ov.get("voice_end", 0.0)), 3),
                    "duration": round(max(0.1, float(ov.get("voice_end", 0.0)) - float(ov.get("voice_start", 0.0))), 3),
                    "confidence": 1.0,
                    "method": "manual_override",
                    "needs_confirmation": False,
                })
                continue

            target_text = s.get("script_text") or s.get("prompt") or ""
            best_idx = -1
            best_score = -1.0
            for idx, seg in enumerate(flat_segs):
                if idx in used_seg_indices:
                    continue
                sim = text_similarity(target_text, seg["text"])
                # Mild monotonic order bonus so identical/similar lines align in sequence
                order_bonus = 0.06 if idx >= last_matched_idx else -0.05
                hint_bonus = 0.05 if seg.get("scene_hint") == s["ordinal"] else 0.0
                score = sim + order_bonus + hint_bonus
                if score > best_score:
                    best_score = score
                    best_idx = idx

            raw_sim = text_similarity(target_text, flat_segs[best_idx]["text"]) if best_idx >= 0 else 0.0
            if best_idx >= 0 and raw_sim >= 0.22:
                seg = flat_segs[best_idx]
                used_seg_indices.add(best_idx)
                if best_idx < last_matched_idx:
                    out_of_order.append({"scene_id": sid, "matched_segment": best_idx + 1, "expected_after": last_matched_idx + 1})
                last_matched_idx = max(last_matched_idx, best_idx)
                conf = round(min(1.0, raw_sim), 3)
                uncertain = conf < 0.55
                if uncertain:
                    needs_confirmation.append(sid)
                alignments.append({
                    "scene_id": sid,
                    "ordinal": s["ordinal"],
                    "chapter": s.get("chapter", 1),
                    "script_text": s.get("script_text", ""),
                    "visual_subject": s.get("visual_subject", ""),
                    "voice_file": seg["file"],
                    "voice_start": seg["local_start"],
                    "voice_end": seg["local_end"],
                    "timeline_start": seg["global_start"],
                    "timeline_end": seg["global_end"],
                    "duration": round(max(0.2, seg["local_end"] - seg["local_start"]), 3),
                    "matched_transcript": seg["text"],
                    "confidence": conf,
                    "method": "transcript_match",
                    "needs_confirmation": uncertain,
                })
            else:
                missing_lines.append(sid)
                needs_confirmation.append(sid)
                fallback_dur = float(s.get("duration") or 6.0)
                alignments.append({
                    "scene_id": sid,
                    "ordinal": s["ordinal"],
                    "chapter": s.get("chapter", 1),
                    "script_text": s.get("script_text", ""),
                    "visual_subject": s.get("visual_subject", ""),
                    "voice_file": "",
                    "voice_start": 0.0,
                    "voice_end": 0.0,
                    "duration": round(fallback_dur, 3),
                    "matched_transcript": "",
                    "confidence": 0.0,
                    "method": "unmatched_voice",
                    "needs_confirmation": True,
                })
        extra_segments = [
            {"index": i + 1, "file": flat_segs[i]["file_name"], "start": flat_segs[i]["local_start"], "end": flat_segs[i]["local_end"], "text": flat_segs[i]["text"]}
            for i in range(len(flat_segs)) if i not in used_seg_indices
        ]
    elif len(voice_files) == len(scenes):
        # 1-to-1 per-scene voiceover files (natural-sorted / scene-numbered)
        mode = "per_scene_files"
        extra_segments = []
        for s, vf in zip(scenes, voice_files):
            conf = 0.92 if vf.get("scene_hint") == s["ordinal"] else 0.78
            alignments.append({
                "scene_id": s["scene_id"],
                "ordinal": s["ordinal"],
                "chapter": s.get("chapter", 1),
                "script_text": s.get("script_text", ""),
                "visual_subject": s.get("visual_subject", ""),
                "voice_file": vf["path"],
                "voice_start": 0.0,
                "voice_end": round(float(vf["duration"]), 3),
                "duration": round(max(0.2, float(vf["duration"])), 3),
                "confidence": conf,
                "method": "per_scene_file_order",
                "needs_confirmation": conf < 0.8,
            })
            if conf < 0.8:
                needs_confirmation.append(s["scene_id"])
    else:
        # Proportional word-length mapping across acoustic voiceover timeline (flagged for user confirmation)
        mode = "acoustic_proportional_no_asr"
        extra_segments = []
        total_dur = sum(float(vf["duration"]) for vf in voice_files)
        weights = [max(1, len(normalize_text(s.get("script_text") or s.get("prompt") or "").split())) for s in scenes]
        total_w = sum(weights) or 1
        cursor = 0.0
        for s, w in zip(scenes, weights):
            seg_dur = total_dur * (w / total_w)
            # Locate which voiceover file owns cursor
            owner = voice_files[0]
            local_start = cursor
            for vf in voice_files:
                off = float(vf.get("timeline_offset") or 0.0)
                if off <= cursor < off + float(vf["duration"]) + 1e-6:
                    owner = vf
                    local_start = max(0.0, cursor - off)
                    break
            local_end = min(float(owner["duration"]), local_start + seg_dur)
            alignments.append({
                "scene_id": s["scene_id"],
                "ordinal": s["ordinal"],
                "chapter": s.get("chapter", 1),
                "script_text": s.get("script_text", ""),
                "visual_subject": s.get("visual_subject", ""),
                "voice_file": owner["path"],
                "voice_start": round(local_start, 3),
                "voice_end": round(local_end, 3),
                "duration": round(max(0.2, local_end - local_start), 3),
                "confidence": 0.5,
                "method": "acoustic_proportional_fallback",
                "needs_confirmation": True,
            })
            needs_confirmation.append(s["scene_id"])
            cursor += seg_dur

    avg_conf = round(sum(a["confidence"] for a in alignments) / max(1, len(alignments)), 3)
    return {
        "alignments": alignments,
        "missing_lines": missing_lines,
        "extra_segments": extra_segments,
        "out_of_order": out_of_order,
        "needs_confirmation": list(dict.fromkeys(needs_confirmation)),
        "avg_confidence": avg_conf,
        "mode": mode,
    }
