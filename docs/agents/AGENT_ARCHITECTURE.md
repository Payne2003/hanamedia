# Multi-Agent Orchestration Architecture V3.0

Tài liệu kiến trúc hệ thống điều phối 14 vai trò Agent trong `runner/skillcenter/v3/orchestrator.py` (`MultiAgentOrchestrator`).

## 1. Nguyên tắc điều phối chọn lọc
- **Không chạy cả 14 Agent cho mọi tác vụ**: `TASK_AGENT_ROUTES` định tuyến chính xác từng loại tác vụ tới đúng tập Agent cần thiết, đồng thời nạp Skill ở cấp Progressive Disclosure phù hợp (Level 1/2/3).
- Mỗi Agent khai báo rõ: `role`, `available_skills`, `allowed_tools`, `input_schema`, `output_schema`, `execution_budget`, `timeout_sec`, `error_handling`, `validation_rules`.

## 2. Danh mục 14 Vai trò Agent

| # | Vai trò Agent | Kỹ năng được cấp | Nhiệm vụ chính |
|---|---|---|---|
| 1 | **Research Agent** | `script-writing-v3` | Nghiên cứu dữ kiện, cấu trúc tài liệu tham khảo |
| 2 | **Video Analyst Agent** | `video-analysis-v3`, `cinematography-v3` | Phân tích video nguồn theo timeline (0.5s–8s / shot boundary) |
| 3 | **Action Analyst Agent** | `action-analysis-v3`, `video-analysis-v3` | Phân tích hành động 15 trường cho nhân vật, động vật, máy móc |
| 4 | **Director Agent** | `script-writing-v3`, `cinematography-v3`, `continuity-bible-v3` | Quyết định kể chuyện bằng hình ảnh & nhịp phân cảnh |
| 5 | **Cinematographer Agent** | `cinematography-v3` | Lựa chọn góc máy, cỡ cảnh, chuyển động camera, bố cục, ánh sáng |
| 6 | **Scriptwriter Agent** | `script-writing-v3`, `continuity-bible-v3` | Viết kịch bản tách riêng Script / Visual / Prompt / Voiceover / Audio Notes |
| 7 | **Prompt Engineer Agent** | `prompt-engineering-v4`, model & mode skills | Soạn & tối ưu prompt chuyên biệt theo từng model (Veo, Flow, Muse, Seedance, Kling, Hailuo, Image) |
| 8 | **Continuity Agent** | `continuity-bible-v3` | Duy trì Global Production Bible 11 mục giữa các cảnh |
| 9 | **Prompt Critic Agent** | `prompt-engineering-v4` | Chấm điểm rubric 100đ, phát hiện mâu thuẫn & giới hạn tối đa 2 vòng chỉnh sửa |
| 10 | **Voice Analyst Agent** | `video-editing-v3` | Phân tích file lời thoại có sẵn (FFmpeg + sidecar/local ASR), không ép TTS |
| 11 | **Music Analyst Agent** | `video-editing-v3` | Phân tích nhạc nền có sẵn (BPM, beats, năng lượng, LUFS, mood suy luận) |
| 12 | **Video Editor Agent** | `video-editing-v3`, `continuity-bible-v3` | Lập Edit Decision List (EDL) 17 trường & dựng Multitrack Timeline |
| 13 | **Audio Engineer Agent** | `video-editing-v3` | Hòa âm A1–A4, sidechain ducking & chuẩn hóa two-pass -14 LUFS |
| 14 | **Quality Control Agent** | `video-editing-v3`, `continuity-bible-v3` | Kiểm tra QC 4 lớp (Visual, Narrative, Audio, Export) trước khi hoàn tất |

## 3. Tuyến tác vụ tiêu biểu (`plan_execution(task)`)
- `prompt_only`: `Prompt Engineer Agent → Continuity Agent → Prompt Critic Agent`.
- `video_analysis`: `Video Analyst Agent → Action Analyst Agent → Cinematographer Agent`.
- `full_script_to_prompt`: `Research → Director → Scriptwriter → Cinematographer → Continuity → Prompt Engineer → Prompt Critic`.
- `video_editing`: `Voice Analyst → Music Analyst → Video Analyst → Video Editor → Audio Engineer → Quality Control`.
