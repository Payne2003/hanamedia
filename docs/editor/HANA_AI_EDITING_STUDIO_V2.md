# HANA AI EDITING STUDIO V2.0 — Multi-Agent Visual CapCut Editing System

## 1. Tổng quan kiến trúc

**HANA AI EDITING STUDIO V2.0** được tích hợp trực tiếp vào phân hệ **AI Video Editor** của HanaMedia (`hanaqt/pages/editor.py` + `hanaqt/pages/editor_studio_v2.py` + `hanaqt/cursor_overlay.py` + `runner/editor/studio_v2/`), giữ nguyên 100% trình dựng **Local FFmpeg Editor** ở tab song song và không ảnh hưởng tới bất kỳ chức năng hiện có nào (Studio, Muse, Veo/Flow, Reference Studio, Skill Center V3, Voice, Proxy Store).

```
PySide6 Desktop UI (EditorPage → StudioV2Workspace + VirtualCursorOverlay)
        │  HTTP loopback (127.0.0.1, Origin + X-Runner-Key, runner/authz.py RBAC)
        ▼
AppServer (/api/editor/v2/*) ──► EditingStudioV2Service
        ├── MasterOrchestrator (20 Agents A01–A20, DAG + Deadlock + Conflict + 1/3/5/10/20 workers)
        ├── Visual Computer Use Engine (15 Components, 16 Actions, 12-Step Verified Pipeline)
        ├── StyleLearningEngine (FFmpeg + PIL real measurements vs inferred rules, v1.x feedback)
        ├── Frame-Accurate Timeline Planner (fractions.Fraction ticks, 18-field EDL, 9 invariants)
        ├── PersistentSkillLibraryV2 (10 CapCut Skills, 30 Capabilities, Candidate→Test→Approve→Rollback)
        ├── ProviderAdapterRegistry (KeyVault + CLI + Local Vision + Deterministic Local fallback)
        ├── Quality Control (A19 16-criteria inspector + A20 Final Reviewer + bounded repair loop)
        └── StudioV2MemoryStore (SQLite WAL, checkpoints, backups, 20 chats, metrics, audit logs)
```

## 2. Danh sách 20 AI Agents chuyên môn hóa (`A01`–`A20`)

| ID | Tên Agent | Nhóm | Chế độ chạy | Vai trò cốt lõi |
|---|---|---|---|---|
| `A01` | Master Director | `planning` | Planning | Khóa mục tiêu dự án, kiểm kê đầu vào, khởi phát DAG |
| `A02` | Reference Video Analyzer | `video_analysis` | Parallel Analysis | Đo shot cuts, màu sắc & âm lượng thực tế từ video mẫu |
| `A03` | Style Learning Agent | `planning` | Parallel Analysis | Tạo/tải Style Profile JSON v1.x (không sao chép tài sản bản quyền) |
| `A04` | Script Analyzer | `planning` | Parallel Analysis | Tách cảnh kịch bản (TXT/MD/JSON/DOCX/Clipboard) |
| `A05` | Footage Analyzer | `video_analysis` | Parallel Analysis | Quét kho video/ảnh, phát hiện file hỏng & clip lặp |
| `A06` | Scene Selection Agent | `planning` | Planning | Khớp ngữ nghĩa clip nguồn với kịch bản & lời thoại |
| `A07` | Timeline Architect | `planning` | Planning | Lập EDL 18 trường chính xác từng frame (`Fraction`), kiểm 9 bất biến |
| `A08` | Pacing Editor | `planning` | Planning | Tinh chỉnh nhịp cắt theo Style Profile & thời lượng khóa |
| `A09` | Cutting Editor | `desktop_control` | Sequential Desktop | Nhập media, kéo clip, cắt/tách/trim trên CapCut |
| `A10` | Camera Motion Editor | `desktop_control` | Sequential Desktop | Crop, scale, position, rotation đúng 9:16/16:9/1:1/21:9 |
| `A11` | Keyframe Editor | `desktop_control` | Sequential Desktop | Áp dụng keyframe tinh tế đúng biên độ Style Profile |
| `A12` | Transition Editor | `desktop_control` | Sequential Desktop | Chèn chuyển cảnh tiết chế (ưu tiên hard cut sạch) |
| `A13` | Voice Synchronization Editor | `video_analysis` | Parallel Analysis | Phân tích & đối chiếu lời thoại có sẵn (không ép TTS, không cắt giữa từ) |
| `A14` | Music Editor | `video_analysis` | Parallel Analysis | Đo BPM/beat/RMS/loudness nhạc nền cục bộ & quy tắc ducking |
| `A15` | Sound Designer | `desktop_control` | Sequential Desktop | Bố trí SFX hợp lệ, fade in/out, kiểm soát -14 LUFS |
| `A16` | Subtitle Editor | `desktop_control` | Sequential Desktop | Đồng bộ phụ đề từ SRT/VTT sẵn có hoặc transcript |
| `A17` | Visual Effects Editor | `desktop_control` | Sequential Desktop | Áp dụng hiệu ứng hỗ trợ (chặn tuyệt đối nút CapCut Pro trả phí) |
| `A18` | Color Grading Editor | `desktop_control` | Sequential Desktop | Cân chỉnh phơi sáng/tương phản đồng nhất theo Style Profile |
| `A19` | Quality Inspector | `verification` | Verification | Kiểm định 16 tiêu chí QC + Style Similarity + tạo repair tasks |
| `A20` | Final Reviewer | `verification` | Verification | Thẩm định sau sửa lỗi (giới hạn vòng sửa), ký duyệt nội bộ |

## 3. Hệ thống An toàn, Computer Use & 20 Con trỏ AI

- **12 bước thực thi bắt buộc:** `OBSERVE → UNDERSTAND → PLAN → VALIDATE → ACQUIRE_MOUSE_LOCK → REVALIDATE_SCREEN → EXECUTE → WAIT_FOR_UI → SCREENSHOT → VERIFY → RECOVER_OR_CONTINUE → RELEASE_MOUSE_LOCK`.
- **MouseOwnershipManager:** Chỉ 1 Agent duy nhất sở hữu chuột/phím vật lý tại một thời điểm; tự phát hiện người dùng di chuyển chuột vượt ngưỡng (`takeover_threshold_px`) để tạm dừng tự động hóa ngay lập tức.
- **EmergencyStopController (`Ctrl+Alt+Shift+Esc` hoặc nút đỏ trên Control Bar):** Lập tức nhả mọi nút chuột và phím đang giữ, từ chối mọi input mới cho đến khi người dùng reset tường minh.
- **ActionValidator:** Chặn tọa độ ngoài cửa sổ CapCut/hộp thoại hệ thống hợp lệ, từ chối screenshot revision cũ, chặn lệnh shell (`cmd.exe`, `powershell`, `rm -rf`) và chặn mua tài sản CapCut Pro hoặc upload/publish tự động.
- **VirtualCursorOverlay (`hanaqt/cursor_overlay.py`):** Cửa sổ trong suốt click-through, không chiếm focus, bật `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)` trên Windows để ảnh chụp gửi AI không bao giờ dính đồ họa con trỏ ảo; tuyệt đối không tạo chuyển động giả khi Agent đang rảnh.

## 4. Cài đặt & Cấu hình

### Cài đặt cốt lõi (mặc định)
```bash
python -m pip install -r requirements.txt
```

### Cài đặt tùy chọn cho Windows CapCut Visual Desktop Automation
```bash
python -m pip install -r requirements-computer-use.txt
```

### Khởi chạy
```bash
python desktop.py
```
Mở tab **AI Video Editor** → **HANA AI EDITING STUDIO V2.0 (20 Agents)**.

## 5. Giới hạn & Khôi phục (Recovery / Rollback)

- **Kiểm thử CapCut Desktop thực tế:** Môi trường CI/VM Linux không có Windows Desktop hay CapCut Desktop; toàn bộ tác vụ điều khiển giao diện CapCut thực tế được đánh dấu trung thực là **`BLOCKED — REAL DESKTOP TEST REQUIRED`** và cần chạy xác minh trên máy Windows 10/11 đã cài CapCut Desktop.
- **Khôi phục sự cố (Crash / Checkpoint Recovery):** Mọi dự án lưu tự động vào `editor_v2/studio_v2.sqlite3` (WAL mode). Sử dụng nút **Save Checkpoint** / API `/api/editor/v2/restore-checkpoint` hoặc `/api/editor/v2/backup` để khôi phục trạng thái trước đó.
- **Rollback kỹ năng & phiên bản mã nguồn:**
  - Rollback Skill: `/api/editor/v2/rollback-skill` đưa skill về phiên bản hoạt động liền trước.
  - Rollback mã nguồn Git: `git checkout main` (hoặc `git revert <commit>`).
