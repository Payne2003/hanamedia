# HanaMedia Skill Inventory (Full Audit & V3.0 Registry)

## 1. Existing Legacy Workflow & Story Skills (Preserved 100%)
- `runner/workflows.py` & `runner/story_skills.py`: workflow `video-clone` & `story-outline` (đồng bộ `.claude/skills`, `.agents/skills`, `~/.codex/skills`).
- `runner/skillcenter/registry.py`: vòng đời Draft → Testing → Approved → Published / Disabled với snapshot backup.
- `docs/HANA_MEDIA_Prompt_Generator_V4.txt` & `docs/prompt-library.md`: tài liệu tham khảo prompt gốc được giữ nguyên làm dữ liệu đối chiếu.

## 2. Skill Engine V3.0 Catalog (17 Modular Skills — 17/17 PASS, Avg 100.0/100)

| Skill ID | Tên | Phiên bản | Danh mục | Test | Agents sử dụng | Nguồn tham khảo |
|---|---|---|---|---|---|---|
| `action-analysis-v3` | Action & Motion Analysis V3.0 | `v3.0.0` | `action_analysis` | PASS (100.0) | Action Analyst Agent | raphaelbgr/ai-video-prompting (MIT), dair-ai/Prompt-Engineering-Guide (MIT) |
| `cinematography-v3` | Cinematography & Visual Direction V3.0 | `v3.0.0` | `cinematography` | PASS (100.0) | Video Analyst Agent, Director Agent, Cinematographer Agent | raphaelbgr/ai-video-prompting (MIT), mcfly-tt/awesome-ai-video-prompts (MIT) |
| `continuity-bible-v3` | Global Production Bible & Continuity V3.0 | `v3.0.0` | `continuity` | PASS (100.0) | Director Agent, Continuity Agent, Video Editor Agent, Quality Control Agent | raphaelbgr/ai-video-prompting (MIT), anthropics/skills (Reference-Only (NONE SPDX)) |
| `mode-image-to-video` | Image-to-Video Mode Skill V3.0 | `v3.0.0` | `generation_mode` | PASS (100.0) | Prompt Engineer Agent | raphaelbgr/ai-video-prompting (MIT), mcfly-tt/awesome-ai-video-prompts (MIT) |
| `mode-reference-to-video` | Reference-to-Video Mode Skill V3.0 | `v3.0.0` | `generation_mode` | PASS (100.0) | Prompt Engineer Agent | raphaelbgr/ai-video-prompting (MIT) |
| `mode-text-to-video` | Text-to-Video Mode Skill V3.0 | `v3.0.0` | `generation_mode` | PASS (100.0) | Prompt Engineer Agent | raphaelbgr/ai-video-prompting (MIT), uniqaiapp/awesome-ai-video-prompts (CC-BY-4.0) |
| `model-flow` | Google Flow Prompt Skill V3.0 | `v3.0.0` | `model_specific` | PASS (100.0) | Prompt Engineer Agent | raphaelbgr/ai-video-prompting (MIT) |
| `model-hailuo` | HailuoAI (MiniMax) Prompt Skill V3.0 | `v3.0.0` | `model_specific` | PASS (100.0) | Prompt Engineer Agent | uniqaiapp/awesome-ai-video-prompts (CC-BY-4.0), mcfly-tt/awesome-ai-video-prompts (MIT) |
| `model-image-gen` | Reference & Keyframe Image Generation Skill V3.0 | `v3.0.0` | `model_specific` | PASS (100.0) | Prompt Engineer Agent | freestylefly/awesome-gpt-image-2 (MIT), raphaelbgr/ai-video-prompting (MIT) |
| `model-kling` | Kling Video Prompt Skill V3.0 | `v3.0.0` | `model_specific` | PASS (100.0) | Prompt Engineer Agent | uniqaiapp/awesome-ai-video-prompts (CC-BY-4.0), mcfly-tt/awesome-ai-video-prompts (MIT) |
| `model-muse` | Meta Muse Prompt Skill V3.0 | `v3.0.0` | `model_specific` | PASS (100.0) | Prompt Engineer Agent | raphaelbgr/ai-video-prompting (MIT), mcfly-tt/awesome-ai-video-prompts (MIT) |
| `model-seedance` | ByteDance Seedance Prompt Skill V3.0 | `v3.0.0` | `model_specific` | PASS (100.0) | Prompt Engineer Agent | raphaelbgr/ai-video-prompting (MIT), uniqaiapp/awesome-ai-video-prompts (CC-BY-4.0) |
| `model-veo` | Google Veo Prompt Skill V3.0 | `v3.0.0` | `model_specific` | PASS (100.0) | Prompt Engineer Agent | raphaelbgr/ai-video-prompting (MIT), uniqaiapp/awesome-ai-video-prompts (CC-BY-4.0) |
| `prompt-engineering-v4` | Prompt Engineering Engine V4.0 | `v4.0.0` | `prompt_engineering` | PASS (100.0) | Prompt Engineer Agent, Prompt Critic Agent | dair-ai/Prompt-Engineering-Guide (MIT), raphaelbgr/ai-video-prompting (MIT) |
| `script-writing-v3` | Structured Script & Storytelling V3.0 | `v3.0.0` | `script_writing` | PASS (100.0) | Research Agent, Director Agent, Scriptwriter Agent | social-media-skills/skills (MIT), danielmiessler/Fabric (MIT) |
| `video-analysis-v3` | Timeline Video Analysis V3.0 | `v3.0.0` | `video_analysis` | PASS (100.0) | Video Analyst Agent | Breakthrough/PySceneDetect (BSD-3-Clause), anthropics/skills (Reference-Only (NONE SPDX)) |
| `video-editing-v3` | AI Video Editing, EDL & Audio Mix V3.0 | `v3.0.0` | `video_editing` | PASS (100.0) | Voice Analyst Agent, Music Analyst Agent, Video Editor Agent, Audio Engineer Agent, Quality Control Agent | AcademySoftwareFoundation/OpenTimelineIO (Apache-2.0), WyattBlue/auto-editor (Unlicense) |
