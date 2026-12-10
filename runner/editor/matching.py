"""AI Smart Video Matching Engine — Multi-Factor Clip Selection & Missing Asset Detection.

Default configurable scoring weights (sum = 100%):
- Semantic Relevance:     40%
- Narrative Continuity:   20%
- Character Consistency:  15%
- Visual Quality:         10%
- Duration Compatibility: 10%
- Music Compatibility:     5%

Prioritizes matching what is being spoken, correct characters/environment/sequence, and sufficient duration.
Avoids unnecessary clip repetition, corrupted clips, and duplicate clips.
Marks scenes without a suitable match as `MISSING ASSET` — NEVER auto-generates videos or spends user quota.
"""
from __future__ import annotations

from typing import Any

from .alignment import text_similarity, token_set

DEFAULT_MATCH_WEIGHTS: dict[str, float] = {
    "semantic_relevance": 0.40,
    "narrative_continuity": 0.20,
    "character_consistency": 0.15,
    "visual_quality": 0.10,
    "duration_compatibility": 0.10,
    "music_compatibility": 0.05,
}


def normalize_weights(custom: dict[str, float] | None = None) -> dict[str, float]:
    merged = dict(DEFAULT_MATCH_WEIGHTS)
    if custom:
        for k in DEFAULT_MATCH_WEIGHTS:
            if k in custom:
                try:
                    merged[k] = max(0.0, float(custom[k]))
                except (TypeError, ValueError):
                    pass
    total = sum(merged.values())
    if total <= 0:
        return dict(DEFAULT_MATCH_WEIGHTS)
    return {k: round(v / total, 4) for k, v in merged.items()}


def _score_clip_for_scene(
    scene: dict[str, Any],
    clip: dict[str, Any],
    *,
    weights: dict[str, float],
    used_counts: dict[str, int],
    prev_clip_index: int | None,
    clip_index: int,
    music_track: dict[str, Any] | None = None,
    character_refs: list[str] | None = None,
) -> dict[str, Any]:
    """Compute transparent 0..1 sub-scores and weighted total for a candidate clip."""
    # 1. Semantic relevance (40%)
    query = " ".join(
        str(x or "")
        for x in (
            scene.get("script_text"),
            scene.get("matched_transcript"),
            scene.get("visual_subject"),
            scene.get("prompt"),
        )
    ).strip()
    clip_desc = " ".join(
        [str(clip.get("semantic_description") or ""), " ".join(clip.get("semantic_tokens") or [])]
    ).strip()
    sim = text_similarity(query, clip_desc)
    q_toks = token_set(query)
    c_toks = set(clip.get("semantic_tokens") or [])
    overlap = len(q_toks & c_toks) / max(1, min(len(q_toks), 6)) if q_toks and c_toks else 0.0
    semantic = min(1.0, max(sim, 0.65 * overlap + 0.35 * sim))
    # Scene/chapter filename hint gives moderate boost when clip is explicitly numbered for this scene
    if clip.get("scene_hint") == scene.get("ordinal"):
        semantic = min(1.0, max(semantic, 0.72) + 0.18)
    elif clip.get("chapter_hint") and clip.get("chapter_hint") == scene.get("chapter"):
        semantic = min(1.0, semantic + 0.12)

    # 2. Narrative continuity (20%)
    ordinal = int(scene.get("ordinal") or 1)
    if clip.get("scene_hint") == ordinal:
        continuity = 1.0
    elif prev_clip_index is not None and clip_index == prev_clip_index + 1:
        continuity = 0.85
    elif prev_clip_index is not None and clip_index > prev_clip_index:
        continuity = max(0.35, 0.75 - 0.05 * (clip_index - prev_clip_index - 1))
    else:
        continuity = 0.45

    # 3. Character consistency (15%)
    wanted_chars = [str(c).lower() for c in (scene.get("characters") or []) if str(c).strip()]
    if not wanted_chars and character_refs:
        # Check if any known character name appears in script text
        q_low = query.lower()
        wanted_chars = [str(c).lower() for c in character_refs if str(c).strip() and str(c).lower() in q_low]
    if wanted_chars:
        clip_low = clip_desc.lower()
        hits = sum(1 for c in wanted_chars if c in clip_low)
        char_score = round(hits / len(wanted_chars), 3)
    else:
        char_score = 0.75  # Neutral when no character constraint applies

    # 4. Visual quality (10%)
    vq = float(clip.get("visual_quality") or 0.5)
    if clip.get("black_frame"):
        vq = min(vq, 0.2)

    # 5. Duration compatibility (10%)
    target_dur = max(0.5, float(scene.get("duration") or 6.0))
    clip_dur = max(0.1, float(clip.get("duration") or 0.0))
    if clip_dur >= target_dur:
        dur_score = 1.0 if clip_dur <= target_dur * 2.5 else 0.82
    else:
        dur_score = max(0.15, round(clip_dur / target_dur, 3))

    # 6. Music compatibility (5%)
    music_score = 0.75
    if music_track:
        is_fast_music = float(music_track.get("bpm") or 95.0) >= 125.0
        has_cuts = len(clip.get("shot_boundaries") or []) >= 1
        music_score = 0.92 if (is_fast_music == has_cuts) else 0.68

    raw_total = (
        weights["semantic_relevance"] * semantic
        + weights["narrative_continuity"] * continuity
        + weights["character_consistency"] * char_score
        + weights["visual_quality"] * vq
        + weights["duration_compatibility"] * dur_score
        + weights["music_compatibility"] * music_score
    )

    # Penalties for reuse or duplicate clips (never choose a clip solely because it looks good if already reused)
    reuse_count = used_counts.get(clip["path"], 0)
    reuse_penalty = min(0.55, 0.30 * reuse_count)
    dup_penalty = 0.18 if clip.get("duplicate_of") else 0.0
    final_score = max(0.0, round(raw_total - reuse_penalty - dup_penalty, 4))

    return {
        "clip_path": clip["path"],
        "clip_name": clip["name"],
        "total_score": final_score,
        "breakdown": {
            "semantic_relevance": round(semantic, 3),
            "narrative_continuity": round(continuity, 3),
            "character_consistency": round(char_score, 3),
            "visual_quality": round(vq, 3),
            "duration_compatibility": round(dur_score, 3),
            "music_compatibility": round(music_score, 3),
            "reuse_penalty": round(reuse_penalty, 3),
            "duplicate_penalty": round(dup_penalty, 3),
        },
        "clip_duration": clip_dur,
    }


def match_videos_to_scenes(
    alignments: list[dict[str, Any]],
    video_catalog: dict[str, Any],
    *,
    weights: dict[str, float] | None = None,
    music_track: dict[str, Any] | None = None,
    character_refs: list[str] | None = None,
    min_score_threshold: float = 0.32,
    allow_reuse: bool = False,
) -> dict[str, Any]:
    """Match cataloged video clips to aligned scenes, marking gaps as MISSING ASSET without spending quota."""
    norm_weights = normalize_weights(weights)
    usable_clips = [c for c in (video_catalog or {}).get("clips") or [] if not c.get("corrupted")]
    used_counts: dict[str, int] = {}
    matches: list[dict[str, Any]] = []
    missing_assets: list[dict[str, Any]] = []
    prev_clip_index: int | None = None

    for scene_pos, scene in enumerate(alignments):
        if not usable_clips:
            missing_assets.append({
                "scene_id": scene["scene_id"],
                "reason": "Không có video hợp lệ nào trong thư mục nguồn.",
                "status": "MISSING ASSET",
            })
            matches.append({
                "scene_id": scene["scene_id"],
                "ordinal": scene.get("ordinal"),
                "status": "MISSING ASSET",
                "selected_clip": None,
                "broll_clips": [],
                "score": 0.0,
                "breakdown": {},
                "reason": "MISSING ASSET: Không có clip nguồn khả dụng (không tự động tạo video tốn quota).",
                "candidates": [],
            })
            continue

        candidates: list[tuple[dict[str, Any], int, dict[str, Any]]] = []
        for idx, clip in enumerate(usable_clips):
            if not allow_reuse and used_counts.get(clip["path"], 0) > 0:
                continue
            scored = _score_clip_for_scene(
                scene,
                clip,
                weights=norm_weights,
                used_counts=used_counts,
                prev_clip_index=prev_clip_index,
                clip_index=idx,
                music_track=music_track,
                character_refs=character_refs,
            )
            candidates.append((scored, idx, clip))

        candidates.sort(key=lambda item: -item[0]["total_score"])

        if not candidates or candidates[0][0]["total_score"] < min_score_threshold:
            reason = (
                "MISSING ASSET: Đã hết clip chưa dùng trong thư mục."
                if not candidates
                else f"MISSING ASSET: Điểm khớp cao nhất ({candidates[0][0]['total_score']:.2f}) dưới ngưỡng ({min_score_threshold:.2f})."
            )
            missing_assets.append({
                "scene_id": scene["scene_id"],
                "reason": reason,
                "status": "MISSING ASSET",
            })
            matches.append({
                "scene_id": scene["scene_id"],
                "ordinal": scene.get("ordinal"),
                "status": "MISSING ASSET",
                "selected_clip": None,
                "broll_clips": [],
                "score": candidates[0][0]["total_score"] if candidates else 0.0,
                "breakdown": candidates[0][0]["breakdown"] if candidates else {},
                "reason": reason,
                "candidates": [c[0] for c in candidates[:3]],
            })
            continue

        best_scored, best_idx, best_clip = candidates[0]
        used_counts[best_clip["path"]] = used_counts.get(best_clip["path"], 0) + 1
        prev_clip_index = best_idx

        # If voiceover/target duration is longer than selected clip, reserve up to 2 secondary B-roll clips
        target_dur = float(scene.get("duration") or 6.0)
        covered_dur = float(best_clip.get("duration") or 0.0)
        broll: list[dict[str, Any]] = []
        # Không cho dùng lại clip → chỉ lấy B-roll khi còn dư clip chưa dùng sau khi chừa đủ 1 clip cho mỗi cảnh còn lại
        scenes_left = len(alignments) - (scene_pos + 1)
        spare = len([c for c in usable_clips if used_counts.get(c["path"], 0) == 0]) - scenes_left
        if covered_dur + 0.5 < target_dur and len(candidates) > 1 and (allow_reuse or spare > 0):
            for alt_scored, _alt_idx, alt_clip in candidates[1:]:
                if covered_dur >= target_dur or len(broll) >= 2 or (not allow_reuse and spare <= 0):
                    break
                if not allow_reuse and used_counts.get(alt_clip["path"], 0) > 0:
                    continue
                if alt_scored["total_score"] >= max(0.25, min_score_threshold - 0.05):
                    used_counts[alt_clip["path"]] = used_counts.get(alt_clip["path"], 0) + 1
                    spare -= 1
                    covered_dur += float(alt_clip.get("duration") or 0.0)
                    broll.append({
                        "clip_path": alt_clip["path"],
                        "clip_name": alt_clip["name"],
                        "duration": float(alt_clip.get("duration") or 0.0),
                        "score": alt_scored["total_score"],
                    })

        bd = best_scored["breakdown"]
        reason = (
            f"Chọn {best_clip['name']} (tổng {best_scored['total_score']:.2f}: "
            f"ngữ nghĩa {bd['semantic_relevance']:.2f}, liên tục {bd['narrative_continuity']:.2f}, "
            f"nhân vật {bd['character_consistency']:.2f}, thời lượng {bd['duration_compatibility']:.2f})."
        )
        matches.append({
            "scene_id": scene["scene_id"],
            "ordinal": scene.get("ordinal"),
            "status": "MATCHED",
            "selected_clip": best_clip,
            "broll_clips": broll,
            "score": best_scored["total_score"],
            "breakdown": bd,
            "reason": reason,
            "candidates": [c[0] for c in candidates[:3]],
        })

    matched_count = sum(1 for m in matches if m["status"] == "MATCHED")
    avg_score = round(sum(m["score"] for m in matches if m["status"] == "MATCHED") / max(1, matched_count), 3)
    return {
        "weights": norm_weights,
        "scene_count": len(alignments),
        "matched_count": matched_count,
        "missing_count": len(missing_assets),
        "missing_assets": missing_assets,
        "avg_match_score": avg_score,
        "auto_quota_generation": False,
        "matches": matches,
    }
