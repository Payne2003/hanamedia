# Music Analysis Engine (`runner/editor/music_analysis.py`)

## 1. Phân tích tín hiệu nhạc nền cục bộ
`MusicAnalysisService` chỉ đọc file nhạc do người dùng cung cấp trong thư mục nhạc nền (**không bao giờ tự tải nhạc từ Internet**).

Quy trình phân tích thật bằng FFmpeg PCM 8kHz mono (hop 50ms) kết hợp `ebur128`:
- **Duration**: thời lượng chính xác theo số mẫu PCM.
- **Onset Detection & Rhythm Density**: tính energy flux dương vượt ngưỡng `mean + 1.15 * std`, lọc khoảng cách tối thiểu 250ms.
- **BPM & Beat Positions**: tự tương quan (autocorrelation) trên chuỗi onset flux trong dải 60–170 BPM để dựng lưới nhịp (`beat_positions`) phục vụ cắt cảnh theo nhịp trong chế độ `music_driven` và `hybrid`.
- **Energy, RMS, Loudness & Dynamic Range**: đo RMS trung bình/đỉnh, Integrated Loudness (LUFS) và Loudness Range (LRA).
- **Musical Sections & Silences**: tự xác định `intro`, `body`, `outro` và các đoạn lặng (`silent_sections`).

## 2. Phân loại Mood suy luận & Gợi ý theo chương
- 8 nhãn mood hỗ trợ: `Calm`, `Dramatic`, `Suspense`, `Emotional`, `Energetic`, `Epic`, `Documentary`, `Ambient`.
- Mọi kết quả đều gắn cờ `"mood_inferred": true` kèm ghi chú rõ ràng rằng nhãn mood là suy luận từ BPM, RMS và dải động — không phải thông số khách quan tuyệt đối.
- `recommend_for_chapter(..., has_dense_voiceover=True)` tự động ưu tiên track `speech_friendly` (`avg_rms < 0.16`, `bpm < 130`) và tránh chọn nhạc quá dồn dập cho đoạn lời thoại giàu thông tin.
