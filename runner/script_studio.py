"""AI Script Writing Studio backend for HanaMedia Content Studio.

Provides:
- Independent multi-project management (create, rename, autosave, version history, restore, duplicate, search, export)
- 10 real Production Presets with distinct instructions, pacing, and pipeline defaults
- 15 Production Config fields + 6-layer language separation
- 21-step flexible pipeline (skippable per request)
- Smart Skill Routing via SkillRegistryV3 (minimal active skills, never dumping all skills)
- Quality Review check (pacing, anti-repetition, continuity, unverified claim flags)
- Per-chapter & per-scene editing with stable `project_id` and `scene_id`
- Direct 1-click handoff to Image Generation (`store.references`) and AI Video Generation Queue (`store.enqueue`)
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

PIPELINE_STEPS: tuple[dict[str, Any], ...] = (
    {"id": 1, "key": "analyze_request", "vi": "Phân tích yêu cầu", "en": "Analyze Request", "default": True},
    {"id": 2, "key": "analyze_topic", "vi": "Phân tích chủ đề", "en": "Analyze Topic", "default": True},
    {"id": 3, "key": "analyze_audience", "vi": "Phân tích khán giả", "en": "Analyze Audience", "default": True},
    {"id": 4, "key": "research", "vi": "Nghiên cứu dữ kiện", "en": "Research Facts", "default": True},
    {"id": 5, "key": "ideation", "vi": "Xây dựng ý tưởng", "en": "Build Concept", "default": True},
    {"id": 6, "key": "hook", "vi": "Tạo Hook mở đầu", "en": "Craft Hook", "default": True},
    {"id": 7, "key": "outline", "vi": "Tạo Dàn ý (Outline)", "en": "Create Outline", "default": True},
    {"id": 8, "key": "chapters", "vi": "Chia Chương (Chapters)", "en": "Split Chapters", "default": True},
    {"id": 9, "key": "scenes", "vi": "Chia Cảnh (Scenes)", "en": "Split Scenes", "default": True},
    {"id": 10, "key": "script", "vi": "Viết kịch bản chi tiết", "en": "Write Full Script", "default": True},
    {"id": 11, "key": "voiceover", "vi": "Viết lời thoại (Voice-over)", "en": "Write Voice-over", "default": True},
    {"id": 12, "key": "characters", "vi": "Phân tích nhân vật", "en": "Analyze Characters", "default": True},
    {"id": 13, "key": "locations", "vi": "Phân tích bối cảnh", "en": "Analyze Locations", "default": True},
    {"id": 14, "key": "motion", "vi": "Phân tích chuyển động", "en": "Analyze Motion", "default": True},
    {"id": 15, "key": "camera", "vi": "Phân tích góc máy", "en": "Camera Direction", "default": True},
    {"id": 16, "key": "image_prompts", "vi": "Viết Image Prompts", "en": "Write Image Prompts", "default": True},
    {"id": 17, "key": "video_prompts", "vi": "Viết Video Prompts", "en": "Write Video Prompts", "default": True},
    {"id": 18, "key": "consistency", "vi": "Kiểm tra nhất quán", "en": "Consistency Check", "default": True},
    {"id": 19, "key": "anti_repetition", "vi": "Kiểm tra trùng lặp", "en": "Anti-Repetition Check", "default": True},
    {"id": 20, "key": "fact_check", "vi": "Kiểm tra logic & dữ kiện", "en": "Logic & Fact Check", "default": True},
    {"id": 21, "key": "finalize", "vi": "Hoàn thiện & Xuất kết quả", "en": "Finalize & Export", "default": True},
)

PRODUCTION_PRESETS: dict[str, dict[str, Any]] = {
    "wildlife_documentary": {
        "id": "wildlife_documentary",
        "name_vi": "Phim tài liệu Động vật hoang dã",
        "name_en": "Wildlife Documentary",
        "genre": "Documentary",
        "content_style": "Observational BBC Earth / NatGeo wildlife narrative",
        "aspect_ratio": "16:9",
        "scene_duration_seconds": 6,
        "video_duration_seconds": 180,
        "visual_style": "Telephoto wildlife cinematography, natural golden-hour light, crisp fur/feather texture, realistic animal anatomy and biomechanics",
        "skills": ["script-writing-v3", "action-analysis-v3", "cinematography-v3", "continuity-bible-v3", "content-quality-review-v3"],
        "system_guidance": (
            "Write an authentic wildlife documentary script. Emphasize observable animal behavior, ecological tension, "
            "and realistic biomechanics. Avoid anthropomorphizing. Vary telephoto close-ups, low-angle tracking shots, "
            "and wide habitat establishing shots. Keep narration measured (~2.3 words/sec EN or ~3.3 syllables/sec VI)."
        ),
    },
    "mega_engineering": {
        "id": "mega_engineering",
        "name_vi": "Siêu công trình & Kỹ thuật",
        "name_en": "Mega Engineering",
        "genre": "Engineering Documentary",
        "content_style": "High-scale industrial engineering explainer",
        "aspect_ratio": "16:9",
        "scene_duration_seconds": 6,
        "video_duration_seconds": 300,
        "visual_style": "Dramatic architectural scale, aerial drone reveals, crisp steel/concrete textures, cutaway mechanical clarity",
        "skills": ["script-writing-v3", "cinematography-v3", "content-quality-review-v3", "youtube-strategy-seo-v3"],
        "system_guidance": (
            "Structure around engineering problem -> extreme constraint -> mechanical breakthrough -> human scale contrast. "
            "Mark any engineering number not provided in attached references as UNVERIFIED rather than guessing."
        ),
    },
    "historical_documentary": {
        "id": "historical_documentary",
        "name_vi": "Phim tài liệu Lịch sử",
        "name_en": "Historical Documentary",
        "genre": "History",
        "content_style": "Cinematic historical reconstruction & chronological narrative",
        "aspect_ratio": "16:9",
        "scene_duration_seconds": 6,
        "video_duration_seconds": 360,
        "visual_style": "Period-accurate costumes and architecture, warm candle/torch or overcast filmic palette, 35mm documentary grain",
        "skills": ["script-writing-v3", "continuity-bible-v3", "content-quality-review-v3", "cinematography-v3"],
        "system_guidance": (
            "Maintain strict historical chronology, period-accurate props/wardrobe, and grounded claims. "
            "Flag any date, casualty figure, or quote not backed by user references as UNVERIFIED."
        ),
    },
    "bible_stories": {
        "id": "bible_stories",
        "name_vi": "Câu chuyện Kinh Thánh",
        "name_en": "Bible Stories",
        "genre": "Biblical Narrative",
        "content_style": "Reverent epic storytelling with vivid ancient Near East atmosphere",
        "aspect_ratio": "16:9",
        "scene_duration_seconds": 6,
        "video_duration_seconds": 300,
        "visual_style": "Epic desert sunlight, volumetric dust rays, woven linen robes, ancient stone architecture, painterly cinematic lighting",
        "skills": ["script-writing-v3", "continuity-bible-v3", "cinematography-v3", "content-quality-review-v3"],
        "system_guidance": (
            "Tell the story with emotional reverence, faithful narrative arc, consistent character faces/robes across every scene, "
            "and awe-inspiring wide/close-up cinematography."
        ),
    },
    "cinematic_storytelling": {
        "id": "cinematic_storytelling",
        "name_vi": "Kể chuyện Điện ảnh",
        "name_en": "Cinematic Storytelling",
        "genre": "Narrative Film",
        "content_style": "Three-act emotional visual storytelling",
        "aspect_ratio": "16:9",
        "scene_duration_seconds": 6,
        "video_duration_seconds": 180,
        "visual_style": "Anamorphic 35mm cinema, motivated practical lighting, shallow depth of field, expressive character blocking",
        "skills": ["script-writing-v3", "cinematography-v3", "action-analysis-v3", "continuity-bible-v3", "prompt-engineering-v4"],
        "system_guidance": (
            "Show don't tell. Build a clear hook, escalating conflict, visual turning point, and resonant ending. "
            "Specify exact character blocking, facial micro-expressions, and motivated camera movement for every scene."
        ),
    },
    "educational_content": {
        "id": "educational_content",
        "name_vi": "Nội dung Giáo dục & Giải thích",
        "name_en": "Educational Content",
        "genre": "Education",
        "content_style": "Clear concept-by-concept visual explainer",
        "aspect_ratio": "16:9",
        "scene_duration_seconds": 6,
        "video_duration_seconds": 240,
        "visual_style": "Clean studio lighting, crisp visual metaphors, high-readability composition, uncluttered backgrounds",
        "skills": ["script-writing-v3", "content-quality-review-v3", "youtube-strategy-seo-v3"],
        "system_guidance": (
            "Break complex concepts into progressive mental models with concrete visual metaphors. "
            "Avoid jargon without explanation and verify factual accuracy."
        ),
    },
    "youtube_shorts": {
        "id": "youtube_shorts",
        "name_vi": "YouTube Shorts / Reels (9:16)",
        "name_en": "YouTube Shorts",
        "genre": "Short-Form Vertical",
        "content_style": "High-retention 30-60s vertical storytelling",
        "aspect_ratio": "9:16",
        "scene_duration_seconds": 4,
        "video_duration_seconds": 48,
        "visual_style": "Vertical 9:16 framing, bold central subject, dynamic kinetic motion, punchy contrast",
        "skills": ["script-writing-v3", "youtube-strategy-seo-v3", "prompt-engineering-v4"],
        "system_guidance": (
            "Open with an immediate 2-second visual and verbal hook. Keep scenes crisp (3-5s each), vertical 9:16 safe-zone aware, "
            "zero filler, ending with a tight payoff or seamless loop."
        ),
    },
    "youtube_long_form": {
        "id": "youtube_long_form",
        "name_vi": "YouTube Long-form (8–15 phút)",
        "name_en": "YouTube Long-form",
        "genre": "Long-Form YouTube",
        "content_style": "Chaptered retention-engineered YouTube documentary/essay",
        "aspect_ratio": "16:9",
        "scene_duration_seconds": 6,
        "video_duration_seconds": 480,
        "visual_style": "Cohesive cinematic documentary aesthetic with chapter visual shifts and strong thumbnail focal scenes",
        "skills": ["script-writing-v3", "youtube-strategy-seo-v3", "continuity-bible-v3", "content-quality-review-v3"],
        "system_guidance": (
            "Design 4-6 distinct chapters with mini-hooks every 60-90 seconds to sustain retention. "
            "Prevent chapter overlap and include 3 thumbnail concept prompts + SEO packaging."
        ),
    },
    "product_commercial": {
        "id": "product_commercial",
        "name_vi": "Quảng cáo Sản phẩm (Commercial)",
        "name_en": "Product Commercial",
        "genre": "Commercial",
        "content_style": "High-conversion hero product showcase",
        "aspect_ratio": "16:9",
        "scene_duration_seconds": 4,
        "video_duration_seconds": 32,
        "visual_style": "Macro commercial product lighting, crisp rim highlights, clean luxury studio surface, smooth dolly/orbit camera",
        "skills": ["script-writing-v3", "cinematography-v3", "prompt-engineering-v4"],
        "system_guidance": (
            "Follow Problem -> Hero Reveal -> Key Benefit Proof -> Emotional Outcome -> Clear CTA. "
            "Describe exact product geometry, material reflections, and smooth macro camera moves."
        ),
    },
    "custom_workflow": {
        "id": "custom_workflow",
        "name_vi": "Quy trình Tùy chỉnh (Custom)",
        "name_en": "Custom Workflow",
        "genre": "Custom",
        "content_style": "User-defined custom content production",
        "aspect_ratio": "16:9",
        "scene_duration_seconds": 6,
        "video_duration_seconds": 120,
        "visual_style": "Clean cinematic realism adapted to user brief",
        "skills": ["script-writing-v3", "prompt-engineering-v4", "continuity-bible-v3"],
        "system_guidance": "Follow the user's exact creative brief, custom pipeline steps, and style preferences.",
    },
}


def default_config(preset_id: str = "cinematic_storytelling", store=None) -> dict[str, Any]:
    preset = PRODUCTION_PRESETS.get(preset_id, PRODUCTION_PRESETS["cinematic_storytelling"])
    lang_chat = (store.setting("lang_chat") if store else None) or "vi"
    lang_script = (store.setting("lang_script") if store else None) or "vi"
    lang_voice = (store.setting("lang_voice") if store else None) or "vi"
    lang_img = (store.setting("lang_image_prompt") if store else None) or "en"
    lang_vid = (store.setting("lang_video_prompt") if store else None) or "en"
    dur = int(preset["video_duration_seconds"])
    scene_dur = int(preset["scene_duration_seconds"])
    return {
        "topic": "",
        "genre": preset["genre"],
        "content_style": preset["content_style"],
        "audience": "General YouTube & Digital Audience",
        "platform": "YouTube Shorts" if preset_id == "youtube_shorts" else "YouTube",
        "chat_language": lang_chat,
        "script_language": lang_script,
        "voiceover_language": lang_voice,
        "image_prompt_language": lang_img,
        "video_prompt_language": lang_vid,
        "video_duration_seconds": dur,
        "scene_duration_seconds": scene_dur,
        "scene_count": max(1, math.ceil(dur / max(1, scene_dur))),
        "aspect_ratio": preset["aspect_ratio"],
        "visual_style": preset["visual_style"],
        "image_model": "muse",
        "video_model": "muse",
        "skipped_steps": [],
    }


def _loads(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return fallback


class ScriptStudioService:
    """Backend service for AI Script Writing Studio with strict per-project isolation."""

    def __init__(self, store, ai_providers=None, skill_registry=None):
        self.store = store
        self.ai_providers = ai_providers
        self._skill_registry = skill_registry
        self._lock = threading.RLock()
        self._active_cancel: dict[str, threading.Event] = {}

    def _get_registry(self):
        if self._skill_registry is None:
            from .skillcenter.v3.registry_v3 import SkillRegistryV3
            self._skill_registry = SkillRegistryV3(Path(self.store.path).parent)
        return self._skill_registry

    def presets(self) -> list[dict[str, Any]]:
        return [dict(v) for v in PRODUCTION_PRESETS.values()]

    def pipeline_steps(self) -> list[dict[str, Any]]:
        return [dict(s) for s in PIPELINE_STEPS]

    def route_skills(self, preset_id: str, user_message: str = "") -> list[dict[str, Any]]:
        """Select minimal relevant skills for the active preset & request (no full-catalog dump)."""
        reg = self._get_registry()
        preset = PRODUCTION_PRESETS.get(preset_id, PRODUCTION_PRESETS["cinematic_storytelling"])
        wanted = list(preset.get("skills") or ["script-writing-v3"])
        low = (user_message or "").lower()
        if any(k in low for k in ("seo", "title", "thumbnail", "youtube", "tiêu đề")):
            if "youtube-strategy-seo-v3" not in wanted:
                wanted.append("youtube-strategy-seo-v3")
        if any(k in low for k in ("fact", "kiểm tra", "review", "trùng", "mâu thuẫn")):
            if "content-quality-review-v3" not in wanted:
                wanted.append("content-quality-review-v3")
        if any(k in low for k in ("prompt", "veo", "muse", "image", "video")):
            if "prompt-engineering-v4" not in wanted:
                wanted.append("prompt-engineering-v4")
        resolved = []
        for sid in wanted[:6]:
            try:
                sk = reg.resolve(sid, level=2)
            except KeyError:
                continue
            if sk:
                resolved.append({
                    "skill_id": sk["skill_id"],
                    "name": sk.get("name", sid),
                    "version": sk.get("version", "3.0.0"),
                    "category": sk.get("category", ""),
                    "instructions": sk.get("instructions", ""),
                })
        return resolved

    # ---------------- Project CRUD ----------------
    def create_project(self, name: str, preset_id: str = "cinematic_storytelling", config: dict | None = None) -> dict[str, Any]:
        clean_name = re.sub(r"\s+", " ", str(name or "")).strip() or "Dự án kịch bản mới"
        if preset_id not in PRODUCTION_PRESETS:
            preset_id = "cinematic_storytelling"
        cfg = default_config(preset_id, self.store)
        if isinstance(config, dict):
            cfg.update({k: v for k, v in config.items() if v is not None})
        if cfg.get("video_duration_seconds") and cfg.get("scene_duration_seconds") and not (isinstance(config, dict) and config.get("scene_count")):
            cfg["scene_count"] = max(1, math.ceil(int(cfg["video_duration_seconds"]) / max(1, int(cfg["scene_duration_seconds"]))))
        pid = "sp_" + uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock, self.store.connect() as db:
            db.execute(
                """INSERT INTO script_projects
                   (project_id, name, preset_id, config_json, context_json, outline_json,
                    chapters_json, characters_json, locations_json, visual_style,
                    references_json, quality_json, status, created, updated)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)""",
                (
                    pid,
                    clean_name[:120],
                    preset_id,
                    json.dumps(cfg, ensure_ascii=False),
                    json.dumps({"summary": "", "notes": ""}, ensure_ascii=False),
                    json.dumps({"hook": "", "logline": "", "beats": []}, ensure_ascii=False),
                    "[]",
                    "[]",
                    "[]",
                    str(cfg.get("visual_style") or ""),
                    "[]",
                    "{}",
                    now,
                    now,
                ),
            )
        self.save_version(pid, label="Khởi tạo dự án")
        return self.get_project(pid)

    def list_projects(self, query: str = "") -> list[dict[str, Any]]:
        q = (query or "").strip().lower()
        with self.store.connect() as db:
            rows = db.execute(
                """SELECT p.project_id, p.name, p.preset_id, p.status, p.created, p.updated,
                          p.config_json,
                          (SELECT COUNT(*) FROM script_scenes s WHERE s.project_id = p.project_id) AS scene_count,
                          (SELECT COUNT(*) FROM script_messages m WHERE m.project_id = p.project_id) AS message_count,
                          (SELECT COUNT(*) FROM script_versions v WHERE v.project_id = p.project_id) AS version_count
                   FROM script_projects p
                   ORDER BY p.updated DESC"""
            ).fetchall()
        items = []
        for r in rows:
            cfg = _loads(r["config_json"], {})
            item = {
                "project_id": r["project_id"],
                "name": r["name"],
                "preset_id": r["preset_id"],
                "status": r["status"],
                "topic": str(cfg.get("topic") or ""),
                "aspect_ratio": str(cfg.get("aspect_ratio") or "16:9"),
                "scene_count": int(r["scene_count"] or 0),
                "message_count": int(r["message_count"] or 0),
                "version_count": int(r["version_count"] or 0),
                "created": float(r["created"]),
                "updated": float(r["updated"]),
            }
            if q and q not in item["name"].lower() and q not in item["topic"].lower() and q not in item["preset_id"].lower():
                continue
            items.append(item)
        return items

    def get_project(self, project_id: str) -> dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM script_projects WHERE project_id=?", (project_id,)).fetchone()
            if not row:
                raise KeyError(f"Không tìm thấy dự án kịch bản: {project_id}")
            scenes = [
                dict(r) for r in db.execute(
                    "SELECT * FROM script_scenes WHERE project_id=? ORDER BY chapter_index ASC, scene_index ASC",
                    (project_id,),
                ).fetchall()
            ]
            messages = [
                {
                    "message_id": r["message_id"],
                    "role": r["role"],
                    "content": r["content"],
                    "model": r["model"],
                    "skills": _loads(r["skills_json"], []),
                    "attachments": _loads(r["attachments_json"], []),
                    "created": float(r["created"]),
                }
                for r in db.execute(
                    "SELECT * FROM script_messages WHERE project_id=? ORDER BY created ASC",
                    (project_id,),
                ).fetchall()
            ]
            versions = [
                {
                    "version_id": r["version_id"],
                    "version_number": int(r["version_number"]),
                    "label": r["label"],
                    "created": float(r["created"]),
                }
                for r in db.execute(
                    "SELECT version_id, version_number, label, created FROM script_versions WHERE project_id=? ORDER BY version_number DESC",
                    (project_id,),
                ).fetchall()
            ]
        return {
            "project_id": row["project_id"],
            "name": row["name"],
            "preset_id": row["preset_id"],
            "config": _loads(row["config_json"], default_config(row["preset_id"], self.store)),
            "context": _loads(row["context_json"], {}),
            "outline": _loads(row["outline_json"], {}),
            "chapters": _loads(row["chapters_json"], []),
            "characters": _loads(row["characters_json"], []),
            "locations": _loads(row["locations_json"], []),
            "visual_style": row["visual_style"],
            "references": _loads(row["references_json"], []),
            "quality": _loads(row["quality_json"], {}),
            "status": row["status"],
            "created": float(row["created"]),
            "updated": float(row["updated"]),
            "scenes": scenes,
            "messages": messages,
            "versions": versions,
        }

    def update_project(self, project_id: str, patch: dict[str, Any], *, snapshot_label: str = "") -> dict[str, Any]:
        proj = self.get_project(project_id)
        name = str(patch.get("name", proj["name"])).strip() or proj["name"]
        preset_id = str(patch.get("preset_id", proj["preset_id"]))
        if preset_id not in PRODUCTION_PRESETS:
            preset_id = proj["preset_id"]
        cfg = dict(proj["config"])
        if isinstance(patch.get("config"), dict):
            cfg.update(patch["config"])
        # Recompute scene_count if duration changed and scene_count wasn't explicitly pinned
        if "config" in patch and isinstance(patch["config"], dict):
            if ("video_duration_seconds" in patch["config"] or "scene_duration_seconds" in patch["config"]) and "scene_count" not in patch["config"]:
                cfg["scene_count"] = max(1, math.ceil(int(cfg.get("video_duration_seconds", 60)) / max(1, int(cfg.get("scene_duration_seconds", 6)))))
        context = patch["context"] if isinstance(patch.get("context"), dict) else proj["context"]
        outline = patch["outline"] if isinstance(patch.get("outline"), dict) else proj["outline"]
        chapters = patch["chapters"] if isinstance(patch.get("chapters"), list) else proj["chapters"]
        characters = patch["characters"] if isinstance(patch.get("characters"), list) else proj["characters"]
        locations = patch["locations"] if isinstance(patch.get("locations"), list) else proj["locations"]
        visual_style = str(patch["visual_style"]) if "visual_style" in patch else proj["visual_style"]
        references = patch["references"] if isinstance(patch.get("references"), list) else proj["references"]
        status = str(patch.get("status", proj["status"]))
        now = time.time()
        with self._lock, self.store.connect() as db:
            db.execute(
                """UPDATE script_projects
                   SET name=?, preset_id=?, config_json=?, context_json=?, outline_json=?,
                       chapters_json=?, characters_json=?, locations_json=?, visual_style=?,
                       references_json=?, status=?, updated=?
                   WHERE project_id=?""",
                (
                    name[:120],
                    preset_id,
                    json.dumps(cfg, ensure_ascii=False),
                    json.dumps(context, ensure_ascii=False),
                    json.dumps(outline, ensure_ascii=False),
                    json.dumps(chapters, ensure_ascii=False),
                    json.dumps(characters, ensure_ascii=False),
                    json.dumps(locations, ensure_ascii=False),
                    visual_style,
                    json.dumps(references, ensure_ascii=False),
                    status,
                    now,
                    project_id,
                ),
            )
        if snapshot_label:
            self.save_version(project_id, label=snapshot_label)
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> dict[str, Any]:
        with self._lock, self.store.connect() as db:
            cur = db.execute("DELETE FROM script_projects WHERE project_id=?", (project_id,))
            if cur.rowcount == 0:
                raise KeyError(f"Không tìm thấy dự án: {project_id}")
        return {"deleted": project_id}

    def duplicate_project(self, project_id: str, new_name: str = "") -> dict[str, Any]:
        src = self.get_project(project_id)
        copy_name = (new_name or f"{src['name']} (Bản sao)").strip()[:120]
        created = self.create_project(copy_name, preset_id=src["preset_id"], config=src["config"])
        pid = created["project_id"]
        self.update_project(
            pid,
            {
                "context": src["context"],
                "outline": src["outline"],
                "chapters": src["chapters"],
                "characters": src["characters"],
                "locations": src["locations"],
                "visual_style": src["visual_style"],
                "references": src["references"],
            },
            snapshot_label="Nhân bản từ " + src["name"],
        )
        for sc in src["scenes"]:
            self.upsert_scene(pid, {
                "chapter_index": sc["chapter_index"],
                "scene_index": sc["scene_index"],
                "title": sc["title"],
                "narration": sc["narration"],
                "visual_action": sc["visual_action"],
                "camera_direction": sc["camera_direction"],
                "duration_seconds": sc["duration_seconds"],
                "image_prompt": sc["image_prompt"],
                "video_prompt": sc["video_prompt"],
                "reference_token": sc["reference_token"],
                "reference_image_path": sc["reference_image_path"],
            })
        return self.get_project(pid)

    # ---------------- Version History & Restore ----------------
    def save_version(self, project_id: str, label: str = "Autosave") -> dict[str, Any]:
        proj = self.get_project(project_id)
        snapshot = {k: proj[k] for k in ("name", "preset_id", "config", "context", "outline", "chapters", "characters", "locations", "visual_style", "references", "scenes")}
        vid = "sv_" + uuid.uuid4().hex[:10]
        now = time.time()
        with self._lock, self.store.connect() as db:
            row = db.execute("SELECT COALESCE(MAX(version_number), 0) FROM script_versions WHERE project_id=?", (project_id,)).fetchone()
            next_num = int(row[0] or 0) + 1
            db.execute(
                "INSERT INTO script_versions(version_id, project_id, version_number, label, snapshot_json, created) VALUES(?,?,?,?,?,?)",
                (vid, project_id, next_num, str(label or f"v{next_num}")[:120], json.dumps(snapshot, ensure_ascii=False), now),
            )
        return {"version_id": vid, "version_number": next_num, "label": label, "created": now}

    def restore_version(self, project_id: str, version_id: str) -> dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute(
                "SELECT snapshot_json, version_number, label FROM script_versions WHERE project_id=? AND version_id=?",
                (project_id, version_id),
            ).fetchone()
            if not row:
                raise KeyError("Không tìm thấy phiên bản cần khôi phục.")
            snap = _loads(row["snapshot_json"], {})
        self.update_project(project_id, snap)
        with self._lock, self.store.connect() as db:
            db.execute("DELETE FROM script_scenes WHERE project_id=?", (project_id,))
            now = time.time()
            for sc in snap.get("scenes") or []:
                db.execute(
                    """INSERT INTO script_scenes
                       (scene_id, project_id, chapter_index, scene_index, title, narration, visual_action,
                        camera_direction, duration_seconds, image_prompt, video_prompt, reference_token,
                        reference_image_path, image_job_id, video_job_id, status, updated)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        sc.get("scene_id") or ("sc_" + uuid.uuid4().hex[:10]),
                        project_id,
                        int(sc.get("chapter_index") or 1),
                        int(sc.get("scene_index") or 1),
                        str(sc.get("title") or ""),
                        str(sc.get("narration") or ""),
                        str(sc.get("visual_action") or ""),
                        str(sc.get("camera_direction") or ""),
                        float(sc.get("duration_seconds") or 6.0),
                        str(sc.get("image_prompt") or ""),
                        str(sc.get("video_prompt") or ""),
                        str(sc.get("reference_token") or ""),
                        str(sc.get("reference_image_path") or ""),
                        str(sc.get("image_job_id") or ""),
                        str(sc.get("video_job_id") or ""),
                        str(sc.get("status") or "draft"),
                        now,
                    ),
                )
        self.save_version(project_id, label=f"Khôi phục v{row['version_number']}")
        return self.get_project(project_id)

    # ---------------- Scenes CRUD (stable scene_id) ----------------
    def upsert_scene(self, project_id: str, scene: dict[str, Any]) -> dict[str, Any]:
        self.get_project(project_id)  # validate existence
        sid = str(scene.get("scene_id") or "").strip() or ("sc_" + uuid.uuid4().hex[:10])
        now = time.time()
        with self._lock, self.store.connect() as db:
            exists = db.execute(
                "SELECT scene_id, image_prompt, video_prompt, prompt_locked, selected_provider, selected_model, generation_settings_json "
                "FROM script_scenes WHERE scene_id=? AND project_id=?",
                (sid, project_id),
            ).fetchone()
            if exists:
                currently_locked = bool(exists["prompt_locked"])
                new_lock = int(bool(scene["prompt_locked"])) if "prompt_locked" in scene else int(currently_locked)
                # Respect prompt_locked: keep user-locked prompts unless the caller explicitly unlocks them
                keep_locked = currently_locked and new_lock == 1 and not bool(scene.get("allow_locked_edit"))
                img_p = str(exists["image_prompt"] or "") if keep_locked else str(scene.get("image_prompt", exists["image_prompt"]) or "")
                vid_p = str(exists["video_prompt"] or "") if keep_locked else str(scene.get("video_prompt", exists["video_prompt"]) or "")
                sel_prov = str(scene.get("selected_provider", exists["selected_provider"]) or "muse")
                sel_mod = str(scene.get("selected_model", exists["selected_model"]) or "")
                gen_cfg = (
                    json.dumps(scene["generation_settings"], ensure_ascii=False)
                    if isinstance(scene.get("generation_settings"), dict)
                    else str(scene.get("generation_settings_json", exists["generation_settings_json"]) or "{}")
                )
                db.execute(
                    """UPDATE script_scenes
                       SET chapter_index=?, scene_index=?, title=?, narration=?, visual_action=?,
                           camera_direction=?, duration_seconds=?, image_prompt=?, video_prompt=?,
                           reference_token=?, reference_image_path=?, selected_provider=?, selected_model=?,
                           generation_settings_json=?, prompt_locked=?, status=?, updated=?
                       WHERE scene_id=? AND project_id=?""",
                    (
                        int(scene.get("chapter_index") or 1),
                        int(scene.get("scene_index") or 1),
                        str(scene.get("title") or ""),
                        str(scene.get("narration") or ""),
                        str(scene.get("visual_action") or ""),
                        str(scene.get("camera_direction") or ""),
                        float(scene.get("duration_seconds") or 6.0),
                        img_p,
                        vid_p,
                        str(scene.get("reference_token") or ""),
                        str(scene.get("reference_image_path") or ""),
                        sel_prov,
                        sel_mod,
                        gen_cfg,
                        new_lock,
                        str(scene.get("status") or "draft"),
                        now,
                        sid,
                        project_id,
                    ),
                )
            else:
                sel_prov = str(scene.get("selected_provider") or "muse")
                sel_mod = str(scene.get("selected_model") or "")
                gen_cfg = (
                    json.dumps(scene["generation_settings"], ensure_ascii=False)
                    if isinstance(scene.get("generation_settings"), dict)
                    else str(scene.get("generation_settings_json") or "{}")
                )
                new_lock = int(bool(scene.get("prompt_locked", False)))
                db.execute(
                    """INSERT INTO script_scenes
                       (scene_id, project_id, chapter_index, scene_index, title, narration, visual_action,
                        camera_direction, duration_seconds, image_prompt, video_prompt, reference_token,
                        reference_image_path, image_job_id, video_job_id, selected_provider, selected_model,
                        generation_settings_json, prompt_locked, status, updated)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'','',?,?,?,?,?,?)""",
                    (
                        sid,
                        project_id,
                        int(scene.get("chapter_index") or 1),
                        int(scene.get("scene_index") or 1),
                        str(scene.get("title") or ""),
                        str(scene.get("narration") or ""),
                        str(scene.get("visual_action") or ""),
                        str(scene.get("camera_direction") or ""),
                        float(scene.get("duration_seconds") or 6.0),
                        str(scene.get("image_prompt") or ""),
                        str(scene.get("video_prompt") or ""),
                        str(scene.get("reference_token") or ""),
                        str(scene.get("reference_image_path") or ""),
                        sel_prov,
                        sel_mod,
                        gen_cfg,
                        new_lock,
                        str(scene.get("status") or "draft"),
                        now,
                    ),
                )
            db.execute("UPDATE script_projects SET updated=? WHERE project_id=?", (now, project_id))
        return self.get_project(project_id)

    def delete_scene(self, project_id: str, scene_id: str) -> dict[str, Any]:
        with self._lock, self.store.connect() as db:
            db.execute("DELETE FROM script_scenes WHERE project_id=? AND scene_id=?", (project_id, scene_id))
            db.execute("UPDATE script_projects SET updated=? WHERE project_id=?", (time.time(), project_id))
        return self.get_project(project_id)

    # ---------------- Reference Documents ----------------
    def attach_reference(self, project_id: str, title: str, content: str, source_path: str = "") -> dict[str, Any]:
        proj = self.get_project(project_id)
        refs = list(proj["references"])
        refs.append({
            "ref_id": "ref_" + uuid.uuid4().hex[:8],
            "title": (title or Path(source_path).name or "Tài liệu tham chiếu")[:120],
            "content": str(content or "")[:20000],
            "source_path": str(source_path or ""),
            "added_at": time.time(),
        })
        return self.update_project(project_id, {"references": refs})

    def remove_reference(self, project_id: str, ref_id: str) -> dict[str, Any]:
        proj = self.get_project(project_id)
        refs = [r for r in proj["references"] if r.get("ref_id") != ref_id]
        return self.update_project(project_id, {"references": refs})

    # ---------------- AI Chat & Structured Generation ----------------
    def _build_system_prompt(self, proj: dict[str, Any], active_skills: list[dict[str, Any]]) -> str:
        preset = PRODUCTION_PRESETS.get(proj["preset_id"], PRODUCTION_PRESETS["cinematic_storytelling"])
        cfg = proj["config"]
        skipped = set(cfg.get("skipped_steps") or [])
        active_steps = [f"{s['id']}. {s['en']}" for s in PIPELINE_STEPS if s["key"] not in skipped]
        skills_text = "\n".join(f"- [{s['skill_id']} v{s['version']}]: {s['instructions'][:700]}" for s in active_skills)
        refs_text = "\n".join(f"- {r.get('title')}: {str(r.get('content') or '')[:1200]}" for r in proj["references"][:5])
        return (
            "You are HanaMedia AI Script Writing Studio Director.\n"
            f"Project: {proj['name']} (ID: {proj['project_id']})\n"
            f"Preset: {preset['name_en']} — {preset['system_guidance']}\n"
            f"Config: topic={cfg.get('topic')}, genre={cfg.get('genre')}, audience={cfg.get('audience')}, "
            f"platform={cfg.get('platform')}, duration={cfg.get('video_duration_seconds')}s, "
            f"scene_duration={cfg.get('scene_duration_seconds')}s, target_scenes={cfg.get('scene_count')}, "
            f"aspect_ratio={cfg.get('aspect_ratio')}, visual_style={proj.get('visual_style') or cfg.get('visual_style')}, "
            f"image_model={cfg.get('image_model')}, video_model={cfg.get('video_model')}.\n"
            f"Language Rules (STRICT):\n"
            f"- Reply / Chat Language: {cfg.get('chat_language', 'vi')}\n"
            f"- Script Language: {cfg.get('script_language', 'vi')}\n"
            f"- Voice-over Language: {cfg.get('voiceover_language', 'vi')}\n"
            f"- Image Prompt Language: {cfg.get('image_prompt_language', 'en')}\n"
            f"- Video Prompt Language: {cfg.get('video_prompt_language', 'en')}\n"
            f"Active Pipeline Steps: {', '.join(active_steps)}\n"
            f"Active Routed Skills:\n{skills_text}\n"
            f"Attached Reference Documents (ground factual claims ONLY in these; mark unsourced facts UNVERIFIED):\n{refs_text or '(None attached)'}\n"
            f"Existing Continuity Context: characters={json.dumps(proj['characters'], ensure_ascii=False)[:1200]}, "
            f"locations={json.dumps(proj['locations'], ensure_ascii=False)[:1000]}.\n"
            "When producing or updating scenes, include a fenced ```json``` block with optional keys: "
            "`outline`, `chapters`, `characters`, `locations`, `visual_style`, `scenes` "
            "(each scene: `chapter_index`, `scene_index`, `title`, `narration`, `visual_action`, `camera_direction`, "
            "`duration_seconds`, `image_prompt`, `video_prompt`)."
        )

    def _extract_structured_updates(self, text: str) -> dict[str, Any]:
        """Parse optional fenced JSON payload returned by real LLM to sync right panel & scene list."""
        for m in re.finditer(r"```json\s*(\{.*?\})\s*```", text or "", flags=re.S):
            try:
                data = json.loads(m.group(1))
                if isinstance(data, dict):
                    return data
            except Exception:  # noqa: BLE001
                continue
        return {}

    def stop_generation(self, project_id: str) -> dict[str, Any]:
        ev = self._active_cancel.get(project_id)
        if ev:
            ev.set()
        return {"stopped": True, "project_id": project_id}

    def chat(
        self,
        project_id: str,
        message: str,
        *,
        provider: str = "",
        model: str = "",
        attachments: list[str] | None = None,
        edit_message_id: str = "",
        mode: str = "chat",
    ) -> dict[str, Any]:
        """Send a real prompt to configured AI provider (Gemini/OpenAI/Claude/CLI) for this isolated project."""
        proj = self.get_project(project_id)
        text = str(message or "").strip()
        if not text:
            raise ValueError("Nhập nội dung yêu cầu trước khi gửi.")

        active_skills = self.route_skills(proj["preset_id"], text)
        now = time.time()
        with self._lock, self.store.connect() as db:
            if edit_message_id:
                db.execute(
                    "UPDATE script_messages SET content=?, attachments_json=? WHERE message_id=? AND project_id=?",
                    (text, json.dumps(list(attachments or []), ensure_ascii=False), edit_message_id, project_id),
                )
            else:
                db.execute(
                    "INSERT INTO script_messages(message_id, project_id, role, content, model, skills_json, attachments_json, created) VALUES(?,?,?,?,?,?,?,?)",
                    ("sm_" + uuid.uuid4().hex[:10], project_id, "user", text, model or provider, "[]", json.dumps(list(attachments or []), ensure_ascii=False), now),
                )

        cancel_ev = threading.Event()
        self._active_cancel[project_id] = cancel_ev
        try:
            reply_text, used_model = self._call_real_ai(proj, text, active_skills, provider=provider, model=model, mode=mode, cancel_ev=cancel_ev)
        finally:
            self._active_cancel.pop(project_id, None)

        if cancel_ev.is_set():
            raise RuntimeError("Đã dừng lượt tạo nội dung theo yêu cầu.")

        # Apply structured updates if the AI returned a JSON block
        parsed = self._extract_structured_updates(reply_text)
        patch: dict[str, Any] = {}
        for k in ("outline", "chapters", "characters", "locations", "visual_style"):
            if k in parsed and parsed[k]:
                patch[k] = parsed[k]
        if patch:
            self.update_project(project_id, patch)
        if isinstance(parsed.get("scenes"), list) and parsed["scenes"]:
            for idx, sc in enumerate(parsed["scenes"], 1):
                if isinstance(sc, dict):
                    sc_copy = dict(sc)
                    sc_copy.setdefault("scene_index", idx)
                    self.upsert_scene(project_id, sc_copy)

        with self._lock, self.store.connect() as db:
            mid = "sm_" + uuid.uuid4().hex[:10]
            db.execute(
                "INSERT INTO script_messages(message_id, project_id, role, content, model, skills_json, attachments_json, created) VALUES(?,?,?,?,?,?,?,?)",
                (
                    mid,
                    project_id,
                    "assistant",
                    reply_text,
                    used_model,
                    json.dumps([s["skill_id"] for s in active_skills], ensure_ascii=False),
                    "[]",
                    time.time(),
                ),
            )
            db.execute("UPDATE script_projects SET updated=? WHERE project_id=?", (time.time(), project_id))

        self.save_version(project_id, label=f"AI ({used_model or 'provider'})")
        return {
            "project": self.get_project(project_id),
            "reply": reply_text,
            "model": used_model,
            "routed_skills": [s["skill_id"] for s in active_skills],
        }

    def _call_real_ai(
        self,
        proj: dict[str, Any],
        user_text: str,
        active_skills: list[dict[str, Any]],
        *,
        provider: str,
        model: str,
        mode: str,
        cancel_ev: threading.Event,
    ) -> tuple[str, str]:
        if not self.ai_providers:
            raise RuntimeError("Chưa cấu hình AI Provider. Vào Cài đặt để nhập API key (Gemini / OpenAI / Claude) hoặc cài CLI.")
        sys_prompt = self._build_system_prompt(proj, active_skills)
        history_lines = []
        for m in proj["messages"][-10:]:
            history_lines.append(f"[{m['role'].upper()}]: {m['content'][:1500]}")
        if mode == "continue":
            user_block = (
                "Conversation:\n" + "\n".join(history_lines)
                + "\n\nContinue cleanly from the last assistant response without repeating already written sections."
            )
        else:
            user_block = (
                ("Conversation:\n" + "\n".join(history_lines) + "\n\n" if history_lines else "")
                + f"[USER]: {user_text}"
            )

        if cancel_ev.is_set():
            raise RuntimeError("Đã dừng lượt tạo nội dung.")

        res = self.ai_providers.invoke_structured(
            "planning",
            system_prompt=sys_prompt,
            user_prompt=user_block,
            timeout_sec=120,
            allow_network=True,
            provider_override=provider or None,
        )
        if not isinstance(res, dict):
            raise RuntimeError("AI Provider trả về kết quả không hợp lệ.")
        pid = str(res.get("provider_id") or res.get("provider") or "")
        if pid == "local_deterministic":
            raise RuntimeError(
                "Chưa có AI Provider khả dụng để sinh kịch bản thật. "
                "Hãy cấu hình Gemini/OpenAI/Claude API key trong Cài đặt hoặc cài và đăng nhập Claude Code / Codex / Gemini CLI."
            )
        content = str(res.get("content") or "").strip()
        if not res.get("ok") or not content:
            err = str(res.get("error") or "AI Provider không trả về nội dung.")
            raise RuntimeError(f"AI Provider ({pid or provider or 'auto'}) lỗi: {err}")
        used = str(res.get("model") or pid or model or "ai")
        return content, used

    # ---------------- Quality Review Audit ----------------
    def run_quality_check(self, project_id: str) -> dict[str, Any]:
        """Deterministic pre-flight quality audit of script pacing, continuity, repetition, and fact grounding."""
        proj = self.get_project(project_id)
        scenes = proj["scenes"]
        cfg = proj["config"]
        issues: list[dict[str, Any]] = []
        score = 100

        if not scenes:
            issues.append({"severity": "warn", "scene_id": "", "code": "no_scenes", "message": "Chưa có cảnh nào trong danh sách Scene List."})
            score -= 20

        prev_cam = ""
        cam_streak = 0
        has_refs = bool(proj["references"])
        lang_vo = str(cfg.get("voiceover_language") or "vi")
        wps = 3.5 if lang_vo == "vi" else 2.5

        for sc in scenes:
            sid = sc["scene_id"]
            dur = max(1.0, float(sc.get("duration_seconds") or 6.0))
            narr = str(sc.get("narration") or "").strip()
            cam = str(sc.get("camera_direction") or "").strip().lower()
            img_p = str(sc.get("image_prompt") or "").strip()
            vid_p = str(sc.get("video_prompt") or "").strip()

            if narr:
                words = len(narr.split())
                est_sec = words / wps
                if est_sec > dur * 1.35:
                    issues.append({
                        "severity": "warn",
                        "scene_id": sid,
                        "code": "vo_too_long",
                        "message": f"Cảnh {sc['scene_index']}: Lời thoại ước tính ~{est_sec:.1f}s vượt thời lượng cảnh {dur:.1f}s.",
                    })
                    score -= 4
                # Flag numeric/year claims when no reference documents are attached
                if not has_refs and re.search(r"\b(1[0-9]{3}|20[0-2][0-9]|\d+%|\d+\s*(km|m|tons|million|billion|triệu|tỷ))\b", narr, re.I):
                    issues.append({
                        "severity": "info",
                        "scene_id": sid,
                        "code": "unverified_claim",
                        "message": f"Cảnh {sc['scene_index']}: Có số liệu/mốc thời gian nhưng chưa đính kèm tài liệu tham chiếu (UNVERIFIED).",
                    })
                    score -= 2

            if not img_p:
                issues.append({"severity": "warn", "scene_id": sid, "code": "missing_image_prompt", "message": f"Cảnh {sc['scene_index']}: Thiếu Image Prompt."})
                score -= 4
            if not vid_p:
                issues.append({"severity": "warn", "scene_id": sid, "code": "missing_video_prompt", "message": f"Cảnh {sc['scene_index']}: Thiếu Video Prompt."})
                score -= 4

            if cam and cam == prev_cam:
                cam_streak += 1
                if cam_streak >= 2:
                    issues.append({
                        "severity": "warn",
                        "scene_id": sid,
                        "code": "repeated_camera",
                        "message": f"Cảnh {sc['scene_index']}: Góc máy '{sc['camera_direction']}' lặp lại liên tiếp {cam_streak + 1} cảnh.",
                    })
                    score -= 3
            else:
                prev_cam = cam
                cam_streak = 0

        report = {
            "ok": score >= 75 and not any(i["severity"] == "error" for i in issues),
            "score": max(0, min(100, score)),
            "scene_count": len(scenes),
            "issue_count": len(issues),
            "issues": issues,
            "checked_at": time.time(),
        }
        with self._lock, self.store.connect() as db:
            db.execute("UPDATE script_projects SET quality_json=?, updated=? WHERE project_id=?", (json.dumps(report, ensure_ascii=False), time.time(), project_id))
        return report

    # ---------------- Export ----------------
    def export_project(self, project_id: str, fmt: str = "markdown") -> dict[str, Any]:
        proj = self.get_project(project_id)
        if fmt == "json":
            return {"format": "json", "filename": f"{proj['project_id']}.json", "content": json.dumps(proj, ensure_ascii=False, indent=2)}
        lines = [
            f"# {proj['name']}",
            f"- **Project ID:** `{proj['project_id']}`",
            f"- **Preset:** `{proj['preset_id']}`",
            f"- **Aspect Ratio:** `{proj['config'].get('aspect_ratio', '16:9')}`",
            f"- **Visual Style:** {proj['visual_style']}",
            "",
        ]
        outline = proj.get("outline") or {}
        if outline.get("hook"):
            lines += ["## Hook", str(outline["hook"]), ""]
        if proj["characters"]:
            lines += ["## Characters"] + [f"- {c}" for c in proj["characters"]] + [""]
        if proj["locations"]:
            lines += ["## Locations"] + [f"- {loc}" for loc in proj["locations"]] + [""]
        lines.append("## Scenes")
        for sc in proj["scenes"]:
            lines += [
                f"### Chapter {sc['chapter_index']} — Scene {sc['scene_index']}: {sc['title']} (`{sc['scene_id']}`)",
                f"- **Duration:** {sc['duration_seconds']}s | **Camera:** {sc['camera_direction']}",
                f"- **Voice-over:** {sc['narration']}",
                f"- **Action:** {sc['visual_action']}",
                f"- **Image Prompt:** `{sc['image_prompt']}`",
                f"- **Video Prompt:** `{sc['video_prompt']}`",
                "",
            ]
        return {"format": "markdown", "filename": f"{proj['project_id']}.md", "content": "\n".join(lines)}

    # ---------------- End-to-End Workflow Linkage (Section 7) ----------------
    def send_to_image_generation(self, project_id: str, scene_ids: list[str] | None = None) -> dict[str, Any]:
        """Push selected (or all) scene Image Prompts to Image Generation Studio (`store.references`) keeping project_id & scene_id."""
        proj = self.get_project(project_id)
        wanted = set(scene_ids or [])
        scenes = [s for s in proj["scenes"] if (not wanted or s["scene_id"] in wanted) and str(s.get("image_prompt") or "").strip()]
        if not scenes:
            raise ValueError("Chưa có cảnh nào có Image Prompt để gửi sang Tạo hình ảnh.")

        refs = self.store.references
        # Ensure Reference Studio project exists linked to this script project
        ref_slug = proj["project_id"]
        rows = []
        for idx, sc in enumerate(scenes, 1):
            rows.append({
                "index": int(sc["scene_index"] or idx),
                "name": sc["title"] or f"Scene {sc['scene_index']}",
                "prompt": sc["image_prompt"],
                "scene_id": sc["scene_id"],
                "project_id": project_id,
            })
        result = refs.import_scenes(ref_slug, proj["name"], rows)
        return {
            "ok": True,
            "project_id": project_id,
            "reference_project": ref_slug,
            "sent_count": len(rows),
            "result": result,
        }

    def send_to_video_generation(
        self,
        project_id: str,
        scene_ids: list[str] | None = None,
        *,
        engine_name: str = "",
        duration: int | None = None,
    ) -> dict[str, Any]:
        """Push selected (or all) scene Video Prompts (+ linked Reference Images) straight to AI Video Generation Queue (`store.enqueue`)."""
        proj = self.get_project(project_id)
        cfg = proj["config"]
        wanted = set(scene_ids or [])
        scenes = [s for s in proj["scenes"] if (not wanted or s["scene_id"] in wanted) and str(s.get("video_prompt") or "").strip()]
        if not scenes:
            raise ValueError("Chưa có cảnh nào có Video Prompt để gửi sang Tạo video AI.")

        target_engine = (engine_name or str(cfg.get("video_model") or "muse")).strip().lower()
        if target_engine not in ("muse", "veo"):
            target_engine = "muse"
        ratio = str(cfg.get("aspect_ratio") or "16:9")
        dur = int(duration or cfg.get("scene_duration_seconds") or (8 if target_engine == "veo" else 6))

        prompts = [str(sc["video_prompt"]).strip() for sc in scenes]
        images = [[sc["reference_token"]] if sc.get("reference_token") else [] for sc in scenes]
        sources = [f"[{proj['project_id']}:{sc['scene_id']}] {sc.get('title') or ''}".strip() for sc in scenes]
        batch_id = "scr-" + uuid.uuid4().hex[:20]

        self.store.enqueue(
            prompts,
            1,
            batch_id,
            images=images,
            mode="image" if any(images) else "text",
            sources=sources,
            options={"ratio": ratio, "duration": dur, "engine": target_engine},
        )
        # Link created job IDs back to script_scenes for end-to-end traceability
        now = time.time()
        enqueued_ids: list[str] = []
        with self._lock, self.store.connect() as db:
            rows = db.execute("SELECT id, ordinal FROM jobs WHERE batch=? ORDER BY ordinal ASC", (batch_id,)).fetchall()
            for sc, r in zip(scenes, rows):
                jid = str(r["id"])
                enqueued_ids.append(jid)
                db.execute(
                    "UPDATE script_scenes SET video_job_id=?, status='queued_video', updated=? WHERE scene_id=? AND project_id=?",
                    (jid, now, sc["scene_id"], project_id),
                )
        return {
            "ok": True,
            "project_id": project_id,
            "batch": batch_id,
            "engine": target_engine,
            "sent_count": len(enqueued_ids),
            "job_ids": enqueued_ids,
        }
