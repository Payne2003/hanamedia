# AI Video Editor Architecture (`runner/editor/` & `hanaqt/pages/editor.py`)

## 1. Tổng quan
AI Video Editor của HanaMedia được thiết kế theo nguyên tắc **Local-First, Non-Destructive, Zero Forced AI Spend**:
- Người dùng đưa trực tiếp **kịch bản**, **thư mục video**, **thư mục lời thoại có sẵn**, **thư mục nhạc nền có sẵn** và **thư mục SFX tùy chọn** vào dự án.
- **Không bắt buộc Text-to-Speech (TTS)** và **không bắt buộc AI Music Generation** (`tts_required = False`, `ai_music_required = False`).
- **Không tự động tạo thêm video tốn quota** khi thiếu cảnh (đánh dấu `MISSING ASSET` để người dùng quyết định).
- **Không bao giờ ghi đè file gốc** và **không bao giờ chạy lệnh shell tùy ý do AI sinh ra**.

## 2. Kiến trúc Module (`runner/editor/`)

| Module | Vai trò |
|---|---|
| `inputs.py` | Đọc kịch bản (TXT, MD, JSON, DOCX bằng stdlib XML, Clipboard) và quét 4 thư mục media theo Natural Sort |
| `voice_analysis.py` | Phân tích âm học FFmpeg (`silencedetect`, `volumedetect`, `ebur128`), đọc sidecar SRT/TXT, tùy chọn `faster-whisper`/`whisper`, cache SHA-256 |
| `alignment.py` | Đối chiếu ngữ nghĩa kịch bản ↔ lời thoại (exact + fuzzy + token + monotonic + per-scene + acoustic fallback) |
| `music_analysis.py` | Giải mã PCM 8kHz qua FFmpeg tính BPM, beats, onsets, RMS, LUFS, dynamic range, intro/outro, mood suy luận |
| `video_assets.py` | Quét metadata FFprobe, dò ranh giới shot (`gt(scene,0.32)`), PIL 8×8 dHash phát hiện clip trùng & file lỗi |
| `matching.py` | Chấm điểm đa tiêu chí (40/20/15/10/10/5 mặc định, tùy chỉnh được), tìm B-roll, đánh dấu `MISSING ASSET` |
| `edl.py` | AI Editing Agent tạo EDL 17 trường cho 5 chế độ dựng + preset Muse (10s→8s), Flow/Veo (8s), Custom |
| `timeline.py` | Multitrack Timeline 7 track (`V1–V3`, `A1–A4`), chỉnh sửa thủ công, Undo/Redo, xuất OTIO JSON |
| `audio_mix.py` | Hòa âm A1–A4, sidechain ducking nhạc dưới lời thoại, two-pass `loudnorm` (-14 LUFS / -1 dBTP) |
| `render.py` | Render FFmpeg nền (720p/1080p/2K/4K, 16:9/9:16/1:1/21:9, H.264/H.265/AAC), dò HW encoder, tiến độ, hủy, dọn tạm |
| `qc.py` | QC 4 lớp (Visual, Narrative, Audio, Export) — chặn đánh dấu hoàn thành nếu có lỗi CRITICAL |
| `service.py` | `VideoEditorService` điều phối lưu trữ dự án JSON, cache và hàng đợi render nền |

## 3. HTTP API & Giao diện PySide6
- **GET**: `/api/editor/capabilities`, `/api/editor/projects`, `/api/editor/project/<id>`, `/api/editor/otio/<id>`, `/api/editor/render/<job_id>`.
- **POST** (bảo vệ tập trung bởi `runner/authz.py` với quyền `create_jobs`): `/api/editor/{create,scan,plan,edit,render,render-sync,cancel-render,qc}`.
- **Desktop GUI**: trang **`AI Video Editor`** (`hanaqt/pages/editor.py`, tab `editor` trong mục `SẢN XUẤT` của `hanaqt/app.py`).
