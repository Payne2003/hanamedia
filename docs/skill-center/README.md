# AI Skill Center — tổng quan

Menu **AI Skill Center** (thanh bên trái) quản lý kỹ năng (Skill) cho Claude Code và Codex trên máy bạn, phân công 9 agent, theo dõi tiến độ dự án, lưu **sườn kịch bản** và **duyệt kịch bản** trước khi vào Studio.

| Vai trò | Ai | Tài liệu |
|---|---|---|
| Content | tài khoản bản quyền vai trò *user* | [content.md](content.md) |
| Edit (Biên tập) | vai trò *manager* | [edit.md](edit.md) |
| Dev | vai trò *admin* | [dev.md](dev.md) |
| Super Admin | máy chủ sở hữu (giữ khóa ký gốc) | [super-admin.md](super-admin.md) |

Tài khoản hết hạn / chưa kích hoạt = **Viewer** (chỉ xem). Quyền được kiểm tập trung ở **backend** (`runner/authz.py` + `app.py`) cho mọi thao tác `/api/skills/*` và `/api/claude/*`; giao diện chỉ khóa nút cho dễ nhìn.

## Vòng đời một kỹ năng

```
Nháp (Draft) → Đang kiểm thử (Testing) → Đã duyệt (Approved) → Đang dùng (Published) → Đồng bộ
                     ↘ Bị loại (Rejected)                      ↘ Tắt (Disabled) / Khôi phục phiên bản cũ
```

- Bản đang dùng nằm ở `workflows/<workflow>/skills/<tên>/` (`SKILL.md` + `skill.json`). Bản nháp nằm riêng ở `skillcenter/staging/` — **không bao giờ sửa thẳng bản đang dùng**.
- Duyệt cần một lần **kiểm thử đạt trên đúng nội dung hiện tại**; sửa sau khi kiểm thử phải kiểm thử lại.
- Phát hành có khóa đồng thời (`RLock`) và kiểm tra cả `base_sha` lẫn `base_version` của `skill.json`: nếu bản đang dùng hoặc manifest đã thay đổi kể từ lúc tạo nháp, phát hành bị từ chối để tránh ghi đè. Nhập ZIP kiểm tra cả đường dẫn (chống ZIP Slip, NUL byte, symlink) lẫn tổng dung lượng giải nén thực (chống ZIP Bomb).
- Workflow Builder tự động chuyển các việc `Pending` sang `Blocked` khi việc phụ thuộc chuyển sang `Failed`, `Cancelled` hoặc `Blocked`.
- Đồng bộ chép sang `.claude/skills`, `.agents/skills` (trong thư mục HanaMedia) và `~/.codex/skills`. Bản ở đó mà người dùng **đã sửa tay** (hoặc có sẵn từ trước, khác bản nguồn) **không bị ghi đè** — hiện thành *xung đột* để Super Admin chọn: giữ bản sửa tay (ghim), dùng bản nguồn (có sao lưu), hoặc đưa bản sửa tay thành bản nháp.
- Kỹ năng cũ có trước Skill Center được chuyển vào sổ với trạng thái **Đang dùng, v1.0.0** (không bắt duyệt lại để workflow cũ chạy như trước).

## Kiểm thử: giả lập ≠ chạy thật

Nút **Kiểm thử** là kiểm tra **tĩnh / giả lập**: frontmatter (`name`, `description`), `skill.json`, cỡ file, không chứa thông tin xác thực, không có chỉ dẫn vượt CAPTCHA / OTP / giới hạn nền tảng / tự gửi lại tác vụ tốn phí, các test `must_contain` / `must_not_contain` của chính kỹ năng **và của bản đang dùng (hồi quy)**. Nó **không** chạy Claude Code / Codex và **không** tạo video. Kết quả chạy thật chỉ có khi bạn dùng kỹ năng trong workflow.

## Sườn kịch bản và Duyệt kịch bản

1. **Sườn kịch bản**: lưu sườn theo hồi (tên hồi, tỉ lệ thời lượng, sự kiện, luật, vai nhân vật) cho mỗi câu chuyện học được. Có phiên bản + khôi phục. Có thể dán đoạn chat / câu chuyện để **AI trích sườn** (Claude Code / Codex trên máy bạn; thông tin xác thực trong văn bản bị che trước khi gửi).
2. **Viết kịch bản theo sườn**: HanaMedia gọi Claude Code / Codex (chạy nền hoặc mở cửa sổ chat) với sườn + kỹ năng `story-outline-writer`. Kết quả `output/<dự án>/hanamedia_<dự án>.json` được kiểm tra đủ hồi / tỉ lệ / thời lượng rồi **dừng ở Duyệt kịch bản**.
3. **Duyệt kịch bản**: sửa từng cảnh (tiêu đề, số giây, diễn biến, lời thoại, prompt), xóa / đổi chỗ cảnh, nhờ Agent viết lại **một** cảnh hoặc **sửa cả kịch bản theo yêu cầu** (Claude Code / Codex qua CLI; có bảng tóm tắt các hồi do tool tính), xem khác biệt giữa các phiên bản, khôi phục, rồi **Duyệt**. Bản Agent gốc (v0) luôn giữ nguyên. Chỉ bản đã duyệt mới vào Studio; sửa sau khi duyệt phải duyệt lại.

## Tác vụ tốn phí (tạo video)

Workflow Builder không bao giờ tự gửi hay tự gửi lại tác vụ tạo video. Agent Rendering chỉ **xếp hàng**; bạn tự bấm gửi trên Studio. Việc tốn phí bị lỗi chỉ được thử lại sau khi bạn **xác minh trên nền tảng là không có video** và **xác nhận chi phí**.

## Không có trong Skill Center

Skill Center không đóng gói tự động đăng nhập, đọc mã OTP, xoay vòng tài khoản hay tự gửi tác vụ trên nền tảng video thành kỹ năng / agent, và không vượt CAPTCHA, giới hạn nền tảng hay cơ chế xác minh tài khoản.
