# AI Skill Center — vai trò Edit (Biên tập)

Gồm mọi quyền của [Content](content.md), thêm:

- **Workflow Builder**: tạo kế hoạch dự án theo phân công agent (mỗi Scene ID một việc cho các bước theo cảnh), chuyển trạng thái `Chờ → Sẵn sàng → Đang chạy → Chờ duyệt → Đã duyệt → Hoàn thành` (+ Lỗi / Bị chặn / Đã hủy), hủy dự án.
- **Việc tốn phí** (Rendering / tạo video):
  1. Không chạy được từ Workflow Builder. Bạn gửi trên Studio rồi bấm **Đánh dấu đã gửi**.
  2. Kiểm tra trên nền tảng rồi bấm **Xác minh: có video** hoặc **Xác minh: không có video**.
  3. Chỉ khi đã xác minh *không có video*, nút **Thử lại (tốn phí)** mới dùng được và luôn hỏi xác nhận chi phí. Không bao giờ tự thử lại.
- **Nhật ký chạy**: xem tác vụ Agent và log (đã che thông tin xác thực).

Không nhập / sửa / kiểm thử / duyệt / phát hành / đồng bộ kỹ năng (việc của Dev và Super Admin).
