# Nối skill `video-style-remake` với HanaMedia

## Dùng ngay trong app HanaMedia Desktop (PySide6)
1. Mở mục **Viết kịch bản** → bấm **«Ghép theo Video Mẫu»** *(hoặc mở **Tạo video AI** → bấm **«Ghép theo mẫu»»)*.
2. Chọn đủ 5 đầu vào qua hộp thoại chọn file / thư mục:
   - Video mẫu (`.mp4`)
   - Thư mục dự án trong `HanaMedia\output\<dự án>` (có `hanamedia_*.json`)
   - Thư mục clip Studio (`.mp4`) *(trống = tự tìm trong dự án Hana; tự hiểu tên `Cảnh 01.mp4`, `Cảnh 01 (2).mp4`, `Scene_01.mp4`, `01_...mp4`, bỏ qua video đã ghép)*
   - Thư mục lời thoại (`.mp3/.wav`) *(tùy chọn)*
   - Thư mục nhạc nền *(tùy chọn — chỉ dùng nhạc có giấy phép thương mại)*
3. Bấm **«1. Tạo hana_job.json & Khớp clip»** → kiểm tra bảng khớp tên file clip → bấm **«Gọi Claude Code»** hoặc tiếp tục ghép trực tiếp:
4. Bấm **«2. Xuất ảnh xem trước»** → hệ thống vẽ chữ / nhãn / CTA nền trong suốt từ HTML bằng Playwright (`omit_background=True`), chồng bằng FFmpeg lên các khung hình theo nhịp `Style\<mẫu>\style_dna.json` và **DỪNG chờ duyệt** trong `Final\<dự án>\preview\`.
5. Xem ảnh preview xong → bấm **«3. Duyệt ảnh & Xuất Final (_v01.mp4)»** → ghép clip theo nhịp mẫu, chồng lớp chữ trong suốt, trộn thoại + nhạc nền (`loudnorm -14 LUFS`), xuất `Final\<dự án>\<tên>_v01.mp4` (**không ghi đè** bản cũ).

## Chạy bằng PowerShell (CLI độc lập)
```powershell
$env:PYTHONUTF8=1
python tools\video-style-remake\scripts\hana_edit_setup.py --sample "D:\Edit\Video Mẫu\mau.mp4" --hana "C:\Users\Admin\HanaMedia\output\<dự án>" --clips "<thư mục clip>" --voice "<thư mục thoại>" --music "<thư mục nhạc>"
python tools\video-style-remake\scripts\hana_assemble.py --job "D:\Edit\Kịch bản\<dự án>\hana_job.json" preview
# Xem ảnh trong D:\Edit\Final\<dự án>\preview\ xong mới chạy:
python tools\video-style-remake\scripts\hana_assemble.py --job "D:\Edit\Kịch bản\<dự án>\hana_job.json" approve
python tools\video-style-remake\scripts\hana_assemble.py --job "D:\Edit\Kịch bản\<dự án>\hana_job.json" render
```

## Quy tắc an toàn bắt buộc
- **CHỈ ĐỌC** `Video Mẫu`, `Soucre`, `HanaMedia\output`, thư mục clip, thoại, nhạc — không sửa/xóa nguồn.
- **KHÔNG** chép vào `HanaMedia\input\` (tránh HanaMedia tự xóa dự án cũ trong `input\`).
- Chỉ dùng nhạc có giấy phép thương mại.
