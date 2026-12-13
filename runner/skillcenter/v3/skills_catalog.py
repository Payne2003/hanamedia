"""HanaMedia Master Skill Engine V3.0 — Verified Built-in Skill Catalog.

Every skill follows Progressive Disclosure (Level 1 Metadata / Level 2 Instructions / Level 3 Resources)
and cites verified open-source GitHub repositories with real commit SHAs and SPDX licenses.
"""
from __future__ import annotations

from typing import Any

# Verified GitHub reference entries (live-checked via gh api on 2026-12-10)
REF_ANTHROPIC_SKILLS = {
    "repo": "anthropics/skills",
    "url": "https://github.com/anthropics/skills",
    "commit_sha": "c82f95bc9d46711013adb11f692bcd915f559ce0",
    "license": "Reference-Only (NONE SPDX)",
}
REF_AI_VIDEO_PROMPTING = {
    "repo": "raphaelbgr/ai-video-prompting",
    "url": "https://github.com/raphaelbgr/ai-video-prompting",
    "commit_sha": "7c56aac4e2890b19008cbec2860195e2688ea7e3",
    "license": "MIT",
}
REF_MCFLY_VIDEO = {
    "repo": "mcfly-tt/awesome-ai-video-prompts",
    "url": "https://github.com/mcfly-tt/awesome-ai-video-prompts",
    "commit_sha": "549015aaf1c09ee48404d28dd03917b70dfbd013",
    "license": "MIT",
}
REF_UNIQAI_VIDEO = {
    "repo": "uniqaiapp/awesome-ai-video-prompts",
    "url": "https://github.com/uniqaiapp/awesome-ai-video-prompts",
    "commit_sha": "e6871a3c36c517a539809c2258d76b96bd8e728a",
    "license": "CC-BY-4.0",
}
REF_DAIR_GUIDE = {
    "repo": "dair-ai/Prompt-Engineering-Guide",
    "url": "https://github.com/dair-ai/Prompt-Engineering-Guide",
    "commit_sha": "57673726396dd94acb23bdb1e67f27c78ee85a8e",
    "license": "MIT",
}
REF_DSPY = {
    "repo": "stanfordnlp/dspy",
    "url": "https://github.com/stanfordnlp/dspy",
    "commit_sha": "4b5fe7c313e503739e4375b325ffbf0d2d55ea67",
    "license": "MIT",
}
REF_PROMPTFOO = {
    "repo": "promptfoo/promptfoo",
    "url": "https://github.com/promptfoo/promptfoo",
    "commit_sha": "2e754b55f0676456fd21d528856acb20c887808a",
    "license": "MIT",
}
REF_FABRIC = {
    "repo": "danielmiessler/Fabric",
    "url": "https://github.com/danielmiessler/Fabric",
    "commit_sha": "0d8f539ba6861731a7cfe6b3a8665b10cde66a5d",
    "license": "MIT",
}
REF_GPT_IMAGE = {
    "repo": "freestylefly/awesome-gpt-image-2",
    "url": "https://github.com/freestylefly/awesome-gpt-image-2",
    "commit_sha": "a6a9f3f1b2c72b19dc34f7bacf0f275035aadf54",
    "license": "MIT",
}
REF_SOCIAL_SKILLS = {
    "repo": "social-media-skills/skills",
    "url": "https://github.com/social-media-skills/skills",
    "commit_sha": "f28cef2b7067ec64e79c9d85421c022c06659e03",
    "license": "MIT",
}
REF_PYSCENEDETECT = {
    "repo": "Breakthrough/PySceneDetect",
    "url": "https://github.com/Breakthrough/PySceneDetect",
    "commit_sha": "30337dd07c3ae399def2d685e3bff3c5c26518b8",
    "license": "BSD-3-Clause",
}
REF_OTIO = {
    "repo": "AcademySoftwareFoundation/OpenTimelineIO",
    "url": "https://github.com/AcademySoftwareFoundation/OpenTimelineIO",
    "commit_sha": "f09c2481a62f28a54056f27fd28443a3fdfe445b",
    "license": "Apache-2.0",
}
REF_AUTO_EDITOR = {
    "repo": "WyattBlue/auto-editor",
    "url": "https://github.com/WyattBlue/auto-editor",
    "commit_sha": "9974393021e05bc7c13f61dd2f6b45ab7eac3a2d",
    "license": "Unlicense",
}

# Domain taxonomies (exposed programmatically for Prompt Engine, Cinematography validation & UI)
CAMERA_ANGLES = (
    "Eye-level", "High Angle", "Low Angle", "Bird's-eye View", "Worm's-eye View",
    "Over-the-shoulder", "Point-of-view", "Dutch Angle", "Front View", "Rear View",
    "Side Profile", "Three-quarter View", "Top-down View",
)
SHOT_SIZES = (
    "Extreme Wide Shot", "Establishing Shot", "Wide Shot", "Full Shot",
    "Medium Wide Shot", "Medium Shot", "Medium Close-up", "Close-up",
    "Extreme Close-up", "Macro Shot", "Insert Shot", "Detail Shot",
)
CAMERA_MOVEMENTS = (
    "Static", "Pan", "Tilt", "Dolly In", "Dolly Out", "Tracking Shot",
    "Trucking Shot", "Pedestal", "Crane Shot", "Jib Shot", "Orbit Shot",
    "Drone Flyover", "Push In", "Pull Back", "Handheld", "Steadicam",
    "Gimbal Tracking", "Rack Focus", "Zoom In", "Zoom Out",
)
COMPOSITIONS = (
    "Rule of Thirds", "Leading Lines", "Symmetry", "Negative Space",
    "Foreground", "Midground", "Background", "Framing", "Depth of Field",
    "Scale Comparison", "Perspective", "Visual Hierarchy",
)
LIGHTING_STYLES = (
    "Natural Daylight", "Soft Lighting", "Hard Lighting", "Backlighting",
    "Side Lighting", "Rim Lighting", "Volumetric Lighting", "Golden Hour",
    "Blue Hour", "Practical Lighting", "Low-key Lighting", "High-key Lighting",
)
ACTION_PRIMITIVES = (
    "Walking", "Running", "Jumping", "Falling", "Turning", "Reaching",
    "Holding", "Pushing", "Pulling", "Chasing", "Escaping", "Defending",
    "Interacting", "Looking", "Facial Reactions", "Body Posture Changes",
)
VIDEO_ANALYSIS_INTERVALS = (0.5, 1.0, 2.0, 3.0, 5.0, 8.0, "auto_shot_boundary")
SCRIPT_GENRES = (
    "Wildlife Documentary", "Engineering Documentary", "Human Survival Documentary",
    "Historical Documentary", "Science Documentary", "Educational Video",
    "Cinematic Storytelling", "YouTube Shorts", "Social Media Video", "Product Video",
)
PROMPT_DIMENSIONS = (
    "Scene Objective", "Scene Context", "Subject Description", "Character Identity",
    "Physical Appearance", "Initial Position", "Action Sequence", "Subject Movement",
    "Object Interaction", "Physical Reaction", "Environment", "Environment Dynamics",
    "Camera Angle", "Shot Size", "Camera Movement", "Composition",
    "Lens Characteristics", "Lighting", "Color Tone", "Atmosphere",
    "Temporal Progression", "Spatial Continuity", "Audio Instructions",
    "Visual Constraints", "Negative Constraints", "Output Requirements",
)


def _model_skill(
    skill_id: str,
    name: str,
    description: str,
    capabilities: dict[str, Any],
    instructions: str,
    good_example: dict[str, str],
    bad_example: dict[str, str],
    refs: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "skill_id": skill_id,
        "name": name,
        "description": description,
        "version": "3.0.0",
        "category": "model_specific",
        "enabled": True,
        "agents": ["prompt_engineer", "prompt_critic"],
        "activation_conditions": {"model": skill_id.replace("model-", "")},
        "input_schema": {"scene_plan": "object", "mode": "text_to_video|image_to_video|reference_to_video", "bible": "object"},
        "output_schema": {"prompt": "string", "negative_prompt": "string", "recommended_params": "object"},
        "instructions": instructions,
        "workflow": [
            "Verify requested mode, duration, aspect ratio, and reference count against model capabilities.",
            "Adapt action density, camera phrasing, audio cues, and reference syntax to the target model.",
            "Strip unsupported parameters or unsupported negative-prompt directives into positive framing.",
            "Run model compatibility checks and emit correction notes for known failure modes.",
        ],
        "examples": [good_example],
        "negative_examples": [bad_example],
        "validation_rules": [
            f"Duration must be within {capabilities['supported_duration']}.",
            f"Aspect ratio must be in {capabilities['supported_aspect_ratio']}.",
            "Never claim model capabilities that the provider does not support.",
        ],
        "quality_rubric": {"model_compatibility": 10, "action_clarity": 15, "cinematography": 15},
        "dependencies": ["prompt-engineering-v4", "cinematography-v3"],
        "source_references": refs,
        "test_cases": [
            {"name": "Capability matrix complete", "must_contain": ["Input Modes", "Known Limitations", "Failure"], "must_not_contain": []},
        ],
        "changelog": [{"version": "3.0.0", "date": "2026-12-10", "note": "Model-specific V3.0 capability & prompting skill", "by": "HanaMedia"}],
        "model_capabilities": capabilities,
    }


def builtin_skills_v3() -> list[dict[str, Any]]:
    """Return the complete catalog of V3.0/V4.0 HanaMedia skills."""
    skills: list[dict[str, Any]] = [
        # 1. Video Analysis Skill V3.0
        {
            "skill_id": "video-analysis-v3",
            "name": "Timeline Video Analysis V3.0",
            "description": "Precision timeline video analysis across 0.5s–8s intervals or automatic shot boundaries with multi-frame motion evidence and observed-vs-inferred separation.",
            "version": "3.0.0",
            "category": "video_analysis",
            "enabled": True,
            "agents": ["video_analyst", "action_analyst"],
            "activation_conditions": {"tasks": ["analyze_video", "reverse_engineer", "timeline_breakdown"], "requires_video": True},
            "input_schema": {"video_path": "string", "interval_seconds": "0.5|1|2|3|5|8|auto_shot_boundary", "frames_pack": "optional path"},
            "output_schema": {
                "hierarchy": "Chapter -> Sequence -> Scene -> Shot",
                "segments": "[{start_time, end_time, shot_duration, main_subject, secondary_subjects, environment, character_appearance, character_position, character_direction, character_action, facial_expression, body_language, object_interaction, subject_movement, camera_angle, camera_movement, shot_size, lens_characteristics, composition, lighting, color_palette, atmosphere, background_movement, transition_type, sound_events, narrative_purpose, hook, continuity_information, observed_facts, inferred_notes, confidence}]",
            },
            "instructions": """Analyze video strictly along its temporal timeline using consecutive frames (minimum 3 frames per shot: start, mid, end) rather than a single static frame.
Supported analysis intervals: 0.5s, 1s, 2s, 3s, 5s, 8s, or automatic shot boundary detection.
Hierarchy: distinguish Shot (continuous camera take), Scene (same time/place unit), Sequence (connected dramatic arc), and Chapter (major thematic block).
For EVERY segment record all 28 timeline attributes: Start Time, End Time, Shot Duration, Main Subject, Secondary Subjects, Environment, Character Appearance, Character Position, Character Direction, Character Action, Facial Expression, Body Language, Object Interaction, Subject Movement, Camera Angle, Camera Movement, Shot Size, Lens Characteristics, Composition, Lighting, Color Palette, Atmosphere, Background Movement, Transition Type, Sound Events, Narrative Purpose, Hook, and Continuity Information.
Evidence discipline:
- Separate directly OBSERVED details from INFERRED interpretations.
- Mark unobservable details as UNKNOWN or LOW CONFIDENCE.
- NEVER fabricate exact focal lengths (e.g., '85mm f/1.4'), camera speeds, or unseen off-screen actions without visual evidence.""",
            "workflow": [
                "Inspect video metadata via FFprobe/FFmpeg (duration, FPS, resolution, audio streams).",
                "Detect shot boundaries or sample consecutive frames at the requested interval (0.5s/1s/2s/3s/5s/8s/auto).",
                "Group shots into Scenes, Sequences, and Chapters.",
                "Extract all 28 timeline attributes per segment using multi-frame comparison to determine motion and camera vectors.",
                "Tag every uncertain field as UNKNOWN or LOW CONFIDENCE and split observed_facts from inferred_notes.",
            ],
            "examples": [
                {
                    "title": "Wildlife 2.8s shot breakdown",
                    "output": "Shot 01 (00:00.0–00:02.8, 2.8s) | Main Subject: adult snow leopard on granite ledge (left third, facing right) | Action: crouches, front paws compress, tail lowers before leap | Camera: Medium Wide Shot, Eye-level, Tracking right (observed parallax on background ridge) | Lens: UNKNOWN (shallow DOF observed) | Confidence: HIGH.",
                },
            ],
            "negative_examples": [
                {
                    "title": "Single-frame hallucination",
                    "bad": "Shot 1: Shot on ARRI Alexa 85mm f/1.2, the leopard feels angry and thinks about its cubs.",
                    "reason": "Fabricates unobservable camera hardware/focal length and anthropomorphizes internal emotions without visual evidence.",
                },
            ],
            "validation_rules": [
                "Every segment must have start_time < end_time and positive shot_duration.",
                "At least 2 consecutive frames must be compared before stating subject or camera movement.",
                "Unverified lens/hardware specs must be marked UNKNOWN.",
                "Observed facts and inferred interpretations must be separated.",
            ],
            "quality_rubric": {"timeline_accuracy": 25, "motion_evidence": 25, "cinematography_precision": 25, "evidence_honesty": 25},
            "dependencies": ["action-analysis-v3", "cinematography-v3"],
            "source_references": [REF_PYSCENEDETECT, REF_ANTHROPIC_SKILLS, REF_AI_VIDEO_PROMPTING],
            "test_cases": [
                {"name": "Enforces UNKNOWN/LOW CONFIDENCE", "must_contain": ["UNKNOWN", "LOW CONFIDENCE", "Shot", "Sequence", "Chapter"], "must_not_contain": []},
            ],
            "changelog": [{"version": "3.0.0", "date": "2026-12-10", "note": "Upgraded from single-shot analyzer to 28-field timeline analysis V3.0", "by": "HanaMedia"}],
        },
        # 2. Action Analysis Skill V3.0
        {
            "skill_id": "action-analysis-v3",
            "name": "Action & Motion Analysis V3.0",
            "description": "Structured 15-field physical action analysis for humans, multi-character interactions, wildlife ethology, and mechanical kinematics with an Action Timeline.",
            "version": "3.0.0",
            "category": "action_analysis",
            "enabled": True,
            "agents": ["action_analyst", "video_analyst", "prompt_engineer"],
            "activation_conditions": {"tasks": ["analyze_action", "plan_motion", "wildlife", "mechanical", "human_action"]},
            "input_schema": {"frames_or_scene": "object", "domain": "human|wildlife|mechanical|mixed"},
            "output_schema": {
                "actors": "[{actor_id, species_or_role}]",
                "action_timeline": "[{t_start, t_end, actor, target, initial_state, trigger, action, movement_direction, movement_speed, body_part_involved, contact_point, physical_reaction, secondary_reaction, environmental_reaction, final_state, action_duration, continuity}]",
            },
            "instructions": """Decompose every physical action into 15 explicit fields:
Actor, Target, Initial State, Trigger, Action, Movement Direction, Movement Speed, Body Part Involved, Contact Point, Physical Reaction, Secondary Reaction, Environmental Reaction, Final State, Action Duration, Continuity.
Core motion vocabulary: Walking, Running, Jumping, Falling, Turning, Reaching, Holding, Pushing, Pulling, Chasing, Escaping, Defending, Interacting, Looking, Facial Reactions, Body Posture Changes.
Domain rules:
- Multi-character scenes: track each actor independently; specify exact spatial relationship and contact points.
- Wildlife videos: analyze each individual animal's observable locomotion, gaze, ear/tail posture, predator-prey trajectory, and terrain reaction (dust, snow spray, splashed water); strictly distinguish observable behavior from emotional interpretation; preserve true anatomy and biomechanics.
- Mechanical/engineering videos: specify moving components, kinematic mechanism (rotation, hydraulic extension, gear engagement), mechanical contact/load transfer, operation sequence, object scale, and spatial tolerances.
- Build a chronological Action Timeline (t_start → t_end).
- NEVER use vague fillers like 'dramatic movement' or 'cinematic action' without stating concrete physical verbs and body/machine parts.""",
            "workflow": [
                "Enumerate every distinct actor or mechanical assembly in the shot.",
                "Identify initial pose/state and causal trigger for each beat.",
                "Record exact physical verb, moving body/machine part, direction, speed, and contact point.",
                "Specify primary physical reaction, secondary follow-through, and environmental response (dust, spray, recoil).",
                "Record final pose/position to hand off cleanly to the next shot's Continuity.",
            ],
            "examples": [
                {
                    "title": "Mechanical hydraulic excavator arm",
                    "output": "0.0–3.2s | Actor: excavator boom & steel bucket | Trigger: hydraulic piston extends smoothly | Action: bucket teeth bite into wet clay bank (left-to-right sweep, steady medium speed) | Contact: steel teeth into clay | Environmental Reaction: heavy clods shear loose and tumble downslope | Final State: bucket curls upward full of clay.",
                },
            ],
            "negative_examples": [
                {
                    "title": "Vague non-physical action description",
                    "bad": "The lion performs an epic, dramatic cinematic action with intense movement.",
                    "reason": "Zero concrete actor mechanics, direction, contact point, or physical reaction.",
                },
            ],
            "validation_rules": [
                "Every action beat must name Actor, concrete physical verb, Movement Direction, and Final State.",
                "Multi-character shots must describe each actor separately.",
                "Wildlife descriptions must separate observed behavior from emotion.",
                "Reject vague filler phrases ('dramatic movement', 'cinematic action') when no concrete verb is present.",
            ],
            "quality_rubric": {"physical_specificity": 30, "cause_and_reaction": 25, "domain_realism": 25, "continuity_handoff": 20},
            "dependencies": [],
            "source_references": [REF_AI_VIDEO_PROMPTING, REF_DAIR_GUIDE],
            "test_cases": [
                {"name": "Covers 15 action fields and domains", "must_contain": ["Contact Point", "Environmental Reaction", "Action Timeline", "Wildlife", "Mechanical"], "must_not_contain": []},
            ],
            "changelog": [{"version": "3.0.0", "date": "2026-12-10", "note": "Full 15-field Action Analysis V3.0 with wildlife & mechanical rules", "by": "HanaMedia"}],
        },
        # 3. Cinematography Skill V3.0
        {
            "skill_id": "cinematography-v3",
            "name": "Cinematography & Visual Direction V3.0",
            "description": "Professional camera language covering 13 camera angles, 12 shot sizes, 20 camera movements, optical zoom vs physical move, 12 composition principles, and 12 lighting setups.",
            "version": "3.0.0",
            "category": "cinematography",
            "enabled": True,
            "agents": ["cinematographer", "director", "prompt_engineer"],
            "activation_conditions": {"tasks": ["plan_camera", "write_prompt", "analyze_video", "direct_scene"]},
            "input_schema": {"scene_objective": "string", "action_timeline": "list", "style_bible": "object"},
            "output_schema": {"camera_angle": "string", "shot_size": "string", "camera_movement": "string", "composition": "string", "lighting": "string", "narrative_motivation": "string"},
            "instructions": f"""Apply authentic film-direction grammar with narrative motivation for every camera decision.
Camera Angles (13): {', '.join(CAMERA_ANGLES)}.
Shot Sizes (12): {', '.join(SHOT_SIZES)}.
Camera Movements (20): {', '.join(CAMERA_MOVEMENTS)}.
Composition (12): {', '.join(COMPOSITIONS)}.
Lighting (12): {', '.join(LIGHTING_STYLES)}.
Critical film rules:
1. Distinguish optical zoom (Zoom In/Out: focal length changes, background perspective compresses/expands, camera stationary) from physical camera movement (Dolly In/Out, Push In/Pull Back: perspective parallax shifts across foreground/background).
2. Distinguish camera movement from subject movement — state both explicitly so generators do not confuse subject motion with camera drift.
3. ONE motivated camera move per clip (max). For a locked frame, write 'static, camera completely still'.
4. Never stack contradictory moves (e.g., 'static tripod' + 'dynamic handheld orbit') or add unnecessary camera moves just to sound complex.
5. Every angle, shot size, and lighting choice must state its narrative purpose (scale, intimacy, tension, reveal, spatial clarity).""",
            "workflow": [
                "Read scene narrative objective and primary subject movement vector.",
                "Select shot size and camera angle that serve emotional distance and spatial clarity.",
                "Choose at most ONE physical camera move (or explicit 'static, camera completely still').",
                "Define foreground/midground/background composition and depth of field.",
                "Specify motivated lighting direction, quality (soft/hard), and color temperature consistent with Lighting Bible.",
            ],
            "examples": [
                {
                    "title": "Motivated low-angle tracking shot",
                    "output": "Low Angle Medium Wide Shot, smooth gimbal tracking shot parallel to the running wolves on the right third, tall frost-covered grass sweeping across foreground, golden hour backlighting creating warm rim light along fur edges.",
                },
            ],
            "negative_examples": [
                {
                    "title": "Contradictory stacked camera moves",
                    "bad": "Static locked-off shot with fast 360 orbit drone zoom handheld whip pan.",
                    "reason": "Contradictory camera instructions cause AI video generators to produce warped jitter.",
                },
            ],
            "validation_rules": [
                "Maximum ONE primary camera movement per clip.",
                "Never combine Static with Pan/Dolly/Orbit/Handheld/Drone in the same shot.",
                "Distinguish optical zoom from physical dolly/push-in.",
                "Camera selection must support narrative purpose.",
            ],
            "quality_rubric": {"camera_grammar": 30, "composition": 25, "lighting_motivation": 25, "non_contradiction": 20},
            "dependencies": [],
            "source_references": [REF_AI_VIDEO_PROMPTING, REF_MCFLY_VIDEO, REF_UNIQAI_VIDEO],
            "test_cases": [
                {"name": "Includes full camera taxonomy & single-move rule", "must_contain": ["Eye-level", "Dolly In", "Rule of Thirds", "Golden Hour", "optical zoom"], "must_not_contain": []},
            ],
            "changelog": [{"version": "3.0.0", "date": "2026-12-10", "note": "Complete Cinematography V3.0 taxonomy and single-move rule", "by": "HanaMedia"}],
        },
        # 4. Script Writing Skill V3.0
        {
            "skill_id": "script-writing-v3",
            "name": "Structured Script & Storytelling V3.0",
            "description": "Multi-genre narrative scripting (10 genres) with retention architecture, separated Script/Visual/Prompt/Voiceover/Editing/Audio layers, and strict adherence to locked duration/scene constraints.",
            "version": "3.0.0",
            "category": "script_writing",
            "enabled": True,
            "agents": ["scriptwriter", "director", "research"],
            "activation_conditions": {"tasks": ["write_script", "plan_story", "outline_script"]},
            "input_schema": {"topic": "string", "genre": "string", "target_duration": "number", "locked_constraints": "object"},
            "output_schema": {
                "topic": "string", "target_audience": "string", "narrative_objective": "string",
                "hook": "string", "story_structure": "object", "chapters": "list",
                "scenes": "[{scene_id, script_content, visual_direction, video_prompt, voiceover, editing_notes, audio_notes}]",
            },
            "instructions": f"""Write grounded, high-retention video scripts across 10 supported genres: {', '.join(SCRIPT_GENRES)}.
Every script defines: Topic, Target Audience, Narrative Objective, Hook, Story Structure, Chapter Structure, Scene Structure, Visual Narrative, Emotional Progression, Information Progression, Retention Strategy, Transition Logic, and Ending.
Retention toolkit (use authentically, NEVER fake clickbait or fabricated facts):
- Opening Hook (first 3–5 seconds visual + stakes), Curiosity Gap, Open Loop → Payoff, Pattern Interrupt, Escalation, Contrast, Visual Reveal, Narrative Transition.
Strict Layer Separation — for every scene separate:
1. Script Content (narrative beat)
2. Visual Direction (what appears on screen)
3. Video Prompt (passed to Prompt Engineering V4.0)
4. Voiceover (clean spoken text, if narration is used)
5. Editing Notes (cut type, pacing)
6. Audio Notes (ambience, music mood shift)
ALWAYS respect user-locked total duration, scene count, and production rules.""",
            "workflow": [
                "Clarify topic, genre, target audience, narrative objective, and locked duration/scene constraints.",
                "Design opening Hook, chapter arcs, open loops, escalation beats, and authentic payoff ending.",
                "Break each chapter into scenes with clear visual progression and transitions.",
                "Populate all 6 separated layers per scene without mixing technical prompt syntax into voiceover.",
                "Verify total runtime and factual accuracy; remove cliches and hollow filler lines.",
            ],
            "examples": [
                {
                    "title": "Engineering Documentary opening scene",
                    "output": "Scene 01 | Script: Establish extreme endurance stakes | Visual: Wide aerial of high-altitude aircraft slicing thin clouds | Voiceover: 'For forty continuous hours, the cabin never touches the ground.' | Editing: Hard cut on wingtip glint | Audio: Low turbine hum, sparse pulse.",
                },
            ],
            "negative_examples": [
                {
                    "title": "Clickbait cliché & unseparated layers",
                    "bad": "Hey guys smash subscribe! You won't believe what happens next in 4K cinematic ultra realistic!",
                    "reason": "Uses hollow clickbait clichés and mixes video prompt buzzwords into spoken script.",
                },
            ],
            "validation_rules": [
                "Separate Script Content, Visual Direction, Video Prompt, Voiceover, Editing Notes, and Audio Notes.",
                "Respect locked duration and scene counts.",
                "No fabricated statistics, fake hooks, or cliché filler lines.",
            ],
            "quality_rubric": {"narrative_hook": 20, "retention_structure": 25, "visual_storytelling": 25, "layer_separation": 15, "constraint_compliance": 15},
            "dependencies": ["cinematography-v3"],
            "source_references": [REF_SOCIAL_SKILLS, REF_FABRIC, REF_AI_VIDEO_PROMPTING],
            "test_cases": [
                {"name": "Covers 10 genres and 6 separated layers", "must_contain": ["Wildlife Documentary", "Engineering Documentary", "Voiceover", "Editing Notes", "Audio Notes"], "must_not_contain": []},
            ],
            "changelog": [{"version": "3.0.0", "date": "2026-12-10", "note": "Upgraded Script Writing to 10-genre V3.0 with 6 separated layers", "by": "HanaMedia"}],
        },
        # 5. Prompt Engineering Skill V4.0 (Highest Priority)
        {
            "skill_id": "prompt-engineering-v4",
            "name": "Prompt Engineering Engine V4.0",
            "description": "High-craft visual prompt engineering using 26 selectable components, a 10-stage composition/critique/revision pipeline, and model-aware optimization without keyword stuffing.",
            "version": "4.0.0",
            "category": "prompt_engineering",
            "enabled": True,
            "agents": ["prompt_engineer", "prompt_critic", "director"],
            "activation_conditions": {"tasks": ["write_prompt", "optimize_prompt", "evaluate_prompt", "revise_prompt"]},
            "input_schema": {"scene_brief": "object", "model": "string", "mode": "string", "bible": "object", "locked": "bool"},
            "output_schema": {"prompt": "string", "selected_components": "list", "evaluation": "object", "revisions": "int"},
            "instructions": f"""Compose natural, vivid, director-grade prompts that describe concrete visual reality instead of stuffing empty buzzwords ('cinematic 4K ultra realistic masterpiece').
Selectable 26 components (choose ONLY what serves this shot — never force all 26 into one prompt):
{', '.join(f'{i}. {c}' for i, c in enumerate(PROMPT_DIMENSIONS, 1))}.
10-Stage Prompt Generation Pipeline:
Scene Understanding -> Action Planning -> Camera Planning -> Environment Planning -> Prompt Composition -> Model Adaptation -> Continuity Validation -> Quality Evaluation -> Prompt Revision -> Final Output.
Applied Prompt Engineering Techniques:
- Few-shot & Example-based Prompting, Role-based Direction, Structured Context Engineering, Instruction Hierarchy, Constraint-based Generation, Task Decomposition, Critic-and-Revision (bounded to max 2 passes), Rubric-based 100-point Evaluation, Schema Validation, Model-specific Optimization.
Hard Guardrails:
1. NEVER ask models to expose private chain-of-thought; emit verifiable plans, rubrics, and revised prompts only.
2. Every clip prompt must be self-contained (generators do not remember prior clips).
3. In Image-to-Video or Reference-to-Video, do NOT over-describe facial features already locked in the reference image (less face text = stronger likeness).
4. In silent clips, NEVER mention mouth, lips, or speaking (triggers unwanted speech generation).
5. NEVER auto-modify prompts locked by the user or imported directly from ChatGPT.""",
            "workflow": [
                "Scene Understanding: extract narrative objective, actors, setting, and continuity state.",
                "Action Planning: select 1–3 concrete physical beats with clear direction and reaction.",
                "Camera Planning: pick shot size, angle, and at most ONE motivated camera move.",
                "Environment Planning: establish lighting, atmosphere, and environmental response.",
                "Prompt Composition: weave selected components into natural, concise, unambiguous prose.",
                "Model Adaptation: apply target model skill rules (Muse/Veo/Flow/Seedance/Kling/Hailuo/Image).",
                "Continuity Validation: check against Global Production Bible (wardrobe, props, direction, lighting).",
                "Quality Evaluation: score with 100-point rubric across 10 categories.",
                "Prompt Revision: if score < 85 and not locked/ChatGPT, apply targeted fixes (max 2 passes).",
                "Final Output: emit clean final prompt + rubric report.",
            ],
            "examples": [
                {
                    "title": "Wildlife chase prompt (V4.0 quality)",
                    "prompt": "Medium wide eye-level tracking shot following a snow leopard sprinting left to right across a wind-swept Himalayan scree slope at cold golden hour. 1. The leopard pushes off a granite boulder, loose gravel scattering beneath its hind paws as it closes distance on a fleeing blue sheep. 2. The sheep cuts sharply upslope, hooves kicking fine snow into the sunlit air while the leopard banks hard to pursue. Smooth gimbal tracking parallel to the animals, shallow depth of field, natural documentary color, crisp wind and crunching stone ambience.",
                },
            ],
            "negative_examples": [
                {
                    "title": "Buzzword soup without physical direction",
                    "bad": "Epic cinematic 8K ultra realistic masterpiece snow leopard amazing dramatic movement trending on artstation.",
                    "reason": "No shot size, no camera move, no physical action sequence, no spatial direction, stuffed with meaningless buzzwords.",
                },
            ],
            "validation_rules": [
                "Prompt must be self-contained and concrete.",
                "No contradictory camera or lighting cues.",
                "Bounded auto-revision (<= 2 iterations); zero auto-edits on locked or ChatGPT prompts.",
                "Never request or print private chain-of-thought.",
            ],
            "quality_rubric": {
                "scene_accuracy": 15, "action_clarity": 15, "cinematography": 15,
                "character_consistency": 10, "environment_consistency": 10, "temporal_continuity": 10,
                "model_compatibility": 10, "visual_realism": 5, "instruction_clarity": 5, "constraint_compliance": 5,
            },
            "dependencies": ["action-analysis-v3", "cinematography-v3", "continuity-bible-v3"],
            "source_references": [REF_DAIR_GUIDE, REF_AI_VIDEO_PROMPTING, REF_DSPY, REF_PROMPTFOO, REF_MCFLY_VIDEO],
            "test_cases": [
                {"name": "Contains 10-stage pipeline & locked-prompt guard", "must_contain": ["Scene Understanding", "Prompt Revision", "locked", "ChatGPT"], "must_not_contain": []},
            ],
            "changelog": [{"version": "4.0.0", "date": "2026-12-10", "note": "Master Prompt Engineering V4.0 with 26 dimensions, 10-stage pipeline & 100-pt rubric", "by": "HanaMedia"}],
        },
        # 6. Continuity & Character Consistency Bible V3.0
        {
            "skill_id": "continuity-bible-v3",
            "name": "Global Production Bible & Continuity V3.0",
            "description": "Maintains an 11-part Global Production Bible integrated with Character Master and audits every scene for spatial, wardrobe, prop, lighting, and temporal continuity.",
            "version": "3.0.0",
            "category": "continuity",
            "enabled": True,
            "agents": ["continuity", "prompt_engineer", "prompt_critic"],
            "activation_conditions": {"tasks": ["continuity_check", "build_bible", "multi_scene"]},
            "input_schema": {"project_id": "string", "scenes": "list", "characters": "list"},
            "output_schema": {
                "bible": "{character_bible, environment_bible, object_bible, vehicle_bible, visual_style_bible, camera_style_bible, lighting_bible, color_palette, narrative_state, spatial_state, temporal_state}",
                "continuity_issues": "list",
            },
            "instructions": """Maintain an 11-part Global Production Bible synchronized with HanaMedia Character Master:
1. Character Bible · 2. Environment Bible · 3. Object Bible · 4. Vehicle Bible · 5. Visual Style Bible · 6. Camera Style Bible · 7. Lighting Bible · 8. Color Palette · 9. Narrative State · 10. Spatial State · 11. Temporal State.
Before finalizing scene N, read scene N-1's end state:
- End state of previous shot, character position, facing/movement direction (180-degree screen direction), ongoing action, visible props/objects, lighting condition, environment state, and relative camera position.
Actively guard against all 10 continuity failures:
1. Face/identity drift · 2. Unexplained wardrobe change · 3. Object/prop color change · 4. Character scale shift · 5. Teleportation · 6. Reversed movement direction · 7. Action restarting from scratch · 8. Character randomly staring into camera · 9. Illogical environment jump · 10. Unrequested extra objects/actors.""",
            "workflow": [
                "Sync fixed identities and approved Master images from CharacterRegistry.",
                "Compile Environment, Object, Vehicle, Style, Camera, Lighting, and Color Palettes.",
                "Track Narrative, Spatial, and Temporal states across consecutive scenes.",
                "Flag any of the 10 continuity breaks and output concrete prompt adjustments.",
            ],
            "examples": [
                {
                    "title": "Screen-direction handoff",
                    "output": "Scene 01 ends with LEOPARD_MOTHER exiting frame-right on rocky ridge under cold golden hour light -> Scene 02 opens with LEOPARD_MOTHER entering frame-left moving left-to-right under the same cold golden hour directional light.",
                },
            ],
            "negative_examples": [
                {
                    "title": "Teleporting & reversed direction",
                    "bad": "Scene 1 ends climbing left-to-right in snow; Scene 2 starts sitting right-to-left in sunny green meadow with no cut transition.",
                    "reason": "Breaks spatial continuity, lighting continuity, and screen direction simultaneously.",
                },
            ],
            "validation_rules": [
                "All 11 Production Bible sections must be initialized for multi-scene projects.",
                "Screen direction and lighting must match across continuous shots unless a deliberate time/place transition is specified.",
            ],
            "quality_rubric": {"character_consistency": 35, "spatial_continuity": 35, "lighting_and_props": 30},
            "dependencies": [],
            "source_references": [REF_AI_VIDEO_PROMPTING, REF_ANTHROPIC_SKILLS],
            "test_cases": [
                {"name": "Covers 11 Bible parts and 10 continuity guards", "must_contain": ["Character Bible", "Spatial State", "180-degree", "Teleportation"], "must_not_contain": []},
            ],
            "changelog": [{"version": "3.0.0", "date": "2026-12-10", "note": "Global Production Bible V3.0 integrated with Character Master", "by": "HanaMedia"}],
        },
        # 7–13. Model-Specific Prompt Skills (Veo, Flow, Muse, Seedance, Kling, Hailuo, Image Gen)
        _model_skill(
            "model-veo",
            "Google Veo Prompt Skill V3.0",
            "Model-specific prompting skill for Google Veo 3 / 3.1 covering 4–8s duration, native audio direction, single camera move, and safety filter discipline.",
            {
                "input_modes": ["text_to_video", "image_to_video", "reference_to_video"],
                "supported_duration": "4-8s (8s standard in HanaMedia Veo workflow)",
                "supported_aspect_ratio": ["16:9", "9:16"],
                "reference_image_capability": "Up to 3 reference images (subject/style depending on tier)",
                "multi_shot_capability": "Single continuous shot preferred; explicit timestamp cuts supported in Veo 3.1",
                "camera_instruction_support": "High — responds reliably to one explicit camera move",
                "character_reference_support": "Supported via reference images + consistent wardrobe/attribute anchors",
                "audio_support": "Native synchronized audio (dialogue, SFX, ambience) — always direct explicitly",
                "negative_prompt_support": "Prefer positive clean-frame wording; separate negative_prompt supported on API",
                "recommended_prompt_length": "60-180 words (concise, self-contained)",
                "known_limitations": ["Contradictory camera moves cause drift", "Mentioning mouth/lips in silent clips triggers speech", "On-screen text/captions may appear unless clean frame specified"],
            },
            """Input Modes: text_to_video, image_to_video, reference_to_video.
Supported Duration: 4–8s (8s default in HanaMedia). Aspect Ratios: 16:9, 9:16.
Recommended Prompt Structure: [Shot size + Angle + Single Camera Move] + [Subject + Identity/Wardrobe] + [1–2 Concrete Physical Action Beats] + [Setting + Lighting + Color] + [Named Audio Layer using sound verbs].
Known Limitations & Failure Corrections:
- Failure: vague drift -> Correction: specify ONE camera move or 'static, camera completely still'.
- Failure: unwanted dialogue -> Correction: never mention mouth/lips/speaking; specify 'natural ambience only, no dialogue'.
- Failure: face drift with reference image -> Correction: remove detailed facial descriptions and let the reference carry likeness.""",
            {"title": "Veo 3.1 8s documentary shot", "prompt": "Medium tracking shot at eye level moving smoothly beside a red fox trotting left-to-right across fresh winter snow at golden hour. The fox pauses, tilts its ears forward, and pounces cleanly into a snowdrift, powder bursting around its paws. Crisp snow crunch and soft winter wind ambience, no dialogue, clean borderless frame."},
            {"title": "Veo overstuffed silent shot", "bad": "Static dolly orbit shot, the fox's mouth opens dramatically, no text no watermark no blur 8K.", "reason": "Contradictory camera moves, triggers unwanted speech via 'mouth opens', uses weak negative list instead of positive clean-frame wording."},
            [REF_AI_VIDEO_PROMPTING, REF_UNIQAI_VIDEO],
        ),
        _model_skill(
            "model-flow",
            "Google Flow Prompt Skill V3.0",
            "Model-specific skill for Google Flow (Veo / Gemini Omni Flash pipeline) with strict complexity budget, frame-to-video continuity, and refusal debugging.",
            {
                "input_modes": ["text_to_video", "image_to_video", "reference_to_video"],
                "supported_duration": "8s standard clip in Google Flow",
                "supported_aspect_ratio": ["16:9", "9:16"],
                "reference_image_capability": "First/last frame & asset ingredients (keep text minimal on reference faces)",
                "multi_shot_capability": "Best as 1 continuous shot per 8s generation",
                "camera_instruction_support": "High — single camera verb at front of prompt",
                "character_reference_support": "High via Flow Ingredients / Reference Studio",
                "audio_support": "Native audio — direct ambience and speaker labels explicitly",
                "negative_prompt_support": "Positive phrasing required in prompt body",
                "recommended_prompt_length": "55-150 words",
                "known_limitations": ["Exceeding 2 action beats drops beats silently", "State changes (e.g. door opening + clothes changing) fail inside one clip -> split into a cut"],
            },
            """Input Modes: text_to_video, image_to_video (first frame), reference_to_video (Ingredients).
Supported Duration: 8s. Aspect Ratios: 16:9, 9:16.
Field order: Camera & Framing -> Subject & Action (max 2 beats) -> Environment & Lighting -> Audio layer.
Known Limitations & Failure Corrections:
- Failure: dropped second/third action -> Correction: cap at 2 clear physical beats per 8s clip.
- Failure: hand-to-object warp or impossible state change -> Correction: split into cutaway + result shot instead of forcing inside one continuous take.""",
            {"title": "Google Flow Ingredients clip", "prompt": "Slow cinematic push-in, medium shot of the engineer from the reference image inspecting a turbine rotor inside a softly lit hangar. He raises a calibrated torque wrench to tighten one steel bolt, metallic click echoing lightly against distant workshop hum."},
            {"title": "Flow overloaded 5-beat clip", "bad": "He enters the room, changes clothes, opens three lockers, builds an engine, and flies away in one shot.", "reason": "Violates 2-beat complexity budget and forces impossible in-shot state changes."},
            [REF_AI_VIDEO_PROMPTING],
        ),
        _model_skill(
            "model-muse",
            "Meta Muse Prompt Skill V3.0",
            "Model-specific skill for Meta Muse (HanaMedia primary studio backend): 2–10s clips, natural English prose + numbered 2–4 continuous action beats, up to 10 reference images, zero technical labels.",
            {
                "input_modes": ["text_to_video", "image_to_video", "reference_to_video"],
                "supported_duration": "2-10s (10s source, optional 8s trim in editorial)",
                "supported_aspect_ratio": ["16:9", "9:16", "1:1", "4:3", "3:4"],
                "reference_image_capability": "Up to 10 reference images attached per prompt",
                "multi_shot_capability": "Best as continuous single-shot action with 2–4 sequential numbered beats",
                "camera_instruction_support": "High with plain natural English ('medium shot, camera tracking close')",
                "character_reference_support": "Strong with attached Master/Scene reference images",
                "audio_support": "Natural speech & sound follows prompt language — always write English for English video",
                "negative_prompt_support": "Avoid long negative lists; keep natural positive phrasing",
                "recommended_prompt_length": "45-130 words, zero pipe '|' or 'ENVIRONMENT:' labels",
                "known_limitations": ["Technical labels ('SCENE 1 | Duration 8s | CAMERA:') stiffen motion", "Vietnamese prompt text causes Vietnamese speech output", "Long negative constraint lists cause rigid frozen motion"],
            },
            """Input Modes: text_to_video, image_to_video, reference_to_video (up to 10 attached reference images).
Supported Duration: 2–10s. Aspect Ratios: 16:9, 9:16, 1:1, 4:3, 3:4.
Recommended Prompt Structure (HanaMedia Muse Verified Style):
1. One natural context sentence: subject(s) with exact count, location, shot size, single camera behavior, natural documentary lighting & color.
2. 2–4 numbered sequential action beats ('1. ... 2. ... 3. ... 4. ...') with concrete physical contact, velocity, and environmental response.
3. Optional brief cadence + natural sound sentence ('Continuous action, no pauses. Only natural sounds of ...').
Known Limitations & Failure Corrections:
- Failure: stiff robotic clip -> Correction: strip 'SCENE/Duration/CAMERA:' labels and write plain natural English prose.
- Failure: wrong animal count -> Correction: explicitly state exact count ('exactly two wolves, the same two throughout').""",
            {"title": "Meta Muse 10s wildlife beat prompt", "prompt": "Exactly two bighorn rams on a dusty mountain ledge, medium shot, camera tracking close at high speed, realistic BBC documentary look, natural afternoon light. 1. Both rams rear up and charge straight at each other. 2. Their horns slam together with a sharp crack, dust exploding around their hooves. 3. The larger ram drives forward and shoves the rival back toward the slope edge. 4. The smaller ram stumbles and bolts downhill. Very fast, continuous action, no pauses."},
            {"title": "Muse rigid labeled template", "bad": "SCENE 001 | Duration 8s | ENVIRONMENT: rocks | CAMERA: 0-2s pan, 2-5s zoom | NEGATIVE: no blur, no morph, no artifacts, no text, no extra limbs.", "reason": "Labeled headers and stacked negative blocks degrade Meta Muse motion fluidity."},
            [REF_AI_VIDEO_PROMPTING, REF_MCFLY_VIDEO],
        ),
        _model_skill(
            "model-seedance",
            "ByteDance Seedance Prompt Skill V3.0",
            "Model-specific skill for ByteDance Seedance covering multi-reference continuity, multi-shot pacing, native multi-language lip-sync, and motion-strength control.",
            {
                "input_modes": ["text_to_video", "image_to_video", "reference_to_video"],
                "supported_duration": "4-12s (5s / 10s common presets)",
                "supported_aspect_ratio": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
                "reference_image_capability": "Multi-reference subject/scene support (model tier dependent)",
                "multi_shot_capability": "Supported — explicit shot-by-shot cuts work when clearly separated",
                "camera_instruction_support": "High — smooth dolly, orbit, and tracking shots",
                "character_reference_support": "Strong with explicit speaker/subject anchoring",
                "audio_support": "Supports synchronized audio & lip-sync on Seedance 1.5/2.0 tiers",
                "negative_prompt_support": "Prefer positive frame specification",
                "recommended_prompt_length": "50-160 words",
                "known_limitations": ["High motion strength causes hand/finger artifacts on close-ups", "Block cheap at lower resolution before final upscale/re-render"],
            },
            """Input Modes: text_to_video, image_to_video, reference_to_video.
Supported Duration: 4–12s. Aspect Ratios: 16:9, 9:16, 1:1, 4:3, 3:4, 21:9.
Known Limitations & Failure Corrections:
- Failure: melted hands/hair -> Correction: reduce motion intensity and focus camera on medium framing.
- Failure: speaker confusion in 2-person dialogue -> Correction: label each speaker by visual anchor, never 'he/she says'.""",
            {"title": "Seedance two-shot dialogue", "prompt": "Medium two-shot in a warm lamp-lit studio, slow push-in, 24fps filmic contrast. The woman in a navy jacket points at a blueprint on the oak desk while the bearded architect leans in and nods attentively, subtle hand gestures, soft room ambience."},
            {"title": "Seedance ambiguous pronouns", "bad": "They talk fast while he moves around her and everything explodes in extreme fast whip pan.", "reason": "Ambiguous pronouns and extreme whip motion break character identity and rigging."},
            [REF_AI_VIDEO_PROMPTING, REF_UNIQAI_VIDEO],
        ),
        _model_skill(
            "model-kling",
            "Kling Video Prompt Skill V3.0",
            "Model-specific skill for Kling 2.x / 3.0 focusing on physical camera language, 5s/10s duration, start/end keyframe steering, and low-medium motion stability.",
            {
                "input_modes": ["text_to_video", "image_to_video", "reference_to_video"],
                "supported_duration": "5s or 10s",
                "supported_aspect_ratio": ["16:9", "9:16", "1:1"],
                "reference_image_capability": "Start/end frame + element references (tier dependent)",
                "multi_shot_capability": "Single continuous shot recommended per 5s/10s clip",
                "camera_instruction_support": "Strong — explicit camera presets (push-in, pan, tilt, orbit)",
                "character_reference_support": "Strong via element/subject references",
                "audio_support": "Optional SFX/audio on newer tiers; verify provider toggle",
                "negative_prompt_support": "Native negative_prompt parameter supported",
                "recommended_prompt_length": "50-140 words",
                "known_limitations": ["Fast zooms and whip pans spike temporal flicker", "Keep face width >= 600px in source photo for clean image-to-video"],
            },
            """Input Modes: text_to_video, image_to_video (start/end frame), reference_to_video.
Supported Duration: 5s, 10s. Aspect Ratios: 16:9, 9:16, 1:1.
Known Limitations & Failure Corrections:
- Failure: pasted/flickering face in I2V -> Correction: ensure matched lighting direction and low-medium motion strength.
- Failure: background edge warping -> Correction: avoid extreme wide lens cues on tight source photos.""",
            {"title": "Kling 5s product orbit", "prompt": "Close-up of a brushed titanium wristwatch resting on dark slate, slow 15-degree clockwise orbit, soft studio key light with crisp rim reflection along the bezel, shallow depth of field, subtle film grain, 24fps look."},
            {"title": "Kling whip-pan artifact", "bad": "Ultra fast 360 whip zoom with 5 hard cuts in 5 seconds.", "reason": "Fast zooms and rapid cuts cause severe morphing artifacts in Kling."},
            [REF_UNIQAI_VIDEO, REF_MCFLY_VIDEO],
        ),
        _model_skill(
            "model-hailuo",
            "HailuoAI (MiniMax) Prompt Skill V3.0",
            "Model-specific skill for HailuoAI / MiniMax Video emphasizing expressive human motion, clear subject-first structure, 6s/10s duration, and natural camera transitions.",
            {
                "input_modes": ["text_to_video", "image_to_video", "reference_to_video"],
                "supported_duration": "6s or 10s",
                "supported_aspect_ratio": ["16:9", "9:16", "1:1"],
                "reference_image_capability": "Subject reference (S2V) & first-frame I2V",
                "multi_shot_capability": "Single continuous take preferred",
                "camera_instruction_support": "High with clear bracketed or plain camera phrases",
                "character_reference_support": "Supported via Subject Reference mode",
                "audio_support": "Silent video by default (mix voiceover/music in HanaMedia Editor)",
                "negative_prompt_support": "Positive description preferred",
                "recommended_prompt_length": "45-130 words",
                "known_limitations": ["Overly long multi-clause prompts dilute subject focus", "Explicitly anchor wardrobe and lighting in S2V mode"],
            },
            """Input Modes: text_to_video, image_to_video, reference_to_video (Subject Reference).
Supported Duration: 6s, 10s. Aspect Ratios: 16:9, 9:16, 1:1.
Known Limitations & Failure Corrections:
- Failure: diluted action -> Correction: place main subject and primary verb in the first sentence, followed by camera move and atmosphere.""",
            {"title": "HailuoAI 6s character reaction", "prompt": "Medium close-up of a weathered fisherman on a misty wooden pier at blue hour, gentle handheld drift. He pulls his wool collar higher against the sea wind, squints toward the distant lighthouse beam, and exhales a visible breath in the cold air."},
            {"title": "HailuoAI buried subject", "bad": "In a vast world with intricate history and twenty buildings and glowing fog everywhere, maybe a man walks somewhere.", "reason": "Buries the main subject behind unfocused background text."},
            [REF_UNIQAI_VIDEO, REF_MCFLY_VIDEO],
        ),
        _model_skill(
            "model-image-gen",
            "Reference & Keyframe Image Generation Skill V3.0",
            "Prompting skill for Character Master and Scene Keyframe image generation (Muse Image / GPT Image / Imagen / Flow) maximizing identity consistency and clean composition.",
            {
                "input_modes": ["text_to_image", "image_to_image", "character_sheet"],
                "supported_duration": "Still image (N/A)",
                "supported_aspect_ratio": ["16:9", "9:16", "1:1", "4:3", "3:4"],
                "reference_image_capability": "Up to 10 references depending on backend",
                "multi_shot_capability": "Single unified keyframe or clean multi-angle turnaround sheet",
                "camera_instruction_support": "Framing, focal feel, depth of field, angle",
                "character_reference_support": "Primary generator for HanaMedia Character Master assets",
                "audio_support": "None (still image)",
                "negative_prompt_support": "Clean positive composition + avoid text/watermarks/extra limbs",
                "recommended_prompt_length": "40-120 words",
                "known_limitations": ["Avoid mixing multiple temporal actions unless creating a clean contact sheet", "Keep neutral lighting on Master portraits so they adapt cleanly to any scene"],
            },
            """Input Modes: text_to_image, image_to_image, character_sheet.
Use for HanaMedia Character Master portraits (neutral plain background, full body/clear silhouette, exact physical markers) and Scene Keyframes (exact opening frame composition, lighting, and character placement).
Known Limitations & Failure Corrections:
- Failure: Master portrait too stylized/dark -> Correction: use soft even studio daylight on a plain neutral backdrop so video models preserve colors accurately.""",
            {"title": "Character Master reference portrait", "prompt": "Full-body character reference sheet of an adult Himalayan snow leopard standing in natural three-quarter profile on a clean neutral light-gray studio backdrop, soft even daylight, distinct dark rosette pattern along flanks, thick pale-gray tail, realistic wildlife documentary photography, sharp fur texture, no text."},
            {"title": "Cluttered dark Master portrait", "bad": "Dark moody neon dramatic silhouette of a cat hidden behind trees in heavy fog with text title.", "reason": "Obscures identity markers and injects color cast that breaks downstream video consistency."},
            [REF_GPT_IMAGE, REF_AI_VIDEO_PROMPTING],
        ),
        # 14–16. Generation Mode Skills (Text-to-Video, Image-to-Video, Reference-to-Video)
        {
            "skill_id": "mode-text-to-video",
            "name": "Text-to-Video Mode Skill V3.0",
            "description": "Optimizes pure Text-to-Video prompts with complete Subject, Environment, Action, Camera, Motion, Timeline, Lighting, and Sound cues.",
            "version": "3.0.0",
            "category": "generation_mode",
            "enabled": True,
            "agents": ["prompt_engineer"],
            "activation_conditions": {"mode": "text_to_video"},
            "input_schema": {"scene_plan": "object", "model": "string"},
            "output_schema": {"prompt": "string"},
            "instructions": "In Text-to-Video, the model has ZERO visual input: explicitly define Subject (count + appearance), Environment, concrete Action sequence, single Camera Move, Motion speed, Timeline progression, Lighting direction, and Sound cues.",
            "workflow": ["Define subject & exact count", "Establish environment & lighting", "Sequence 1–3 physical beats", "Attach single camera move & natural sound"],
            "examples": [{"title": "Complete T2V prompt", "prompt": "Wide establishing drone flyover moving smoothly forward across an alpine suspension bridge spanning a misty gorge at sunrise, morning light warming the steel cables while a yellow maintenance truck crosses steadily from left to right."}],
            "negative_examples": [{"title": "Underspecified T2V", "bad": "A bridge moving nicely.", "reason": "Missing subject motion, lighting, time of day, and camera movement."}],
            "validation_rules": ["Must specify subject, environment, physical action, camera behavior, and lighting."],
            "quality_rubric": {"scene_accuracy": 25, "action_clarity": 25, "cinematography": 25, "visual_realism": 25},
            "dependencies": ["prompt-engineering-v4"],
            "source_references": [REF_AI_VIDEO_PROMPTING, REF_UNIQAI_VIDEO],
            "test_cases": [{"name": "Covers T2V essentials", "must_contain": ["Subject", "Environment", "Camera", "Lighting"], "must_not_contain": []}],
            "changelog": [{"version": "3.0.0", "date": "2026-12-10", "note": "Text-to-Video mode skill V3.0", "by": "HanaMedia"}],
        },
        {
            "skill_id": "mode-image-to-video",
            "name": "Image-to-Video Mode Skill V3.0",
            "description": "Optimizes Image-to-Video prompts to preserve source subject/wardrobe/identity while specifying ONLY new motion, camera move, and environmental dynamics.",
            "version": "3.0.0",
            "category": "generation_mode",
            "enabled": True,
            "agents": ["prompt_engineer"],
            "activation_conditions": {"mode": "image_to_video"},
            "input_schema": {"source_image": "string", "desired_motion": "string", "camera_move": "string"},
            "output_schema": {"prompt": "string"},
            "instructions": "In Image-to-Video, the starting frame already defines subject identity, face, wardrobe, and layout. Preserve the source subject faithfully, specify ONLY the new physical motion, single camera movement, and subtle environmental motion (wind, light shimmer, dust). Do NOT redundantly re-describe facial features already visible in the image (re-describing fights the source likeness and triggers morphing).",
            "workflow": ["Anchor subject preservation ('the subject from the starting frame')", "Specify 1–2 restrained physical motions", "Specify one smooth camera move", "Add subtle environmental dynamics without changing lighting or wardrobe"],
            "examples": [{"title": "Clean I2V motion prompt", "prompt": "From the starting frame, the mountaineer slowly raises his ice axe and turns his head toward the sunlit ridge while snow drifts softly across the foreground, gentle slow push-in, preserving face, jacket, and pack exactly."}],
            "negative_examples": [{"title": "Redundant face rewrite in I2V", "bad": "A completely new man with blue eyes, square jaw, blonde hair, wearing a different red coat jumps 10 feet in the air.", "reason": "Contradicts and warps the source image identity and wardrobe."}],
            "validation_rules": ["Preserve source subject identity, wardrobe, and objects.", "Avoid redundant facial descriptions when reference image is attached.", "Use restrained motion to avoid subject warping."],
            "quality_rubric": {"identity_preservation": 35, "motion_clarity": 35, "camera_restraint": 30},
            "dependencies": ["prompt-engineering-v4"],
            "source_references": [REF_AI_VIDEO_PROMPTING, REF_MCFLY_VIDEO],
            "test_cases": [{"name": "Preserves source subject without redundant face rewrite", "must_contain": ["starting frame", "Preserve", "camera"], "must_not_contain": []}],
            "changelog": [{"version": "3.0.0", "date": "2026-12-10", "note": "Image-to-Video mode skill V3.0", "by": "HanaMedia"}],
        },
        {
            "skill_id": "mode-reference-to-video",
            "name": "Reference-to-Video Mode Skill V3.0",
            "description": "Optimizes Reference-to-Video prompts with explicit reference mapping, character/object/environment consistency, and provider capability enforcement.",
            "version": "3.0.0",
            "category": "generation_mode",
            "enabled": True,
            "agents": ["prompt_engineer", "continuity"],
            "activation_conditions": {"mode": "reference_to_video"},
            "input_schema": {"references": "list", "scene_plan": "object", "model": "string"},
            "output_schema": {"prompt": "string", "reference_mapping": "dict"},
            "instructions": "In Reference-to-Video, explicitly map each attached reference (Character Master, Object, Environment) to its role in the action without over-specifying facial details already shown in the reference. Verify that the chosen model actually supports the requested number and type of references before emitting the prompt.",
            "workflow": ["Verify model reference capacity (e.g. Muse <= 10, Veo <= 3)", "Map each reference token to character/object/environment role", "Keep wardrobe/prop/environment anchors consistent with Production Bible", "Write concrete action and single camera move referencing the anchored subjects"],
            "examples": [{"title": "Reference-mapped prompt", "prompt": "Using the attached reference snow leopard and rocky ravine backdrop, medium tracking shot moving smoothly right as the leopard leaps cleanly from the left boulder onto the ledge, snow dust lifting under its paws in crisp morning light."}],
            "negative_examples": [{"title": "Unmapped conflicting reference", "bad": "Attach 12 images to Veo and describe a totally different tiger in a jungle.", "reason": "Exceeds provider reference limit and contradicts attached reference identity."}],
            "validation_rules": ["Never exceed target provider's reference image limit.", "Map attached references clearly without conflicting descriptions."],
            "quality_rubric": {"reference_mapping": 35, "consistency": 35, "provider_compliance": 30},
            "dependencies": ["prompt-engineering-v4", "continuity-bible-v3"],
            "source_references": [REF_AI_VIDEO_PROMPTING],
            "test_cases": [{"name": "Enforces provider reference capability", "must_contain": ["Reference", "consistency", "model"], "must_not_contain": []}],
            "changelog": [{"version": "3.0.0", "date": "2026-12-10", "note": "Reference-to-Video mode skill V3.0", "by": "HanaMedia"}],
        },
        # 17. Content Quality Review & Fact Checking Skill V3.0
        {
            "skill_id": "content-quality-review-v3",
            "name": "Content Quality Review, Fact Checking & Consistency V3.0",
            "description": "Audits scripts, chapters, voiceovers, and image/video prompts for factual grounding, character/location/lighting consistency, pacing, anti-repetition, and hook retention.",
            "version": "3.0.0",
            "category": "quality_control",
            "enabled": True,
            "agents": ["quality_control", "prompt_critic", "scriptwriter"],
            "activation_conditions": {"tasks": ["review_content", "fact_check", "qc_script", "write_script"]},
            "input_schema": {"script": "object", "scenes": "list", "characters": "list", "locations": "list", "sources": "list"},
            "output_schema": {"ok": "bool", "issues": "list", "contradictions": "list", "unverified_claims": "list", "score": "number"},
            "instructions": """Audit every script and storyboard before handing off to Image Generation and AI Video Generation.
Checks:
1. Factual Grounding: Flag any date, statistic, historical claim, or scientific fact without a supplied source as UNVERIFIED — never fabricate citations.
2. Continuity & Visual Consistency: Verify character wardrobe, age, face, props, location layout, and lighting mood stay consistent across consecutive scenes.
3. Anti-Repetition: Detect repeated sentence openings, recycled camera angles (e.g. 3+ consecutive identical medium shots), or duplicated chapter ideas.
4. Voiceover Pacing: Verify spoken word count matches target scene duration (~2.3-2.6 words/sec English, ~3.2-3.8 syllables/sec Vietnamese).
5. Retention & Hook: Ensure the first 5-8 seconds establish clear stakes or curiosity without clickbait distortion.""",
            "workflow": [
                "Scan script outline, chapters, and scene list for contradictions and repeated beats.",
                "Verify every named entity and factual statement against provided references; mark unsourced claims explicitly.",
                "Audit image prompts and video prompts against the Continuity Bible (characters, wardrobe, locations, lighting).",
                "Score hook strength, pacing balance, and prompt clarity; return concrete revision suggestions per scene.",
            ],
            "examples": [
                {"title": "Scene continuity & fact check report", "output": "PASS (91/100) | Contradictions: 0 | Unverified claims: 1 (Scene 04 bridge height — mark as approximate or attach source) | Repetition fix: Change Scene 06 from medium shot to low-angle tracking shot."},
            ],
            "negative_examples": [
                {"title": "Rubber-stamp approval with invented citations", "bad": "All facts verified via peer-reviewed journals (no source attached).", "reason": "Never claim verification without real provided sources."},
            ],
            "validation_rules": [
                "Never fabricate research sources or claim fact-checking passed without evidence.",
                "Report exact scene_id / chapter index for every detected issue.",
            ],
            "quality_rubric": {"factual_integrity": 30, "continuity": 30, "anti_repetition": 20, "pacing_and_hook": 20},
            "dependencies": ["script-writing-v3", "continuity-bible-v3"],
            "source_references": [REF_DAIR_GUIDE, REF_PROMPTFOO],
            "test_cases": [
                {"name": "Enforces factual grounding and continuity audit", "must_contain": ["UNVERIFIED", "Continuity", "Anti-Repetition"], "must_not_contain": []},
            ],
            "changelog": [{"version": "3.0.0", "date": "2026-12-12", "note": "Content Quality Review & Fact Checking V3.0 skill", "by": "HanaMedia"}],
        },
        # 18. YouTube Content Strategy, SEO & Thumbnail Concept Skill V3.0
        {
            "skill_id": "youtube-strategy-seo-v3",
            "name": "YouTube Content Strategy, SEO, Localization & Thumbnail Concepts V3.0",
            "description": "Optimizes titles, descriptions, tags, retention arcs, localization (VI/EN), and high-CTR thumbnail visual concepts for YouTube Shorts and Long-form videos.",
            "version": "3.0.0",
            "category": "script_writing",
            "enabled": True,
            "agents": ["research", "scriptwriter", "director"],
            "activation_conditions": {"tasks": ["youtube_strategy", "seo_writing", "thumbnail_concept", "localize_content"]},
            "input_schema": {"topic": "string", "audience": "string", "platform": "string", "language": "string"},
            "output_schema": {"titles": "list", "description": "string", "tags": "list", "thumbnail_concepts": "list"},
            "instructions": """Design packaging and distribution metadata aligned with the script's true promise.
1. Title Packaging: Provide 5 high-clarity titles (curiosity gap + concrete subject, under 65 chars for mobile readability).
2. Thumbnail Concepts: Provide 3 distinct visual concepts specifying focal subject, emotion/scale contrast, max 3-4 words overlay text, and color separation.
3. SEO & Chapters: Generate natural keyword-integrated description, chapter timestamps aligned with script chapters, and clean tags.
4. Localization: Adapt idioms, pacing, and cultural references cleanly between Vietnamese and English without literal robotic translation.""",
            "workflow": [
                "Analyze topic, target audience, and platform format (YouTube Shorts vs Long-form).",
                "Draft 5 title angles and 3 concrete thumbnail visual concepts with matching image prompts.",
                "Write SEO description, chapter markers, and localized variants when requested.",
            ],
            "examples": [
                {"title": "Documentary thumbnail concept", "output": "Focal: Massive tunnel boring machine cutterhead with tiny engineer silhouette for scale | Lighting: Warm orange sparks vs deep cobalt tunnel shadow | Text: '57 KM UNDER ALPS'."},
            ],
            "negative_examples": [
                {"title": "Cluttered thumbnail", "bad": "Put 15 words of text and 6 small icons over a blurry dark background.", "reason": "Fails mobile glance test."},
            ],
            "validation_rules": [
                "Titles and thumbnails must accurately reflect the script content.",
                "Keep thumbnail text concise (<= 4 words).",
            ],
            "quality_rubric": {"ctr_clarity": 35, "script_alignment": 30, "seo_structure": 20, "localization_quality": 15},
            "dependencies": ["script-writing-v3"],
            "source_references": [REF_ANTHROPIC_SKILLS, REF_DAIR_GUIDE],
            "test_cases": [
                {"name": "Provides title, thumbnail, and SEO guidance", "must_contain": ["Thumbnail", "SEO", "Localization"], "must_not_contain": []},
            ],
            "changelog": [{"version": "3.0.0", "date": "2026-12-12", "note": "YouTube Strategy, SEO & Thumbnail Concepts V3.0 skill", "by": "HanaMedia"}],
        },
        # 19. Contact Sheet Matrix Prompt Engine V3.0 (3 Frames = 1 Video Prompt)
        {
            "skill_id": "sheet-matrix-prompt-v3",
            "name": "Contact Sheet Matrix Prompt Engine (3 Frames/Prompt) V4.1",
            "description": "Reads any contact sheet / storyboard grid (default 6 cols x N rows) in row-major matrix order where every 3 consecutive frames (start, middle, end) are deeply analyzed and synthesized into 1 rich, accurate English video prompt across the entire sheet.",
            "version": "4.1.0",
            "category": "prompt_engineering",
            "enabled": True,
            "agents": ["video_analyst", "action_analyst", "prompt_engineer", "continuity"],
            "activation_conditions": {"tasks": ["sheet_matrix", "contact_sheet_prompts", "generate_prompt", "analyze_video"]},
            "input_schema": {"sheets": "list", "cols": "integer", "rows": "integer", "frames_per_prompt": "integer", "style_hint": "string"},
            "output_schema": {"manifest": "object", "scenes": "list", "prompts_txt": "string", "hanamedia_json": "string"},
            "instructions": """Follow the Deep 3-Image Matrix Analysis & Video Prompting protocol (3 consecutive frames = 1 detailed video prompt):
1. Matrix Traversal Order (Row-Major, Left-to-Right, Top-to-Bottom — NEVER skip):
   - Row 1, Columns 1–3 (Frame 1 start · Frame 2 middle · Frame 3 end) -> Prompt 1
   - Row 1, Columns 4–6 (next 3 frames) -> Prompt 2
   - Row 2, Columns 1–3 -> Prompt 3; Row 2, Columns 4–6 -> Prompt 4; continue exhaustively across ALL rows and ALL sheets.
   - Skip a 3-frame slot ONLY when all 3 cells are completely black/empty trailing padding. Partial 1–2 real frame groups still produce 1 prompt from the visible frames.
2. Deep Visual Analysis Inside Every 3-Frame Group (Before Writing the Prompt):
   - Frame 1 (Initial State): Count exact subjects, inspect species/appearance/clothing/markings, screen positions, posture, facial expression, environment details, shot size, and lighting.
   - Frame 2 (Action & Physical Interaction): Trace exact body-part motion, travel direction (left-to-right, toward camera, leaping upward), contact certainty (distinguish approaching < touching < gripping; never fabricate occluded contact), and infer camera motion from background parallax (static, pan, tracking, dolly/push-in).
   - Frame 3 (Outcome & Environmental Reaction): Capture final posture, target reaction, secondary physics (dust clouds, water spray, bent grass, shifting light), and continuity bridge into the next 3-frame group.
   - Prompt-Only Output (No Image Generation): Workflows MUST ONLY produce text prompts/scripts; NEVER generate, draw, crop, or save image files (`.png`, `.jpg`, `.webp`) or `anh-tham-chieu/` folders into `output/`.
3. Exact 1-to-1 Completeness, Video Parameters & Detailed Natural Prompt Output:
   - Total generated prompts MUST equal the exact number of non-empty 3-frame groups across all sheets.
   - Combine the domain rules of the active workflow skill with a rich, natural English Simple Prompt:
     1 detailed context sentence (exact subject count & appearance, concrete setting, shot size, camera angle/motion, realistic natural lighting & cinematic texture) + 2–3 numbered action beats ('1. ... 2. ... 3. ...') tracing Frame 1 -> Frame 2 -> Frame 3 with pacing cues + mandatory video parameters at the end: `Aspect ratio <16:9|9:16|1:1>, duration <N> seconds.` (matching `video_spec.json` / `shots.txt` or user brief, defaulting to `16:9` and `8 seconds`).
   - NEVER output forbidden technical headers ('SCENE 1 |', 'Setting:', 'Camera:', 'Action:', '|') inside video prompt text.
   - Save final output to `output/` (Unreviewed state) ready for HanaMedia Script Review & Studio Queue.""",
            "workflow": [
                "Inspect all contact sheet image(s) in `sheets/` (and `video_spec.json` / `sheet_matrix_manifest.json` if present) directly via CLI Vision.",
                "Traverse every row left-to-right in groups of 3 consecutive frames (cols 1–3, cols 4–6, next row...), skipping only all-black trailing groups.",
                "Deeply analyze Frame 1 (Initial State), Frame 2 (Action & Camera), and Frame 3 (Outcome & Reaction) for each 3-frame group while maintaining continuity with the previous group.",
                "Synthesize 1 detailed English video prompt per 3-frame group ending with exact video specs (`Aspect ratio <aspect>, duration <N> seconds.`) — text prompts ONLY, never generating or cropping/saving image files.",
                "Export `hanamedia_<slug>.json` (with `aspect` and `duration`) and `<slug>_prompts.txt` into `output/` (Unreviewed) for HanaMedia Script Review.",
            ],
            "examples": [
                {
                    "title": "6x7 Contact Sheet Row 1 Cols 1-3 (Prompt 1)",
                    "output": "Snow leopard stalking a brown-horned mountain goat on a steep rocky Himalayan ridge, medium tracking shot moving left to right, realistic like BBC, crisp morning daylight. 1. The snow leopard crouches low behind a jagged grey boulder, eyes locked onto the goat uphill. 2. It explodes forward across the loose scree in a rapid low sprint as the camera pans fast to follow. 3. The mountain goat leaps sharply sideways onto a higher ledge, kicking up a burst of dust and pebbles. Very fast, continuous action, no pauses. Aspect ratio 16:9, duration 8 seconds.",
                },
            ],
            "negative_examples": [
                {
                    "title": "Skipping cells or outputting technical tags",
                    "bad": "SCENE 1 | Duration 8s | Setting: mountain | Action: leopard moves. (Only generated 5 prompts for a 14-scene sheet)",
                    "reason": "Violates 1-to-1 matrix completeness, lacks Frame 1->2->3 deep detail, and injects forbidden technical header tags.",
                },
            ],
            "validation_rules": [
                "Every non-black 3-frame matrix group MUST yield exactly 1 detailed prompt in reading order.",
                "Each prompt must trace observable details from Frame 1 -> Frame 2 -> Frame 3 without fabricating occluded actions.",
                "Every prompt MUST end with natural English video parameters: 'Aspect ratio <16:9|9:16|1:1>, duration <N> seconds.'.",
                "Prompts must be clean English without SCENE/Setting:/Camera:/Action:/| labels.",
                "Never fabricate placeholder prompts when visual evidence is missing.",
                "Workflows must output prompts/scripts only — never generate, draw, crop, or export image files into output/.",
            ],
            "quality_rubric": {"matrix_completeness": 30, "visual_accuracy": 30, "action_progression": 20, "continuity": 20},
            "dependencies": ["video-analysis-v3", "prompt-engineering-v4"],
            "source_references": [REF_AI_VIDEO_PROMPTING, REF_ANTHROPIC_SKILLS],
            "test_cases": [
                {"name": "Enforces 3-frame row-major traversal & completeness", "must_contain": ["Columns 1", "Columns 4", "Simple Prompt", "1-to-1", "Aspect ratio"], "must_not_contain": []},
            ],
            "changelog": [
                {"version": "3.0.0", "date": "2026-12-11", "note": "Added Contact Sheet Matrix 3-frames-per-prompt skill V3.0", "by": "HanaMedia"},
                {"version": "4.1.0", "date": "2026-12-12", "note": "Upgraded to Deep 3-Image Matrix Analysis (Frame 1->2->3 detail, camera parallax, video specs aspect+duration, prompt-only output) for CLI workflows", "by": "HanaMedia"},
            ],
        },
    ]

    # Combine legacy/existing expertise with Deep 3-Image Matrix Prompting across ALL built-in skills
    matrix_addon = (
        "\n\n### 3-Image Matrix Deep Analysis & Prompting (Combined Upgrade v3.1 / v4.1)\n"
        "- When given contact sheet(s) (`sheets/sNN.jpg` or `sheet_matrix_manifest.json`) in CLI, traverse strictly in row-major order: "
        "every 3 consecutive frames (Row 1 Cols 1–3 -> Prompt 1, Cols 4–6 -> Prompt 2, Row 2 Cols 1–3 -> Prompt 3...) = 1 detailed video prompt; skip only all-black trailing groups.\n"
        "- Deeply analyze each 3-frame group before writing: Frame 1 (subject count/appearance, posture, setting, lighting) -> "
        "Frame 2 (exact physical movement, contact certainty, camera motion from background parallax) -> "
        "Frame 3 (outcome, environmental reaction, continuity handoff to the next group).\n"
        "- Preserve 100% of this skill's core rules above while producing 1 detailed natural English video prompt per 3-frame group (no forbidden SCENE/Setting:/Camera:/| header tags), "
        "ending every prompt with explicit video parameters (`Aspect ratio <16:9|9:16|1:1>, duration <N> seconds.`). "
        "Workflows MUST ONLY output text prompts/scripts into `output/` (Unreviewed) — NEVER generate, draw, crop, or save image files (`.png`, `.jpg`, `.webp`) or `anh-tham-chieu/` folders."
    )
    for sk in skills:
        if sk["skill_id"] == "sheet-matrix-prompt-v3":
            continue
        cur_ver = str(sk.get("version") or "3.0.0")
        next_ver = "4.1.0" if cur_ver.startswith("4.") else "3.1.0"
        sk["version"] = next_ver
        sk["instructions"] = str(sk.get("instructions") or "").rstrip() + matrix_addon
        acts = sk.setdefault("activation_conditions", {})
        tasks = list(acts.get("tasks") or [])
        if "sheet_matrix" not in tasks:
            tasks.append("sheet_matrix")
        acts["tasks"] = tasks
        wf = list(sk.get("workflow") or [])
        wf_step = "When contact sheets are provided via CLI, apply 3-Image Matrix traversal (3 consecutive frames = 1 deeply analyzed detailed video prompt) combined with this skill's workflow."
        if wf_step not in wf:
            wf.append(wf_step)
        sk["workflow"] = wf
        rules = list(sk.get("validation_rules") or [])
        m_rule = "For contact sheet inputs, every non-black 3-frame matrix group must yield 1 deeply analyzed prompt tracing Frame 1 -> Frame 2 -> Frame 3."
        if m_rule not in rules:
            rules.append(m_rule)
        sk["validation_rules"] = rules
        clog = list(sk.get("changelog") or [])
        clog.append({
            "version": next_ver,
            "date": "2026-12-12",
            "note": "Nâng cấp kết hợp bản cũ + phương pháp Phân tích kỹ & Viết Prompt theo Ma trận 3 ảnh (3 Frames = 1 Detailed Video Prompt)",
            "by": "HanaMedia",
        })
        sk["changelog"] = clog
    return skills
