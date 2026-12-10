# Voice Analysis & Script–Voice Alignment (`voice_analysis.py` & `alignment.py`)

## 1. Phân tích lời thoại (`VoiceAnalysisService`)
- Hỗ trợ các định dạng: `WAV`, `MP3`, `M4A`, `FLAC`, `AAC`, `OGG` (một file thoại đầy đủ, nhiều file theo chương/cảnh hoặc không đánh số).
- **Xử lý âm học cục bộ bằng FFmpeg** (luôn hoạt động không cần cloud):
  - `silencedetect` → tách đoạn lời nói (`speech_segments`) và khoảng lặng (`silence_segments`).
  - `volumedetect` & `ebur128` → đo độ lớn tích hợp (LUFS), peak (dB), phát hiện clipping và ước lượng noise/chất lượng âm thanh.
- **Nhận diện lời nói (Transcript & Timestamps)**:
  1. Ưu tiên đọc sidecar `.srt` / `.vtt` / `.txt` đi kèm nếu có.
  2. Tự động dùng `faster-whisper` hoặc `openai-whisper` cục bộ (chọn CPU/GPU) nếu môi trường đã cài đặt.
  3. Nếu máy chưa cài ASR cục bộ và không có sidecar, trả về trạng thái `asr_backend="unavailable"` trung thực — **không bao giờ bịa lời thoại**.
- **Cache SHA-256**: lưu kết quả theo fingerprint file (`size + mtime + 32KB đầu`); file không đổi sẽ nạp tức thì từ cache (`cached=True`).
- **Bảo toàn giọng đọc**: không bao giờ cắt mất từ, không tự ý tăng/giảm tốc độ lời thoại.

## 2. Đối chiếu Kịch bản ↔ Lời thoại (`align_script_and_voice`)
- Chuẩn hóa văn bản tiếng Việt/Anh, kết hợp: **Exact Matching + Fuzzy SequenceMatcher + Token Jaccard + Monotonic Order + Scene Hint**.
- Hỗ trợ 4 chế độ rõ ràng:
  - `transcript_semantic_alignment`: đối chiếu từng cảnh với đoạn transcript có timestamp; phát hiện câu thiếu (`missing_lines`), đoạn thừa (`extra_segments`), sai thứ tự (`out_of_order`) và đánh dấu cảnh có độ tin cậy `< 0.55` vào danh sách `needs_confirmation`.
  - `per_scene_files`: khớp 1–1 khi số file thoại khớp số cảnh.
  - `acoustic_proportional_no_asr`: phân bổ tỷ lệ theo độ dài từ trên timeline âm học khi chưa có ASR (đánh dấu cần người dùng xác nhận).
  - `no_voiceover`: dự án không có lời thoại vẫn chạy sạch theo thời lượng kịch bản.
- Hỗ trợ `manual_overrides` để người dùng chỉnh sửa ánh xạ thủ công bất cứ lúc nào.
