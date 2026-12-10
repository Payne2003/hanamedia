"""HanaMedia Prompt Engineering Engine V4.0, Global Production Bible & 100-Point Prompt Quality Evaluator.

Implements:
- GlobalProductionBible (11-part continuity structure integrated with Character Master / Store)
- PromptEvaluator (exact 100-point rubric across 10 categories; transparent rubric disclaimer)
- PromptEngineeringEngine (10-stage pipeline with model-specific adaptation & bounded critic-revision;
  NEVER auto-modifies prompts marked locked=True or source='chatgpt')
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from .skills_catalog import (
    CAMERA_ANGLES,
    CAMERA_MOVEMENTS,
    LIGHTING_STYLES,
    SHOT_SIZES,
)

# Exact 100-point rubric weights specified in Phase 11
RUBRIC_WEIGHTS: dict[str, int] = {
    "scene_accuracy": 15,
    "action_clarity": 15,
    "cinematography": 15,
    "character_consistency": 10,
    "environment_consistency": 10,
    "temporal_continuity": 10,
    "model_compatibility": 10,
    "visual_realism": 5,
    "instruction_clarity": 5,
    "constraint_compliance": 5,
}

RUBRIC_DISCLAIMER = (
    "Điểm số này chỉ là kết quả đánh giá cấu trúc prompt theo bộ tiêu chí 100 điểm nội bộ "
    "(rubric-based evaluation), KHÔNG phải xác suất tạo video thành công thực tế của model AI."
)

BUZZWORD_RE = re.compile(
    r"\b(masterpiece|best quality|trending on artstation|8k uhd|ultra hyper realistic|award winning|mind blowing|epic cinematic action|dramatic movement)\b",
    re.I,
)
SHOT_RE = re.compile(
    r"\b(extreme wide|establishing|wide shot|full shot|medium wide|medium shot|medium close-?up|close-?up|extreme close-?up|macro shot|insert shot|detail shot)\b",
    re.I,
)
ANGLE_RE = re.compile(
    r"\b(eye-?level|high angle|low angle|bird'?s-?eye|worm'?s-?eye|over-?the-?shoulder|pov|point-?of-?view|dutch angle|front view|rear view|side profile|three-?quarter|top-?down)\b",
    re.I,
)
MOVE_RE = re.compile(
    r"\b(static|camera completely still|pan(?:ning)?|tilt(?:ing)?|dolly in|dolly out|tracking shot|trucking|pedestal|crane shot|jib shot|orbit(?:ing)?|drone flyover|push-?in|pull-?back|handheld|steadicam|gimbal tracking|rack focus|zoom in|zoom out)\b",
    re.I,
)
LIGHT_RE = re.compile(
    r"\b(daylight|soft light(?:ing)?|hard light(?:ing)?|backlit|backlighting|side light(?:ing)?|rim light(?:ing)?|volumetric|golden hour|blue hour|practical light(?:ing)?|low-?key|high-?key|morning light|afternoon light|sunset|sunrise|overcast|lamp-?lit|neon|sunlight|moonlight)\b",
    re.I,
)
ACTION_VERB_RE = re.compile(
    r"\b(walks?|walking|runs?|running|sprints?|sprinting|leaps?|leaping|jumps?|jumping|falls?|falling|turns?|turning|"
    r"reaches?|reaching|holds?|holding|pushes?|pushing|pulls?|pulling|chases?|chasing|flees?|fleeing|escapes?|escaping|"
    r"defends?|defending|strikes?|striking|pounces?|pouncing|charges?|charging|slams?|slamming|lifts?|lifting|rotates?|rotating|"
    r"tightens?|tightening|extends?|extending|bites?|biting|glides?|gliding|crouches?|crouching|climbs?|climbing|steps?|stepping|"
    r"points?|pointing|leans?|leaning|pauses?|pausing|tilts?|tilting|exhales?|exhaling|sweeps?|sweeping|crosses?|crossing|dives?|diving)\b",
    re.I,
)
DIRECTION_RE = re.compile(
    r"\b(left to right|right to left|left-to-right|right-to-left|forward|backward|upslope|downslope|downhill|upward|downward|clockwise|counter-?clockwise|toward|away from|across|along|into|out of)\b",
    re.I,
)
ENV_RE = re.compile(
    r"\b(slope|cliff|ridge|forest|savanna|riverbank|gorge|snow|desert|ocean|pier|hangar|workshop|cockpit|laboratory|street|lobby|desk|mountain|valley|canyon|factory|bridge|room|studio|field|trail|ravine|glacier|cave)\b",
    re.I,
)
ENV_DYN_RE = re.compile(
    r"\b(dust|snow|powder|spray|water|mist|fog|wind|breeze|rain|sparks?|smoke|steam|grass|leaves|ripples|gravel|debris|clouds?|shadow|glint|breath)\b",
    re.I,
)
STATIC_RE = re.compile(r"\b(static|locked-?off|camera completely still|tripod)\b", re.I)
DYNAMIC_MOVE_RE = re.compile(
    r"\b(dolly|tracking|trucking|orbit|drone flyover|push-?in|pull-?back|handheld|steadicam|gimbal|whip pan|crane|jib)\b",
    re.I,
)
TECH_LABEL_RE = re.compile(r"(?:^|\|)\s*(?:SCENE\s*\d+|ENVIRONMENT|CHARACTERS|CAMERA|RENDERING RULES|ACTION|AUDIO)\s*[:|]", re.I)
MOUTH_RE = re.compile(r"\b(mouth opens?|lips part|about to speak|lips move)\b", re.I)
FACE_OVERDESC_RE = re.compile(r"\b(blue eyes|green eyes|square jaw|sharp nose|freckles|high cheekbones|dimples)\b", re.I)

MODEL_LIMITS: dict[str, dict[str, Any]] = {
    "muse": {"max_duration": 10, "max_refs": 10, "max_words": 160, "forbid_labels": True, "aspects": {"16:9", "9:16", "1:1", "4:3", "3:4"}},
    "veo": {"max_duration": 8, "max_refs": 3, "max_words": 190, "forbid_labels": False, "aspects": {"16:9", "9:16"}},
    "flow": {"max_duration": 8, "max_refs": 3, "max_words": 165, "forbid_labels": False, "aspects": {"16:9", "9:16"}},
    "seedance": {"max_duration": 12, "max_refs": 10, "max_words": 180, "forbid_labels": False, "aspects": {"16:9", "9:16", "1:1", "4:3", "3:4", "21:9"}},
    "kling": {"max_duration": 10, "max_refs": 4, "max_words": 150, "forbid_labels": False, "aspects": {"16:9", "9:16", "1:1"}},
    "hailuo": {"max_duration": 10, "max_refs": 3, "max_words": 140, "forbid_labels": False, "aspects": {"16:9", "9:16", "1:1"}},
    "image_gen": {"max_duration": 0, "max_refs": 10, "max_words": 140, "forbid_labels": True, "aspects": {"16:9", "9:16", "1:1", "4:3", "3:4"}},
}


def classify_score(score: float) -> str:
    if score >= 90:
        return "Excellent"
    if score >= 80:
        return "Good"
    if score >= 70:
        return "Needs Improvement"
    return "Requires Revision"


class GlobalProductionBible:
    """11-part Global Production Bible integrated directly with HanaMedia Character Master."""

    SECTIONS = (
        "character_bible",
        "environment_bible",
        "object_bible",
        "vehicle_bible",
        "visual_style_bible",
        "camera_style_bible",
        "lighting_bible",
        "color_palette",
        "narrative_state",
        "spatial_state",
        "temporal_state",
    )

    @classmethod
    def build(
        cls,
        project_name: str,
        characters: list[dict[str, Any]] | None = None,
        environment: dict[str, Any] | None = None,
        objects: list[dict[str, Any]] | None = None,
        vehicles: list[dict[str, Any]] | None = None,
        visual_style: str = "Realistic documentary photography, natural textures, 24fps cadence",
        camera_style: str = "Single motivated camera move per shot, eye-level or subject-motivated angle",
        lighting: str = "Natural daylight, consistent directional key light",
        color_palette: list[str] | None = None,
        store: Any = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        char_entries = list(characters or [])
        if store is not None and project_id:
            try:
                proj = store.characters.project(project_id)
                for c in proj.get("characters") or []:
                    char_entries.append({
                        "code": c.get("code") or "",
                        "name": c.get("name") or "",
                        "appearance": c.get("description") or "",
                        "master_token": c.get("master_token") or "",
                        "locked": bool(c.get("locked")),
                    })
            except Exception:
                pass
        return {
            "project_name": str(project_name or "Untitled"),
            "updated_at": time.time(),
            "character_bible": char_entries,
            "environment_bible": dict(environment or {"primary_setting": "", "weather": "", "terrain": ""}),
            "object_bible": list(objects or []),
            "vehicle_bible": list(vehicles or []),
            "visual_style_bible": visual_style,
            "camera_style_bible": camera_style,
            "lighting_bible": lighting,
            "color_palette": list(color_palette or ["natural earth tones", "balanced daylight highlights"]),
            "narrative_state": {"chapter": 1, "scene_index": 0, "active_objective": ""},
            "spatial_state": {"screen_direction": "left-to-right", "actor_positions": {}, "camera_side": "front-left"},
            "temporal_state": {"time_of_day": "daylight", "elapsed_seconds": 0.0, "last_scene_end": ""},
        }

    @classmethod
    def audit_continuity(
        cls,
        bible: dict[str, Any],
        scene_prompt: str,
        previous_scene: dict[str, Any] | None = None,
    ) -> list[str]:
        """Detect spatial, lighting, direction, and identity continuity breaks against Production Bible."""
        issues: list[str] = []
        low = str(scene_prompt or "").lower()
        prev = previous_scene or {}
        prev_dir = str(prev.get("direction") or (bible.get("spatial_state") or {}).get("screen_direction") or "").lower()
        if "left-to-right" in prev_dir and ("right to left" in low or "right-to-left" in low):
            issues.append("Continuity risk: reversed screen movement direction (left-to-right -> right-to-left) without transition cut.")
        elif "right-to-left" in prev_dir and ("left to right" in low or "left-to-right" in low):
            issues.append("Continuity risk: reversed screen movement direction (right-to-left -> left-to-right) without transition cut.")
        prev_light = str(prev.get("lighting") or bible.get("lighting_bible") or "").lower()
        if ("night" in prev_light or "blue hour" in prev_light) and ("bright midday" in low or "afternoon sun" in low):
            issues.append("Continuity risk: abrupt lighting jump from night/blue hour to bright midday.")
        elif ("morning" in prev_light or "golden hour" in prev_light) and "midnight" in low:
            issues.append("Continuity risk: abrupt lighting jump from morning/golden hour to midnight.")
        if "stares directly into the camera" in low or "looks straight at the lens" in low:
            if "documentary" in str(bible.get("visual_style_bible") or "").lower():
                issues.append("Continuity risk: subject looking directly into camera breaks documentary realism.")
        return issues


class PromptEvaluator:
    """100-point rubric-based Prompt Quality Evaluation Engine."""

    def evaluate(
        self,
        prompt: str,
        *,
        model: str = "muse",
        mode: str = "text_to_video",
        duration: float | None = None,
        aspect: str = "16:9",
        reference_count: int = 0,
        silent_clip: bool = False,
        bible: dict[str, Any] | None = None,
        previous_scene: dict[str, Any] | None = None,
        expected_subject: str = "",
        locked: bool = False,
        source: str = "hanamedia",
    ) -> dict[str, Any]:
        text = " ".join(str(prompt or "").split())
        words = text.split()
        word_count = len(words)
        low = text.lower()
        spec = MODEL_LIMITS.get(model, MODEL_LIMITS["muse"])

        issues: list[str] = []
        missing: list[str] = []
        contradictions: list[str] = []
        compat_issues: list[str] = []
        suggestions: list[str] = []

        # 1. Scene Accuracy (15)
        scene_score = 0
        if word_count >= 12:
            scene_score += 6
        elif word_count >= 5:
            scene_score += 3
            missing.append("Scene context is too terse (< 12 words).")
        else:
            missing.append("Prompt is nearly empty; missing scene subject and context.")
        if expected_subject:
            tokens = [t for t in re.findall(r"[a-z0-9]+", expected_subject.lower()) if len(t) > 2]
            if not tokens or any(t in low for t in tokens):
                scene_score += 5
            else:
                issues.append(f"Expected subject '{expected_subject}' not clearly anchored in prompt.")
        else:
            scene_score += 5 if word_count >= 10 else 2
        if ENV_RE.search(text) or word_count >= 25:
            scene_score += 4
        else:
            missing.append("Missing concrete physical setting / environment anchor.")

        # 2. Action Clarity (15)
        action_score = 0
        verbs = ACTION_VERB_RE.findall(text)
        if len(verbs) >= 2:
            action_score += 8
        elif len(verbs) == 1:
            action_score += 5
            suggestions.append("Add a clear follow-through beat or physical reaction.")
        else:
            issues.append("No concrete physical action verb detected.")
            missing.append("Concrete subject action sequence.")
        if DIRECTION_RE.search(text):
            action_score += 4
        else:
            suggestions.append("Specify spatial movement direction (e.g., left-to-right, forward, upslope).")
        if ENV_DYN_RE.search(text):
            action_score += 3
        else:
            suggestions.append("Include environmental physical reaction (dust, water spray, snow, light reflection).")

        # 3. Cinematography (15)
        cinema_score = 0
        has_shot = bool(SHOT_RE.search(text))
        has_angle = bool(ANGLE_RE.search(text))
        moves = MOVE_RE.findall(text)
        has_light = bool(LIGHT_RE.search(text))
        if has_shot:
            cinema_score += 5
        else:
            missing.append("Shot size (e.g., Medium Shot, Wide Shot, Close-up).")
        if has_angle:
            cinema_score += 3
        else:
            suggestions.append("Specify camera angle (e.g., eye-level, low angle).")
        if moves:
            cinema_score += 4
        else:
            missing.append("Camera movement or explicit 'static, camera completely still'.")
        if has_light:
            cinema_score += 3
        else:
            missing.append("Lighting style/direction (e.g., golden hour, natural daylight, soft key light).")
        if STATIC_RE.search(text) and DYNAMIC_MOVE_RE.search(text):
            contradictions.append("Contradictory camera instruction: combines static/locked frame with moving camera.")
            cinema_score = max(0, cinema_score - 6)
        unique_dynamic = {m.lower() for m in DYNAMIC_MOVE_RE.findall(text)}
        if len(unique_dynamic) >= 3:
            contradictions.append(f"Too many competing camera moves in one clip ({', '.join(sorted(unique_dynamic))}).")
            cinema_score = max(0, cinema_score - 4)

        # 4. Character Consistency (10)
        char_score = 10
        if mode in ("image_to_video", "reference_to_video") or reference_count > 0:
            if FACE_OVERDESC_RE.search(text):
                issues.append("Over-describing facial details while reference image is attached degrades likeness.")
                suggestions.append("Remove granular facial descriptors when reference image carries identity.")
                char_score -= 4
            if not any(k in low for k in ("reference", "starting frame", "attached", "same", "preserving")):
                char_score -= 1
        elif word_count < 15:
            char_score = 5

        # 5. Environment Consistency (10)
        env_score = 4
        if ENV_RE.search(text):
            env_score += 3
        if has_light:
            env_score += 3

        # 6. Temporal Continuity (10)
        cont_score = 8
        if re.search(r"\b1\.\s+.+\b2\.\s+", text) or re.search(r"\bthen\b|\bas\b|\bwhile\b", low):
            cont_score += 2
        else:
            suggestions.append("Structure temporal progression clearly (e.g., beat 1 -> beat 2).")
        if bible or previous_scene:
            c_issues = GlobalProductionBible.audit_continuity(bible or {}, text, previous_scene)
            if c_issues:
                issues.extend(c_issues)
                cont_score = max(0, cont_score - 4 * len(c_issues))

        # 7. Model Compatibility (10)
        compat_score = 10
        if duration is not None and spec["max_duration"] and duration > spec["max_duration"]:
            compat_issues.append(f"Duration {duration}s exceeds {model} limit ({spec['max_duration']}s).")
            compat_score -= 4
        if aspect and aspect not in spec["aspects"]:
            compat_issues.append(f"Aspect ratio {aspect} not supported by {model}.")
            compat_score -= 3
        if reference_count > spec["max_refs"]:
            compat_issues.append(f"{reference_count} reference images exceed {model} limit ({spec['max_refs']}).")
            compat_score -= 4
        if spec["forbid_labels"] and TECH_LABEL_RE.search(text):
            compat_issues.append(f"{model} degrades with labeled technical headers ('SCENE | CAMERA:').")
            compat_score -= 4
        if word_count > spec["max_words"]:
            compat_issues.append(f"Prompt length ({word_count} words) exceeds recommended {model} budget ({spec['max_words']} words).")
            compat_score -= 2
        if silent_clip and MOUTH_RE.search(text):
            compat_issues.append("Mentioning mouth/lips in a silent clip triggers unwanted speech generation.")
            compat_score -= 3
        compat_score = max(0, compat_score)

        # 8. Visual Realism (5)
        realism_score = 5
        buzz = BUZZWORD_RE.findall(text)
        if buzz:
            issues.append("Buzzword stuffing detected: " + ", ".join(dict.fromkeys(b.lower() for b in buzz)))
            realism_score = max(0, realism_score - 2 * len(set(b.lower() for b in buzz)))
        if word_count < 12:
            realism_score = min(realism_score, 2)

        # 9. Instruction Clarity (5)
        clarity_score = 5
        if word_count < 8:
            clarity_score = 1
        elif word_count > 220:
            clarity_score = 2
            issues.append("Prompt is overly verbose (> 220 words), risking lost model focus.")
        if contradictions:
            clarity_score = max(0, clarity_score - 2)

        # 10. Constraint Compliance (5)
        constraint_score = 5
        if compat_issues or contradictions:
            constraint_score = max(0, 5 - len(compat_issues) - len(contradictions))

        category_scores = {
            "scene_accuracy": min(15, scene_score),
            "action_clarity": min(15, action_score),
            "cinematography": min(15, cinema_score),
            "character_consistency": min(10, char_score),
            "environment_consistency": min(10, env_score),
            "temporal_continuity": min(10, cont_score),
            "model_compatibility": min(10, compat_score),
            "visual_realism": min(5, realism_score),
            "instruction_clarity": min(5, clarity_score),
            "constraint_compliance": min(5, constraint_score),
        }
        overall = sum(category_scores.values())
        return {
            "overall_score": overall,
            "max_score": 100,
            "band": classify_score(overall),
            "rubric_disclaimer": RUBRIC_DISCLAIMER,
            "category_scores": category_scores,
            "detected_issues": issues,
            "missing_information": missing,
            "contradictory_instructions": contradictions,
            "model_compatibility_issues": compat_issues,
            "suggested_improvements": suggestions,
            "original_prompt": text,
            "revised_prompt": text,
            "change_explanation": "No auto-revision applied (evaluation only)." if not (locked or source == "chatgpt")
            else "Prompt is locked / imported from ChatGPT — preserved verbatim without auto-modification.",
            "locked": bool(locked or source == "chatgpt"),
        }


class PromptEngineeringEngine:
    """10-Stage Prompt Engineering V4.0 Engine with bounded critic-revision loop."""

    PIPELINE_STAGES = (
        "Scene Understanding",
        "Action Planning",
        "Camera Planning",
        "Environment Planning",
        "Prompt Composition",
        "Model Adaptation",
        "Continuity Validation",
        "Quality Evaluation",
        "Prompt Revision",
        "Final Output",
    )

    def __init__(self, max_revisions: int = 2):
        self.evaluator = PromptEvaluator()
        self.max_revisions = max(0, min(3, int(max_revisions)))

    def compose_and_optimize(
        self,
        scene: dict[str, Any],
        *,
        model: str = "muse",
        mode: str = "text_to_video",
        bible: dict[str, Any] | None = None,
        previous_scene: dict[str, Any] | None = None,
        reference_count: int = 0,
        locked: bool = False,
        source: str = "hanamedia",
    ) -> dict[str, Any]:
        """Run the full 10-stage pipeline; never mutates locked or ChatGPT-imported prompts."""
        raw_prompt = " ".join(str(scene.get("prompt") or "").split())
        duration = scene.get("duration")
        aspect = str(scene.get("aspect") or "16:9")
        silent = bool(scene.get("silent", False))
        expected_subject = str(scene.get("subject") or "")

        # Guard: NEVER auto-modify locked or ChatGPT-imported prompts
        if locked or source == "chatgpt":
            evaluation = self.evaluator.evaluate(
                raw_prompt,
                model=model,
                mode=mode,
                duration=duration,
                aspect=aspect,
                reference_count=reference_count,
                silent_clip=silent,
                bible=bible,
                previous_scene=previous_scene,
                expected_subject=expected_subject,
                locked=True,
                source=source,
            )
            return {
                "pipeline_stages": list(self.PIPELINE_STAGES),
                "model": model,
                "mode": mode,
                "original_prompt": raw_prompt,
                "final_prompt": raw_prompt,
                "revisions": 0,
                "locked": True,
                "evaluation": evaluation,
                "change_explanation": "Prompt đã khóa hoặc nhập trực tiếp từ ChatGPT — giữ nguyên 100% nội dung gốc.",
            }

        # Stage 1–5: Compose clean V4.0 prompt from structured scene or raw draft
        composed = self._compose_initial(scene, model=model, mode=mode, bible=bible, reference_count=reference_count)
        changes: list[str] = []
        if composed != raw_prompt:
            changes.append("Applied V4.0 scene, action, camera, and environment composition.")

        # Stage 6–9: Evaluate & run bounded Critic-Revision loop (max_revisions)
        current = composed
        revisions = 0
        eval_result = self.evaluator.evaluate(
            current,
            model=model,
            mode=mode,
            duration=duration,
            aspect=aspect,
            reference_count=reference_count,
            silent_clip=silent,
            bible=bible,
            previous_scene=previous_scene,
            expected_subject=expected_subject,
        )
        while revisions < self.max_revisions and eval_result["overall_score"] < 90:
            revised, note = self._revise_once(current, eval_result, scene, model=model, mode=mode, reference_count=reference_count)
            if revised == current:
                break
            candidate_eval = self.evaluator.evaluate(
                revised,
                model=model,
                mode=mode,
                duration=duration,
                aspect=aspect,
                reference_count=reference_count,
                silent_clip=silent,
                bible=bible,
                previous_scene=previous_scene,
                expected_subject=expected_subject,
            )
            # Never degrade quality
            if candidate_eval["overall_score"] <= eval_result["overall_score"]:
                break
            current = revised
            eval_result = candidate_eval
            revisions += 1
            changes.append(note)

        eval_result["original_prompt"] = raw_prompt
        eval_result["revised_prompt"] = current
        eval_result["change_explanation"] = " ".join(changes) if changes else "Prompt already met V4.0 quality criteria."
        return {
            "pipeline_stages": list(self.PIPELINE_STAGES),
            "model": model,
            "mode": mode,
            "original_prompt": raw_prompt,
            "final_prompt": current,
            "revisions": revisions,
            "locked": False,
            "evaluation": eval_result,
            "change_explanation": eval_result["change_explanation"],
        }

    def _compose_initial(
        self,
        scene: dict[str, Any],
        *,
        model: str,
        mode: str,
        bible: dict[str, Any] | None,
        reference_count: int,
    ) -> str:
        from ...simple_prompt import strip_header, unfield

        raw = " ".join(str(scene.get("prompt") or "").split())
        cleaned = BUZZWORD_RE.sub("", raw)
        if MODEL_LIMITS.get(model, {}).get("forbid_labels") and TECH_LABEL_RE.search(cleaned):
            cleaned = unfield(strip_header(cleaned)) or cleaned
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,;")

        # If structured fields were provided alongside a sparse draft, weave them cleanly
        parts: list[str] = []
        shot_size = str(scene.get("shot_size") or "").strip()
        angle = str(scene.get("camera_angle") or "").strip()
        move = str(scene.get("camera_movement") or "").strip()
        subject = str(scene.get("subject") or "").strip()
        setting = str(scene.get("environment") or (bible or {}).get("environment_bible", {}).get("primary_setting") or "").strip()
        lighting = str(scene.get("lighting") or (bible or {}).get("lighting_bible") or "").strip()
        beats = scene.get("beats") if isinstance(scene.get("beats"), list) else []

        if cleaned:
            base = cleaned
        else:
            lead = " ".join(x for x in (shot_size or "Medium shot", angle or "eye-level", move or "smooth tracking shot") if x)
            ctx = f"{lead} of {subject or 'the subject'}" + (f" in {setting}" if setting else "")
            if lighting:
                ctx += f", {lighting}"
            parts.append(ctx.rstrip(".") + ".")
            for i, beat in enumerate(beats[:4], 1):
                parts.append(f"{i}. {str(beat).strip().rstrip('.')}.")
            base = " ".join(parts)

        if mode in ("image_to_video", "reference_to_video") or reference_count > 0:
            base = FACE_OVERDESC_RE.sub("", base)
            base = re.sub(r"\s{2,}", " ", base).strip()
            if not any(k in base.lower() for k in ("starting frame", "reference", "preserving")):
                prefix = "From the starting frame, preserving subject identity and wardrobe, " if mode == "image_to_video" \
                    else "Using the attached reference identity consistently, "
                base = prefix + (base[0].lower() + base[1:] if len(base) > 1 and base[0].isupper() and not base[:3].isupper() else base)
        return base

    def _revise_once(
        self,
        prompt: str,
        evaluation: dict[str, Any],
        scene: dict[str, Any],
        *,
        model: str,
        mode: str,
        reference_count: int,
    ) -> tuple[str, str]:
        text = prompt.strip()
        notes: list[str] = []
        low = text.lower()

        # Resolve contradictory camera cues first
        if STATIC_RE.search(text) and DYNAMIC_MOVE_RE.search(text):
            text = STATIC_RE.sub("", text)
            text = re.sub(r"\s{2,}", " ", text).strip(" ,;")
            notes.append("Removed contradictory static cue alongside moving camera.")

        # Ensure silent clips do not mention mouth/lips
        if scene.get("silent") and MOUTH_RE.search(text):
            text = MOUTH_RE.sub("eyebrows and eyes shift subtly", text)
            notes.append("Replaced mouth cue in silent clip with eye/brow expression.")

        additions: list[str] = []
        if not SHOT_RE.search(text) or not ANGLE_RE.search(text) or not MOVE_RE.search(text):
            shot = str(scene.get("shot_size") or "Medium shot")
            angle = str(scene.get("camera_angle") or "eye-level")
            move = str(scene.get("camera_movement") or ("gentle slow push-in" if mode == "image_to_video" else "smooth gimbal tracking shot"))
            cam_bits = []
            if not SHOT_RE.search(text):
                cam_bits.append(shot)
            if not ANGLE_RE.search(text):
                cam_bits.append(angle)
            if not MOVE_RE.search(text):
                cam_bits.append(move)
            if cam_bits:
                additions.append(", ".join(cam_bits))
                notes.append("Added explicit cinematography framing/camera move.")

        if not LIGHT_RE.search(text):
            light = str(scene.get("lighting") or "natural directional daylight with soft contrast")
            additions.append(light)
            notes.append("Added motivated lighting.")

        if not ENV_RE.search(text) and scene.get("environment"):
            additions.append(f"in {scene['environment']}")
            notes.append("Anchored physical environment.")

        if not DIRECTION_RE.search(text) and not ENV_DYN_RE.search(text):
            additions.append("moving smoothly left-to-right as fine dust and subtle wind ripple across the background")
            notes.append("Added spatial movement direction and environmental reaction.")
        elif not DIRECTION_RE.search(text):
            additions.append("moving clearly left-to-right across the frame")
            notes.append("Clarified spatial movement direction.")
        elif not ENV_DYN_RE.search(text):
            additions.append("fine dust and natural ambient light shifting across the surface")
            notes.append("Added environmental physical response.")

        if not ACTION_VERB_RE.search(text):
            additions.append("1. The subject steps forward with deliberate physical control. 2. It turns and settles smoothly into its final stance")
            notes.append("Added concrete physical action sequence.")

        if not (re.search(r"\b1\.\s+.+\b2\.\s+", text) or re.search(r"\bthen\b|\bas\b|\bwhile\b", low)):
            additions.append("continuous natural motion as the action unfolds cleanly to its end pose")
            notes.append("Clarified temporal continuity.")

        if model == "veo" and "ambience" not in low and "sound" not in low and "dialogue" not in low:
            additions.append("natural ambient sound matching the movement, clean borderless frame")
            notes.append("Added Veo audio layer & clean-frame guidance.")

        if additions:
            sep = " " if text.endswith((".", "!", "?")) else ". "
            revised = text + sep + ", ".join(additions).rstrip(".") + "."
            return revised, " ".join(notes)
        return prompt, ""
