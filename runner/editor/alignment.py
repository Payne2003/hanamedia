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


MAX_WINDOW = 6  # số câu (đoạn ASR) liên tiếp tối đa ghép vào 1 cảnh


NEAR_SEARCH = 40  # số câu phía sau vị trí khớp gần nhất được thử trước


def _best_window(target_text, scene, flat_segs, used, indices, last_matched_idx):
    best = None  # (điểm, độ giống, đầu, cuối)
    for idx in indices:
        if idx in used:
            continue
        joined = ""
        for end_idx in range(idx, min(len(flat_segs), idx + MAX_WINDOW)):
            if end_idx in used or flat_segs[end_idx]["file"] != flat_segs[idx]["file"]:
                break
            joined = f"{joined} {flat_segs[end_idx]['text']}".strip()
            sim = text_similarity(target_text, joined)
            order_bonus = 0.06 if idx > last_matched_idx else -0.05
            hint_bonus = 0.05 if flat_segs[idx].get("scene_hint") == scene["ordinal"] else 0.0
            score = sim + order_bonus + hint_bonus
            if best is None or score > best[0] + 1e-9:
                best = (score, sim, idx, end_idx)
    return best


def _scene_fields(s: dict[str, Any]) -> dict[str, Any]:
    """Thông tin cảnh mang theo sang bước chọn clip (prompt + nhân vật dùng để chấm điểm)."""
    return {
        "scene_id": s["scene_id"],
        "ordinal": s["ordinal"],
        "chapter": s.get("chapter", 1),
        "script_text": s.get("script_text", ""),
        "prompt": s.get("prompt", ""),
        "characters": list(s.get("characters") or []),
        "visual_subject": s.get("visual_subject", ""),
    }


def _absorb_gap_segments(alignments: list[dict[str, Any]], flat_segs: list[dict[str, Any]], used: set[int]) -> list[int]:
    """Câu thoại chưa gán nằm giữa 2 cảnh (hoặc trước cảnh đầu) của cùng 1 file → nhập vào cảnh liền trước / liền sau,
    để video không cắt mất lời. Trả về chỉ số các câu đã nhập."""
    absorbed: list[int] = []
    matched = [a for a in alignments if a.get("segment_range")]
    for i, seg in enumerate(flat_segs):
        if i in used:
            continue
        same_file = [a for a in matched if a["voice_file"] == seg["file"]]
        before = [a for a in same_file if a["segment_range"][1] < i]
        after = [a for a in same_file if a["segment_range"][0] > i]
        owner = max(before, key=lambda a: a["segment_range"][1]) if before else (min(after, key=lambda a: a["segment_range"][0]) if after else None)
        if owner is None:
            continue
        # chỉ nhập khi mọi câu giữa owner và câu này cũng chưa thuộc cảnh khác
        lo, hi = (owner["segment_range"][1] + 1, i) if owner in before else (i + 1, owner["segment_range"][0])
        if any(j in used and j not in range(owner["segment_range"][0], owner["segment_range"][1] + 1) for j in range(lo, hi)):
            continue
        if owner in before:
            owner["voice_end"] = max(owner["voice_end"], seg["local_end"])
            owner["segment_range"] = [owner["segment_range"][0], i]
        else:
            owner["voice_start"] = min(owner["voice_start"], seg["local_start"])
            owner["segment_range"] = [i, owner["segment_range"][1]]
        owner["duration"] = round(max(0.2, owner["voice_end"] - owner["voice_start"]), 3)
        owner["matched_transcript"] = f"{owner.get('matched_transcript', '')} [+] {seg['text']}".strip()
        owner.setdefault("absorbed_segments", []).append(i + 1)
        used.add(i)
        absorbed.append(i)
    return absorbed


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
                **_scene_fields(s),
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

    absorbed: list[int] = []
    if flat_segs:
        mode = "transcript_semantic_alignment"
        last_matched_idx = -1
        for s in scenes:
            sid = s["scene_id"]
            if sid in overrides:
                ov = dict(overrides[sid])
                alignments.append({
                    **_scene_fields(s),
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
            # Một cảnh thường gồm nhiều câu → thử các cụm 1–MAX_WINDOW câu liên tiếp (cùng file, chưa dùng)
            best: tuple[float, float, int, int] | None = None  # (điểm, độ giống, đầu, cuối)
            # Tìm trước quanh vị trí vừa khớp (thoại thường đúng thứ tự) → nhanh với dự án dài; không thấy mới quét hết
            near = range(max(0, last_matched_idx - 3), min(len(flat_segs), last_matched_idx + 1 + NEAR_SEARCH))
            best = _best_window(target_text, s, flat_segs, used_seg_indices, near, last_matched_idx)
            if best is None or best[1] < 0.45:
                wide = _best_window(target_text, s, flat_segs, used_seg_indices, range(len(flat_segs)), last_matched_idx)
                if wide is not None and (best is None or wide[0] > best[0] + 0.05):
                    best = wide
            if best is not None and best[1] >= 0.22:
                _score, raw_sim, first_idx, last_idx = best
                first, last = flat_segs[first_idx], flat_segs[last_idx]
                used_seg_indices.update(range(first_idx, last_idx + 1))
                if first_idx < last_matched_idx:
                    out_of_order.append({"scene_id": sid, "matched_segment": first_idx + 1, "expected_after": last_matched_idx + 1})
                last_matched_idx = max(last_matched_idx, last_idx)
                conf = round(min(1.0, raw_sim), 3)
                uncertain = conf < 0.55
                if uncertain:
                    needs_confirmation.append(sid)
                alignments.append({
                    **_scene_fields(s),
                    "voice_file": first["file"],
                    "voice_start": first["local_start"],
                    "voice_end": last["local_end"],
                    "timeline_start": first["global_start"],
                    "timeline_end": last["global_end"],
                    "duration": round(max(0.2, last["local_end"] - first["local_start"]), 3),
                    "matched_transcript": " ".join(flat_segs[i]["text"] for i in range(first_idx, last_idx + 1)),
                    "segment_range": [first_idx, last_idx],
                    "confidence": conf,
                    "method": "transcript_match",
                    "needs_confirmation": uncertain,
                })
            else:
                missing_lines.append(sid)
                needs_confirmation.append(sid)
                fallback_dur = float(s.get("duration") or 6.0)
                alignments.append({
                    **_scene_fields(s),
                    "voice_file": "",
                    "voice_start": 0.0,
                    "voice_end": 0.0,
                    "duration": round(fallback_dur, 3),
                    "matched_transcript": "",
                    "confidence": 0.0,
                    "method": "unmatched_voice",
                    "needs_confirmation": True,
                })
        absorbed = _absorb_gap_segments(alignments, flat_segs, used_seg_indices)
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
                **_scene_fields(s),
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
                **_scene_fields(s),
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
        "absorbed_segments": absorbed if flat_segs else [],
        "avg_confidence": avg_conf,
        "mode": mode,
    }
