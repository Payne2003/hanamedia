# AI Skill Center — vai trò Content

Bạn làm được: xem mọi tab (kể cả Nhật ký chạy), **sửa sườn kịch bản**, **trích sườn / viết kịch bản bằng AI**, **sửa và duyệt kịch bản**, **báo lỗi video**. Không nhập / phát hành kỹ năng.

## Lưu sườn của một câu chuyện
1. AI Skill Center › **Sườn kịch bản** › **+ Sườn mới**.
2. Điền tên, thể loại, thời lượng mục tiêu, mở đầu, kết; mỗi hồi: tên, **tỉ lệ thời lượng (%)**, mục đích, sự kiện (mỗi dòng một). Tổng tỉ lệ nên ≈ 100% (để trống thì tool chia đều phần còn lại).
3. **Lưu sườn**. Mỗi lần lưu là một phiên bản; mở «Phiên bản» để khôi phục.

## Trích sườn từ đoạn chat với Codex / Claude
1. Dán đoạn chat (hoặc câu chuyện) vào ô **AI trích sườn**, hoặc ghi đường dẫn file trong `input/`.
2. Chọn engine, bấm **Trích sườn bằng AI**. Chạy nền: theo dõi ở **Nhật ký chạy**. Tick «cửa sổ trò chuyện» để chat tiếp với Agent.
3. Bản trích hiện ở «Bản trích chờ lưu» → **Xem & lưu** → sửa nếu cần → **Lưu vào thư viện**.

## Viết kịch bản mới theo sườn
1. Mở sườn → «Viết kịch bản mới theo sườn này»: chủ đề, nhân vật, thời lượng, ngôn ngữ, engine.
2. **Viết kịch bản theo sườn**. Xong (hoặc bấm **Lấy kết quả** ở Nhật ký nếu dùng cửa sổ chat), tool kiểm tra đủ hồi và mở **Duyệt kịch bản**.

## Duyệt kịch bản trước khi vào Studio
1. **Duyệt kịch bản** › chọn kết quả (hoặc bấm «Mở Duyệt kịch bản» trong danh sách kết quả ở Studio).
2. Sửa cảnh, ↑ ↓ đổi chỗ, Xóa; **Agent viết lại cảnh này** nếu cần (ghi chú ở ô Ghi chú).
3. **Lưu phiên bản mới** → xem **So với bản Agent** → **Duyệt → cho phép vào Studio**. Cảnh thiếu prompt / số giây chặn duyệt.
4. Quay lại Studio, bấm **→ Đưa vào Studio**. Kịch bản đang chờ duyệt không có nút này và không tự vào Studio.

## Yêu cầu sửa cả kịch bản bằng Claude Code / Codex
Trong **Duyệt kịch bản**, ô **Yêu cầu sửa kịch bản**: ghi yêu cầu (vd «hồi 2 ngắn lại còn 3 cảnh, thêm cảnh đối đầu ở hồi 3»), chọn engine, bấm **Gửi yêu cầu sửa**.
- HanaMedia gọi CLI trên máy bạn với phiên bản đang xem (+ sườn nếu kịch bản viết theo sườn). Agent ghi bản sửa và **lời trả lời** (đã sửa gì, tóm tắt từng hồi mới).
- Chạy nền: xong tool tự kiểm tra (mọi cảnh phải có prompt) và lưu thành **phiên bản mới**. Mở cửa sổ chat: Agent ghi xong, vào **Nhật ký chạy** bấm **Áp dụng bản sửa**.
- Lời trả lời hiện trong ô «Agent trả lời» và cạnh phiên bản. **Bảng tóm tắt các hồi** ở đầu trang (số cảnh, số giây, tỉ lệ; so với sườn nếu có, hồi thiếu / lệch >10 điểm tô đỏ) do **tool tự tính** từ các cảnh, không dựa vào lời Agent.
- Bản sửa vẫn ở trạng thái Chờ duyệt: xem **So với v…**, sửa thêm nếu cần rồi mới **Duyệt**.

## Báo lỗi video
**Trung tâm lỗi** › chọn kỹ năng gây lỗi, nguyên nhân, Scene ID, mô tả (và luật rút ra nếu biết) › **Tạo bản nháp sửa kỹ năng**. Dev / Super Admin kiểm thử và phát hành. Tool **không** tự gửi lại video.
