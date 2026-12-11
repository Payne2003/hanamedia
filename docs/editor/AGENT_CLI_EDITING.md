# Giao việc dựng video cho Agent CLI (Claude Code & Codex)

AI Video Editor tích hợp trực tiếp **Claude Code** và **Codex CLI** qua kiến trúc adapter có thể thay thế (`runner/editor/ai_adapters.py`).

## Luồng làm việc
1. Mở trang **AI Video Editor** → nhập thư mục/file tài nguyên hoặc kéo thả clip xuống timeline.
2. Trong khung **Trò chuyện AI** bên trái, chọn agent (**Claude Code** hoặc **Codex CLI**). Nếu CLI chưa cài hoặc chưa đăng nhập, khung trạng thái sẽ hiển thị hướng dẫn cài đặt/đăng nhập cụ thể.
3. Gõ yêu cầu bằng tiếng Việt, ví dụ:
   - *“Dựng short 9:16, bỏ khoảng lặng đầu, thêm tiêu đề ở giây 1 và giảm nhạc nền dưới giọng.”*
4. Theo dõi tiến độ từng bước (có nút **Dừng** nếu muốn hủy giữa chừng). AI đọc thư viện, timeline và ghi chú hiện tại, rồi thực thi chuỗi lệnh trên một **Bản nháp có phiên bản** (không đụng timeline chính).
5. Xem trực tiếp bản nháp trên màn hình xem trước và timeline, bấm vào các mốc **highlight** AI báo để nhảy nhanh tới timecode, thêm **Ghi chú có timecode** hoặc nhắn yêu cầu sửa tiếp.
6. Bấm **Duyệt & Áp dụng** để đưa bản nháp vào timeline chính (nếu timeline chính đã thay đổi từ lúc AI bắt đầu, hệ thống cảnh báo xung đột trước khi ghi đè), hoặc bấm **Bỏ bản nháp**.

## Bảo mật & Bộ lệnh dùng chung (`runner/editor/commands.py`)
- CLI chạy ở chế độ chỉ đọc qua `stdin` (`claude -p --output-format text`, `codex exec --sandbox read-only -`).
- Hệ thống **không bao giờ** chạy shell command tùy ý do agent sinh ra; mọi lệnh AI trả về bắt buộc nằm trong `COMMAND_SPECS` (dùng chung với thao tác chuột/phím của giao diện) và được kiểm tra ID, thời gian, giới hạn nguồn và trạng thái khóa track.

## API liên quan
- `POST /api/editor/agent-chat` `{project_id, agent: "claude"|"codex", message}`
- `GET /api/editor/agent/<project_id>` — trạng thái, tiến độ, bước thực hiện, `draft_id`
- `POST /api/editor/agent-stop` `{project_id}`
- `POST /api/editor/draft-select` · `draft-approve` (có kiểm tra `base_version`) · `draft-discard`
- `POST /api/editor/command` `{project_id, type, params, draft_id?}`
