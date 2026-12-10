# Edit Decision List (EDL) & 5 Editing Modes (`runner/editor/edl.py`)

## 1. Cấu trúc 17 trường bắt buộc của mỗi quyết định dựng
Trước khi render, AI Video Editing Agent luôn tạo một **Edit Decision List (EDL)** đầy đủ, minh bạch và chỉnh sửa được. Mỗi mục EDL gồm đủ 17 trường:
1. `scene_id` · 2. `source_video` · 3. `source_in` · 4. `source_out` · 5. `timeline_in` · 6. `timeline_out` · 7. `voiceover_file` · 8. `voiceover_in` · 9. `voiceover_out` · 10. `music_track` · 11. `music_in` · 12. `music_out` · 13. `transition` · 14. `audio_gain` · 15. `ducking` · 16. `reason_for_selection` · 17. `confidence_score`.

## 2. Năm chế độ dựng (`EDITING_MODES`)
1. **`strict_script`**: giữ nguyên thứ tự cảnh và timeline đã khóa.
2. **`voice_driven`**: điểm cắt theo đúng nội dung và thời lượng lời thoại.
3. **`music_driven`**: bám lưới beat phát hiện từ `MusicAnalysisService` (dịch tối đa ±0.45s).
4. **`hybrid`**: ưu tiên nội dung lời thoại, căn nhẹ theo beat (±0.22s) và cảm xúc.
5. **`documentary`** *(mặc định)*: ưu tiên độ chính xác nội dung, continuity, nhịp kể chuyện; mặc định dùng **Hard Cut** (chỉ dùng `cross_dissolve_0.3s` khi người dùng bật `allow_transitions=True`).

## 3. Trọng số Smart Video Matching (`runner/editor/matching.py`)
| Yếu tố | Trọng số mặc định (tùy chỉnh được) |
|---|---|
| Semantic Relevance | 40% |
| Narrative Continuity | 20% |
| Character Consistency | 15% |
| Visual Quality | 10% |
| Duration Compatibility | 10% |
| Music Compatibility | 5% |

- Tránh lặp lại clip đã dùng (`reuse_penalty`) và clip trùng perceptual hash (`duplicate_penalty`).
- Nếu không tìm được clip phù hợp, đánh dấu **`MISSING ASSET`** và **không bao giờ tự chi tiêu quota tạo video mới**.
