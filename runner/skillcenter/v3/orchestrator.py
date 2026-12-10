"""HanaMedia Multi-Agent Orchestrator V3.0 — 14 Specialized Roles with Selective Skill Routing.

Implements all 14 production roles with explicit Role, Available Skills, Allowed Tools,
Input/Output Schemas, Execution Budget, Timeout, Error Handling, and Validation Rules.
Never runs unnecessary agents: routes only the minimal agent subset needed for a given task.
"""
from __future__ import annotations

from typing import Any

from .registry_v3 import SkillRegistryV3

AGENT_ROLES_V3: tuple[dict[str, Any], ...] = (
    {
        "id": "research",
        "role": "Research Agent",
        "available_skills": ["script-writing-v3"],
        "allowed_tools": ["read_input", "read_local_docs"],
        "input_schema": {"topic": "string", "reference_files": "list"},
        "output_schema": {"facts": "list", "verified_sources": "list", "uncertainties": "list"},
        "execution_budget": {"max_steps": 4, "max_tokens": 8000},
        "timeout_seconds": 120,
        "error_handling": "Mark unverified claims as UNKNOWN; never fabricate facts.",
        "validation_rules": ["Separate verified facts from assumptions."],
    },
    {
        "id": "video_analyst",
        "role": "Video Analyst Agent",
        "available_skills": ["video-analysis-v3", "cinematography-v3"],
        "allowed_tools": ["read_input", "read_media", "run_ffmpeg"],
        "input_schema": {"video_path": "string", "interval_seconds": "number|auto"},
        "output_schema": {"hierarchy": "object", "segments": "list"},
        "execution_budget": {"max_steps": 6, "max_tokens": 16000},
        "timeout_seconds": 300,
        "error_handling": "Fallback to coarser interval if video is > 30 min; mark unobservable details UNKNOWN.",
        "validation_rules": ["Compare consecutive frames before asserting motion."],
    },
    {
        "id": "action_analyst",
        "role": "Action Analyst Agent",
        "available_skills": ["action-analysis-v3"],
        "allowed_tools": ["read_input", "read_media"],
        "input_schema": {"segments": "list", "domain": "string"},
        "output_schema": {"action_timeline": "list"},
        "execution_budget": {"max_steps": 5, "max_tokens": 12000},
        "timeout_seconds": 180,
        "error_handling": "Flag unclear contact points as LOW CONFIDENCE.",
        "validation_rules": ["Every beat names Actor, physical verb, direction, and final state."],
    },
    {
        "id": "director",
        "role": "Director Agent",
        "available_skills": ["script-writing-v3", "cinematography-v3", "continuity-bible-v3"],
        "allowed_tools": ["read_input", "write_output"],
        "input_schema": {"script": "object", "analysis": "object"},
        "output_schema": {"visual_plan": "list", "pacing_notes": "list"},
        "execution_budget": {"max_steps": 4, "max_tokens": 12000},
        "timeout_seconds": 180,
        "error_handling": "Preserve user-locked scene count and total duration.",
        "validation_rules": ["Every shot has narrative motivation."],
    },
    {
        "id": "cinematographer",
        "role": "Cinematographer Agent",
        "available_skills": ["cinematography-v3"],
        "allowed_tools": ["read_input", "write_output"],
        "input_schema": {"visual_plan": "list", "lighting_bible": "object"},
        "output_schema": {"camera_sheet": "list"},
        "execution_budget": {"max_steps": 4, "max_tokens": 10000},
        "timeout_seconds": 150,
        "error_handling": "Resolve contradictory camera moves to single motivated move.",
        "validation_rules": ["Maximum one camera movement per clip; distinguish optical zoom vs dolly."],
    },
    {
        "id": "scriptwriter",
        "role": "Scriptwriter Agent",
        "available_skills": ["script-writing-v3"],
        "allowed_tools": ["read_input", "write_output"],
        "input_schema": {"topic": "string", "genre": "string", "outline": "object"},
        "output_schema": {"chapters": "list", "scenes": "list"},
        "execution_budget": {"max_steps": 5, "max_tokens": 16000},
        "timeout_seconds": 240,
        "error_handling": "Stop at Script Review; never push unapproved scripts directly to video generation.",
        "validation_rules": ["Separate Script, Visual Direction, Video Prompt, Voiceover, Editing, and Audio notes."],
    },
    {
        "id": "prompt_engineer",
        "role": "Prompt Engineer Agent",
        "available_skills": [
            "prompt-engineering-v4", "model-muse", "model-veo", "model-flow",
            "model-seedance", "model-kling", "model-hailuo", "model-image-gen",
            "mode-text-to-video", "mode-image-to-video", "mode-reference-to-video",
        ],
        "allowed_tools": ["read_input", "write_output"],
        "input_schema": {"scene": "object", "model": "string", "mode": "string", "bible": "object"},
        "output_schema": {"final_prompt": "string", "evaluation": "object"},
        "execution_budget": {"max_steps": 4, "max_tokens": 12000},
        "timeout_seconds": 180,
        "error_handling": "Never modify locked or ChatGPT-imported prompts.",
        "validation_rules": ["Self-contained prompt adapted to target model capabilities."],
    },
    {
        "id": "continuity",
        "role": "Continuity Agent",
        "available_skills": ["continuity-bible-v3"],
        "allowed_tools": ["read_input", "read_media", "write_output"],
        "input_schema": {"bible": "object", "scenes": "list"},
        "output_schema": {"continuity_issues": "list", "updated_bible": "object"},
        "execution_budget": {"max_steps": 4, "max_tokens": 10000},
        "timeout_seconds": 150,
        "error_handling": "Flag screen-direction, wardrobe, or lighting breaks without silently deleting scenes.",
        "validation_rules": ["Verify all 10 continuity guards against previous scene end state."],
    },
    {
        "id": "prompt_critic",
        "role": "Prompt Critic Agent",
        "available_skills": ["prompt-engineering-v4"],
        "allowed_tools": ["read_input"],
        "input_schema": {"prompt": "string", "model": "string", "bible": "object"},
        "output_schema": {"overall_score": "number", "category_scores": "object", "detected_issues": "list", "revised_prompt": "string"},
        "execution_budget": {"max_steps": 2, "max_tokens": 6000},
        "timeout_seconds": 90,
        "error_handling": "Cap auto-revision at 2 passes; keep higher-scoring prompt.",
        "validation_rules": ["Score across all 10 rubric categories totaling 100 points."],
    },
    {
        "id": "voice_analyst",
        "role": "Voice Analyst Agent",
        "available_skills": ["video-editing-v3"],
        "allowed_tools": ["read_media", "run_ffmpeg", "local_asr"],
        "input_schema": {"voice_folder": "string"},
        "output_schema": {"files": "list", "segments": "list", "loudness": "object"},
        "execution_budget": {"max_steps": 3, "max_tokens": 4000},
        "timeout_seconds": 600,
        "error_handling": "Use analysis cache when files unchanged; never modify/speed up voiceover files.",
        "validation_rules": ["Preserve every spoken word; natural-sort multi-file folders."],
    },
    {
        "id": "music_analyst",
        "role": "Music Analyst Agent",
        "available_skills": ["video-editing-v3"],
        "allowed_tools": ["read_media", "run_ffmpeg"],
        "input_schema": {"music_folder": "string"},
        "output_schema": {"tracks": "list", "bpm": "number", "beats": "list"},
        "execution_budget": {"max_steps": 3, "max_tokens": 4000},
        "timeout_seconds": 300,
        "error_handling": "Never download music from the Internet; label mood classifications as inferred.",
        "validation_rules": ["Only analyze user-supplied audio tracks."],
    },
    {
        "id": "video_editor",
        "role": "Video Editor Agent",
        "available_skills": ["video-editing-v3", "continuity-bible-v3"],
        "allowed_tools": ["read_media", "run_ffmpeg", "write_timeline"],
        "input_schema": {"script": "object", "video_catalog": "list", "alignment": "list", "music": "list", "mode": "string"},
        "output_schema": {"edl": "list", "timeline": "object"},
        "execution_budget": {"max_steps": 6, "max_tokens": 12000},
        "timeout_seconds": 300,
        "error_handling": "Mark unmatched scenes MISSING ASSET; never auto-spend video generation quota.",
        "validation_rules": ["Hard cut default for documentary; all EDL entries manually editable."],
    },
    {
        "id": "audio_engineer",
        "role": "Audio Engineer Agent",
        "available_skills": ["video-editing-v3"],
        "allowed_tools": ["read_media", "run_ffmpeg"],
        "input_schema": {"timeline": "object", "mix_settings": "object"},
        "output_schema": {"mix_graph": "object", "loudness_target": "object"},
        "execution_budget": {"max_steps": 3, "max_tokens": 4000},
        "timeout_seconds": 300,
        "error_handling": "Fall back cleanly if optional track (music/SFX) is absent.",
        "validation_rules": ["Apply -14 LUFS / -1 dBTP two-pass loudnorm to final mix only."],
    },
    {
        "id": "quality_control",
        "role": "Quality Control Agent",
        "available_skills": ["video-editing-v3", "continuity-bible-v3"],
        "allowed_tools": ["read_media", "run_ffmpeg"],
        "input_schema": {"output_video": "string", "timeline": "object", "edl": "list"},
        "output_schema": {"ok": "bool", "visual_qc": "object", "narrative_qc": "object", "audio_qc": "object", "export_qc": "object"},
        "execution_budget": {"max_steps": 4, "max_tokens": 6000},
        "timeout_seconds": 300,
        "error_handling": "Block completion status if any critical visual, audio, or export error exists.",
        "validation_rules": ["Check black/frozen/corrupt frames, loudness/clipping, sync, and FFprobe stream integrity."],
    },
)

TASK_AGENT_ROUTES: dict[str, list[str]] = {
    "analyze_video": ["video_analyst", "action_analyst", "cinematographer"],
    "write_script": ["research", "scriptwriter", "director"],
    "write_prompt": ["prompt_engineer", "continuity", "prompt_critic"],
    "edit_video": ["voice_analyst", "music_analyst", "video_editor", "audio_engineer", "quality_control"],
    "full_production": [
        "research", "video_analyst", "action_analyst", "director", "cinematographer",
        "scriptwriter", "prompt_engineer", "continuity", "prompt_critic",
        "voice_analyst", "music_analyst", "video_editor", "audio_engineer", "quality_control",
    ],
}


class MultiAgentOrchestrator:
    """Selective coordinator that activates only required agents and Level-2 skills per workflow."""

    def __init__(self, registry: SkillRegistryV3):
        self.registry = registry
        self.roles = {item["id"]: item for item in AGENT_ROLES_V3}

    def list_agents(self) -> list[dict[str, Any]]:
        return [dict(item) for item in AGENT_ROLES_V3]

    def plan_execution(self, task: str, *, model: str = "muse", mode: str = "text_to_video") -> dict[str, Any]:
        """Build an execution plan using ONLY the agents and skills needed for `task`."""
        agent_ids = list(TASK_AGENT_ROUTES.get(task) or ["prompt_engineer", "prompt_critic"])
        steps = []
        all_skill_ids: list[str] = []
        for idx, aid in enumerate(agent_ids, 1):
            role = self.roles[aid]
            # Filter model/mode skills to only the active target model & mode
            selected_skills = []
            for sid in role["available_skills"]:
                if sid.startswith("model-") and sid != f"model-{model}":
                    continue
                if sid.startswith("mode-") and sid != f"mode-{mode}":
                    continue
                selected_skills.append(sid)
                if sid not in all_skill_ids:
                    all_skill_ids.append(sid)
            steps.append({
                "step": idx,
                "agent_id": aid,
                "role": role["role"],
                "skills": selected_skills,
                "allowed_tools": role["allowed_tools"],
                "timeout_seconds": role["timeout_seconds"],
                "execution_budget": role["execution_budget"],
            })
        return {
            "task": task,
            "model": model,
            "mode": mode,
            "agent_count": len(steps),
            "total_available_agents": len(AGENT_ROLES_V3),
            "active_skills": all_skill_ids,
            "steps": steps,
        }
