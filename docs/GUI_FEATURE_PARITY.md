# Ma trận tương đương tính năng Web → Qt (M0)

Bảng này theo dõi tiến độ port từng tính năng. **Qt chỉ được đặt làm mặc định khi mọi dòng P0 và P1 đều ở trạng thái "Đạt"**, và bản web vẫn còn dùng được qua cờ `--web`.

Mức ưu tiên:
- **P0:** luồng chính hằng ngày.
- **P1:** có dùng nhưng nằm sau feature flag hoặc ít dùng.
- **P2:** tiện ích.

Trạng thái: `Chưa port` → `Đang làm` → `Đạt (giả lập)` → `Đạt (thực tế)`.
- "Giả lập" là kiểm bằng backend thật chạy trên dữ liệu tạm, không gọi AI/Muse.
- "Thực tế" là đã chạy với AI Engine hoặc nền tảng tạo video thật. Chỉ ghi khi người dùng tự kiểm.

| # | Tính năng | Nguồn web | API chính | Ưu tiên | Milestone | Tiêu chí chấp nhận | Trạng thái |
|---|---|---|---|---|---|---|---|
| 1 | Khung app: menu trái, chuyển view, banner bản quyền/cập nhật, theme sáng/tối | `index.html:16-42`, `app.js:405` | `GET /api/state` | P0 | M1 | Đủ các mục menu đang hiện (xem Inventory §3). Không hiện các mục đã bỏ. Banner đổi theo `license`/`update`. Theme theo `state.theme`. | Chưa port |
| 2 | ApiClient + vòng đời backend | `app.js:37-40,149` | mọi route | P0 | M1 | Gửi đủ Host/Origin/X-Runner-Key. Tự lấy lại key một lần khi gặp 403. Không ghi key ra đĩa. Tắt app thì dừng server. | Chưa port |
| 3 | Studio Muse: nhập prompt, hàng chờ job, chọn hàng loạt, chạy/dừng | `studioView` `index.html:43`, `app.js` | `/api/jobs*`, `/api/start`, `/api/retry` | P0 | M2 | Tạo/sửa/xóa job. Danh sách cập nhật mỗi 2 s. Nút chạy không tự gửi lại khi lỗi. | Chưa port |
| 4 | Chi tiết job + xem video/ảnh | `jobView` `index.html:340` | `/api/job/<id>`, `/api/video/*`, `/api/image/*` | P0 | M2 | Phát được mp4 bằng QtMultimedia. Tải xuống đúng tên file. | Chưa port |
| 5 | Tài khoản Muse | `accountsButton` `index.html:26` | `/api/accounts*`, `/api/login` | P0 | M2 | Liệt kê, thêm, xóa, kiểm tra tài khoản. **Không** tự đăng nhập, không xử lý OTP. Chỉ mở trình duyệt như bản web. | Chưa port |
| 6 | Thư viện Video & Ảnh | `mediaView` `index.html:365` | `/api/media*`, `/api/library*` | P0 | M2 | Lọc, xem, upload, xóa hàng loạt (có hộp xác nhận), mở thư mục. | Chưa port |
| 7 | Cài đặt | `settingsView` `index.html:468` | `/api/settings*`, `/api/content/*-settings` | P0 | M2 | Đọc và lưu đúng các trường. Ô API key là kiểu mật khẩu và **không bao giờ hiện lại key**. | Chưa port |
| 8 | Bản quyền (máy khách + sổ Super Admin, vai trò Skill Center) | `licenseView` `index.html:382-447` | `/api/license*` | P0 | M2 | Kích hoạt / hủy key. Super Admin: tạo, gia hạn, khóa, xóa tài khoản (có xác nhận), publish. Chọn vai trò Skill Center như bản web. | Chưa port |
| 9 | Không gian Agent: ô Yêu cầu, log, thanh %, tóm tắt kịch bản, cài đặt workflow | `agentsView` `index.html:242-327`, `app.js` `renderAgents` | `/api/workflows/*`, `/api/claude/*`, `/api/skills/script-summary` | P0 | M3 | Đúng bố cục của PR #171. Chỉ chủ máy mới thấy phần cài đặt. % lấy từ `board focus percent`. | Chưa port |
| 10 | AI Skill Center, đủ 12 tab | `skill-center.js:6-9` | `/api/skills/<action>` | P0 | M3 | Mỗi tab gọi đúng action. Nút bị ẩn hoặc vô hiệu theo `NEEDS` + vai trò, **nhưng backend vẫn là nơi quyết định**. Không tự phát hành skill. Không ghi đè skill người dùng khi chưa duyệt. | Chưa port |
| 11 | Duyệt kịch bản / Sườn kịch bản (diff, sửa, phê duyệt) | tab reviews/outlines | `/api/skills/review*`, `outline*` | P0 | M3 | Diff hiển thị đúng. Lưu ra phiên bản mới, không ghi đè. | Chưa port |
| 12 | Veo 3 (vào từ Studio) | `veoView` `index.html:96`, `app.js:414` | `/api/veo*` | P1 | M2 | Hàng chờ Veo hiển thị đúng. Không tự retry thao tác tốn credit. | Chưa port |
| 13 | Thoại phim (narration) | `app.js:1113`, `features.narration` | `/api/narration/*` | P1 | M4 | Ẩn khi feature tắt. | Chưa port |
| 14 | AI Voice | `voiceView` `index.html:162` | `/api/voice/*` | P1 | M4 | Ẩn khi `features.ai_voice` tắt. Kiểm tra chủ sở hữu mỗi 60 s. | Chưa port |
| 15 | Hỗ trợ / chat + SĐT hỗ trợ | `supportPanel` `index.html:737` | `/api/support*` | P1 | M4 | Gửi và nhận tin, sao chép SĐT. | Chưa port |
| 16 | Cập nhật app | `updateBanner` | `/api/update*` | P1 | M4 | Kiểm tra, cài đặt, hiện tiến độ. | Chưa port |
| 17 | Đóng gói Windows/macOS, cờ `--web` để quay lại bản cũ | `desktop.py`, `.github/workflows/windows-app.yml` | — | P0 | M5 | Bản build chạy được trên cả hai OS. `--web` mở lại pywebview. Dữ liệu cũ đọc được. | Chưa port |

**Không port** (đã bỏ hoặc là code chết): Content Studio, Short Veo hàng loạt, Wildlife · Sản xuất phim (view riêng), Cộng đồng, mô phỏng 3D (`hq3d.js`), placeholder `data-coming` "Chọn nhanh…", và lời gọi `/api/chatgpt-api/settings` (backend không có route này).

## Baseline kiểm thử (M0)

Chạy trên `cb60f1c`, môi trường Linux của phiên làm việc. Đây là test đơn vị/tích hợp **giả lập**: không gọi AI/Muse thật.

- Lệnh: `python3 -m unittest discover -s tests -p "test_*.py"`
- Kết quả: **Ran 610 tests, OK (skipped=12)**, 216 s.
- Mốc này dùng để so sánh: mỗi milestone Qt phải giữ nguyên kết quả này (không test nào bị skip thêm hoặc bị xóa).
