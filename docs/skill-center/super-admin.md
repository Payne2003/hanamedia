# AI Skill Center — Super Admin (máy chủ sở hữu)

Có mọi quyền. Các quyền **chỉ Super Admin** (không cấp được cho vai trò khác, kể cả khi sửa ma trận): duyệt, phát hành, khôi phục phiên bản, xử lý xung đột đồng bộ, cài / đăng nhập engine, sửa phân quyền.

## Chuẩn bị máy
**Cài đặt & Đồng bộ** › **Kiểm tra lại (gồm đăng nhập)**. Cần Python + FFmpeg (bắt buộc), Node.js + Git (để cài / dùng Codex), Claude Code và/hoặc Codex. Nút **Cài** / **Đăng nhập** mở cửa sổ cài đặt hoặc đăng nhập chính thức để bạn tự làm; HanaMedia dùng phiên đăng nhập của chính CLI, **không lưu API key, mật khẩu hay mã xác minh**.

## Duyệt và phát hành kỹ năng
1. Bản nháp phải **Kiểm thử đạt** trên đúng nội dung hiện tại (nút Duyệt chỉ mở khi đang ở «Đang kiểm thử»).
2. **Duyệt** → **Phát hành + đồng bộ**. Phiên bản tăng (minor cho nhập / sửa tay, patch cho luật học từ lỗi), changelog được ghi, bản cũ được chụp lại.
3. Nếu bản đang dùng bị đổi sau khi tạo nháp, phát hành bị từ chối: tạo nháp mới từ bản hiện tại.

## Khôi phục
**Lịch sử phiên bản** › chọn kỹ năng › **Khôi phục**: tạo phiên bản mới với nội dung cũ rồi đồng bộ lại. Tắt tạm một kỹ năng: **Thư viện Skill** › **Tắt kỹ năng** (gỡ các bản sao do tool tạo ở lần đồng bộ sau).

## Xung đột đồng bộ
Bản ở `.claude/skills`, `.agents/skills` hoặc `~/.codex/skills` khác với lần tool chép (người dùng sửa tay), hoặc có sẵn từ trước mà khác bản nguồn → tool **không ghi đè**. Chọn:
- **Giữ bản sửa tay** (ghim — các lần đồng bộ sau bỏ qua chỗ này; bỏ ghim được),
- **Dùng bản nguồn** (bản sửa tay được sao lưu vào `skillcenter/backups/`),
- **Đưa bản sửa tay thành bản nháp** để kiểm thử / phát hành chính thức.

## Phân quyền và cài đặt
- **Phân quyền**: ma trận vai trò × quyền, lưu ở `skillcenter/permissions.json`.
- **Gán vai trò cho từng người**: mục **Bản quyền** → sửa / thêm tài khoản → **Vai trò AI Skill Center** (Dev, Edit, Content, Chỉ xem) → *Lưu*. Vai trò được ghi vào key (quyền `skill_dev` / `skill_editor` / `skill_content` / `skill_viewer`); máy khách nhận trong khoảng 5 phút (đang dùng app cũng nhận, trang tự tải lại) hoặc khi mở lại app. Để «Theo role bản quyền» thì: Admin → Dev, Manager → Edit; khách hàng (User, Viewer) mặc định **Chỉ xem**; chọn vai trò nào trong key thì dùng đúng vai trò đó (riêng key khách cấp trước bản 1.1.348 gắn Content vẫn là Chỉ xem). Không có vai trò Super Admin để cấp: duyệt / phát hành / khôi phục kỹ năng luôn chỉ máy Super Admin. Đại lý chỉ cấp được vai trò mà key của chính họ có.
- **Cho ai cài / đăng nhập Claude Code, Codex**: mục **Bản quyền** → sửa tài khoản → tick **Cài / đăng nhập Claude Code, Codex (AI Skill Center)** → *Lưu* (key mới). Cấp riêng cho đúng tài khoản đó, không phụ thuộc vai trò (khách Chỉ xem vẫn dùng được). Trên máy Super Admin, dòng này trong tab **Phân quyền** cũng tick được cho từng vai trò.
- **Tổng quan Engine** › «Bắt buộc duyệt MỌI kịch bản»: bật thì mọi kết quả `.json` phải qua Duyệt kịch bản mới vào Studio (mặc định chỉ kịch bản đã mở bản duyệt, ví dụ viết theo sườn).

## Nhật ký
**Nhật ký chạy**: tác vụ Agent (prompt, log đã che thông tin xác thực, kết quả), lần chạy workflow và **sổ thao tác** (ai duyệt / phát hành / khôi phục / đồng bộ / đổi quyền, lúc nào).
