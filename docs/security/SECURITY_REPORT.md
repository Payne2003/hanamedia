# Security Report — Skill Engine V3.0 & AI Video Editor

## 1. Kết quả kiểm tra tĩnh (Static Security Gate)
- **Bandit (`-lll`, mức HIGH)** trên `runner/skillcenter/v3`, `runner/editor`, `hanaqt/pages/editor.py`, `hanaqt/pages/skills.py`, `runner/skillcenter/center.py`, `runner/authz.py`, `app.py`: **0 cảnh báo HIGH** (`PASS`).
- **Ruff (`F821,F822,F823`)**: **0 lỗi** (`PASS`).

## 2. Các lớp bảo mật được triển khai & kiểm thử

### A. Skill Engine V3.0 & GitHub Skill Update Engine
1. **Prompt Injection & Secret Scanner (`runner/skillcenter/v3/schema.py::scan_security`)**:
   - Quét cả nội dung skill nhập khẩu (`import_skill`) lẫn quy tắc đề xuất từ GitHub (`propose_upgrade`) để chặn câu lệnh ghi đè system prompt, thực thi shell/curl/eval và rò rỉ khóa bí mật (`sk-ant-...`, `AIza...`, `ghp_...`, private key thông qua `runner.skillcenter.security.find_secrets`).
2. **Không bao giờ thực thi script ngoài**:
   - Dữ liệu từ GitHub chỉ được đọc như dữ liệu tham khảo văn bản; không tải về và thực thi mã nguồn hay script nào từ repository bên thứ ba.
3. **Kiểm soát bản quyền (License Policy Gate)**:
   - Chặn nhập trực tiếp từ nguồn copyleft không tương thích (ví dụ `GPL-3.0`: `ai-boost/awesome-prompts` bị chặn `ok=False`, đã kiểm thử tự động).
   - Các nguồn `NONE` SPDX chỉ dùng tham khảo kiến trúc, không nhập trực tiếp nội dung.
4. **Phân quyền RBAC chặt chẽ ở Backend (`runner/skillcenter/center.py`)**:
   - Người dùng `viewer` / `dev` không thể bật/tắt, nâng cấp, duyệt đề xuất GitHub hay rollback Skill V3 (`v3-toggle`, `v3-upgrade`, `v3-update-all`, `v3-github-approve`, `v3-rollback` đều yêu cầu quyền `OWNER_ONLY` của Super Admin).

### B. AI Video Editor (`runner/editor/`)
1. **Không chạy lệnh shell do AI sinh ra**:
   - Toàn bộ lệnh FFmpeg gọi qua mảng `argv` cố định đã xác thực (`subprocess.Popen(..., shell=False)`), tham số codec/resolution/aspect được kiểm tra theo whitelist (`ALLOWED_VIDEO_CODECS`, `RESOLUTION_SHORT_SIDE`, `ASPECT_RATIOS`).
2. **Bảo vệ dữ liệu nguồn (Non-Destructive)**:
   - Chặn ghi đè nếu đường dẫn xuất trùng bất kỳ file video/audio nguồn nào trên timeline.
   - Ghi ra file tạm `.rendering` rồi đổi tên nguyên tử; tự dọn thư mục tạm khi hoàn tất, lỗi hoặc hủy.
3. **Bảo vệ chi phí & quyền riêng tư**:
   - Không tự gửi file thoại/video người dùng lên cloud AI khi chưa được phép.
   - Không tự tạo video/TTS/nhạc nền tốn quota khi thiếu tài nguyên (chỉ đánh dấu `MISSING ASSET`).
   - Toàn bộ route đột biến `POST /api/editor/*` được kiểm soát tập trung trong `runner/authz.py` (yêu cầu quyền bản quyền `create_jobs`).
