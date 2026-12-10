# FFmpeg Render Engine & 4-Layer Quality Control (`render.py` & `qc.py`)

## 1. FFmpeg Render Engine (`runner/editor/render.py`)
- **Độ phân giải**: `720p`, `1080p`, `2K`, `4K`. Khi độ phân giải xuất cao hơn nguồn gốc, hệ thống ghi nhận rõ `upscaled=True` kèm cảnh báo trung thực — **không bao giờ quảng cáo video upscale là 4K gốc**.
- **Tỷ lệ khung hình**: `16:9`, `9:16`, `1:1`, `21:9` (tự động `scale` + `pad` giữ đúng tỷ lệ gốc, luôn chẵn pixel cho `yuv420p`).
- **Codec**: `H.264` (`libx264` hoặc HW encoder đã dò thấy trên máy thực tế: NVENC/QSV/AMF/VideoToolbox/VAAPI), `H.265` (`libx265` / HW HEVC), âm thanh `AAC 192k 48kHz`.
- **An toàn vận hành**:
  - Chạy trong luồng nền (`start_background_render`), báo tiến độ thực tế, hỗ trợ hủy (`cancel_render_job`), ghi vào file tạm `.rendering` rồi đổi tên nguyên tử, tự xóa thư mục tạm sau khi xong hoặc lỗi.
  - **Chặn ghi đè file nguồn**: từ chối render nếu `output_path` trùng bất kỳ file nguồn nào trên timeline.
  - **Không chạy lệnh shell tùy ý do AI sinh ra**: chỉ gọi FFmpeg bằng mảng `argv` cố định đã xác thực (`shell=False`).

## 2. Kiểm soát chất lượng 4 lớp (`runner/editor/qc.py`)
Sau khi render, hệ thống chạy tự động `run_video_qc()` trên file xuất thực tế:
1. **Export QC**: kiểm tra file tồn tại, kích thước > 0, đọc được bằng FFprobe, thời lượng hợp lệ, đủ video stream & audio stream, khớp độ phân giải/tỷ lệ.
2. **Visual QC**: chạy bộ lọc FFmpeg thật `blackdetect` (đoạn đen), `freezedetect` (khung hình đóng băng), kiểm tra timeline gaps và duplicate clips.
3. **Narrative QC**: kiểm tra số cảnh hiện diện, thứ tự chương và phát hiện `MISSING ASSET`.
4. **Audio QC**: chạy `volumedetect`, `ebur128` (LUFS & True Peak clipping), `silencedetect` và sai số đồng bộ A/V (`av_sync_error_sec`).

> Nếu phát hiện bất kỳ lỗi **CRITICAL** nào (`EXPORT_CRITICAL`, `VISUAL_CRITICAL`, `NARRATIVE_CRITICAL`, `AUDIO_CRITICAL`), `passed=False`, `can_mark_completed=False` và dự án chuyển trạng thái `qc_failed` thay vì tự đánh dấu hoàn thành.
