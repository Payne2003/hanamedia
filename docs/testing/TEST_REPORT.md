# Test & Benchmark Verification Report — Skill Engine V3.0 & AI Video Editing Agent

## 1. Kết quả kiểm thử tự động toàn bộ Repository

| Hạng mục | Lệnh chạy thực tế | Kết quả |
|---|---|---|
| **Toàn bộ Test Suite** | `QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests` | **`772` tests · `767 PASS`, `0 FAIL`, `0 ERROR`, `5 SKIP`** (`563.4s`) |
| **Skill Engine V3.0 & Prompt V4.0** | `tests/test_skill_engine_v3.py` | **`11 / 11 PASS`** |
| **AI Video Editor (Real FFmpeg)** | `tests/test_ai_video_editor.py` | **`6 / 6 PASS`** |
| **Qt GUI & Skill Center UI** | `tests/test_qt_gui.py`, `tests/test_skill_center_ui.py` | **100% PASS** (bao gồm `EditorPage` và tab `v3` mới) |
| **Live Loopback HTTP + RBAC** | `AppServer(0, ...)` `/api/skills/v3-*`, `/api/editor/*` | **PASS** (`200 OK` cho đọc/tạo hợp lệ, `403 Forbidden` khi license bị từ chối) |
| **Static Security Gate (Bandit)** | `bandit -r runner hanaqt proxy_store_server app.py desktop.py -lll -q` | **`0 HIGH` issues (`PASS`)** |
| **Static Lint (Ruff)** | `ruff check --select F401,F811,F821,F822,F823,E711,E712,B006 ...` | **`0 errors` (`PASS`)** |
| **Runtime Self-Check** | `python3 desktop.py --self-check` | **`ok` (`PASS`)** |

> 5 bài test `SKIP` là các bài test phụ thuộc hệ điều hành Windows hoặc công cụ bên ngoài vốn có sẵn từ nhánh `main` (không phát sinh skip mới).

## 2. Benchmark chất lượng Skill (200 Prompt nội bộ)

Chạy thật bằng `runner.skillcenter.v3.benchmark.run_skill_benchmark(20)` (10 danh mục × 20 prompt):
- **Legacy Avg Score:** `64.07 / 100` (`406` issues)
- **V4.0 Avg Score:** **`95.73 / 100`** (`5` issues, **`+31.66`** điểm)
- **Cải thiện / Suy giảm:** **`200 / 200`** cải thiện, **`0 / 200`** suy giảm
- **Thời gian chạy:** `322.0 ms` · **Token ước lượng TB:** `80.5 tokens`
- **Built-in Skill Quality Tests (`SkillRegistryV3.run_tests()`):** **`17 / 17 PASS`** (điểm TB `100.0 / 100`)

## 3. Benchmark thực tế AI Video Editor (FFmpeg thật, không mock)

Tất cả clip MP4 và âm thanh WAV dưới đây được sinh và xử lý thật qua FFmpeg nhúng (`imageio_ffmpeg`):

| Kịch bản kiểm thử thực tế | Thời gian phân tích | Độ tin cậy đối chiếu | Khớp cảnh | Thời lượng xuất | Sai số A/V sync | Loudness thực tế | Two-pass / Ducking | QC 4 lớp |
|---|---:|---:|---:|---:|---:|---:|---|---|
| **30s Documentary (Mixed 24/30 FPS, Mixed 360p/480p, Voice + Music)** | `1.58s` | `1.00` | `5 / 5` | `30.0s` | `0.00s` | `-14.0 LUFS` | `True` / `True` | **`PASSED`** |
| **60s Voice-Driven (Tên file ngược thứ tự `z06..z01`, Không nhạc nền)** | `37.53s` *(tổng phân tích + render + QC)* | `1.00` | `6 / 6` | `60.0s` | `0.00s` | `-14.0 LUFS` | `True` / `N/A` | **`PASSED`** |
| **Edge Cases (`tests/test_ai_video_editor.py`)** | `<10s` | — | — | — | — | — | — | **`PASSED`** |

Các tình huống biên đã kiểm chứng tự động trong `tests/test_ai_video_editor.py`:
- Định dạng kịch bản: `TXT`, `MD`, `JSON`, `DOCX` (stdlib XML), Clipboard.
- File video hỏng (`corrupted`), phát hiện trùng lặp perceptual dHash, `MISSING ASSET` (không tự chi tiêu quota tạo video và chặn hoàn tất QC).
- Preset **Muse** (clip nguồn 10s → cắt 8.0s đầu), khóa thời lượng (`lock_timeline_duration=True`), dự án không lời thoại / không nhạc nền.
- Bảo vệ chống ghi đè file nguồn (`ValueError`), hủy render đang chạy (`cancel_event`), chỉnh sửa thủ công timeline (`split` / `undo` / `redo` / xuất `OTIO`).

## 4. Hạng mục `UNVERIFIED` / `OPTIONAL` (Báo cáo trung thực)

| Hạng mục | Trạng thái | Lý do & cách xác minh |
|---|---|---|
| **Local Whisper ASR (`faster-whisper` / `openai-whisper`)** | `OPTIONAL / UNVERIFIED` | Máy chủ Linux CI không cài sẵn gói model Whisper; hệ thống tự nhận diện và kích hoạt khi máy người dùng cài `faster-whisper` hoặc `openai-whisper`, đồng thời hỗ trợ đầy đủ sidecar `.srt`/`.vtt`/`.txt` và FFmpeg acoustic fallback. |
| **Vision Model ngữ nghĩa sâu trên video không tên/mô tả** | `OPTIONAL / UNVERIFIED` | Chế độ cục bộ dùng FFprobe + shot boundary + keyframe dHash + sidecar `.txt`; cần kết nối VLM/API để mô tả nội dung khung hình không nhãn. |
| **Benchmark Video Editor 5 / 10 / 20 / 30 phút & GPU Hardware Encoder (NVENC/QSV/VideoToolbox)** | `UNVERIFIED` | VM Linux hiện tại chỉ có CPU (`libx264`/`libx265`) và không có GPU phần cứng; đã xác minh thực tế 30s và 60s (nhanh hơn thời gian thực), phần cứng GPU & dự án 20–30 phút cần đo trực tiếp trên Windows 10/11 thực tế. |
| **Blind comparison với prompt ChatGPT thật & đánh giá video render trên cloud model (Veo/Muse/Seedance/Kling/Hailuo)** | `UNVERIFIED` | Yêu cầu prompt mẫu ChatGPT do người dùng cung cấp và tài khoản/quota tạo video đám mây thực tế. |
| **Build bộ cài Windows `.exe` / macOS `.dmg`** | `BLOCKED_IN_LINUX_VM` | `packaging/HanaMedia.spec` đã cập nhật `hiddenimports` cho `runner.editor.*` & `runner.skillcenter.v3.*`; bản build Windows/macOS được tạo qua GitHub Actions workflow `.github/workflows/windows-app.yml` khi người dùng cho phép push/release. |
