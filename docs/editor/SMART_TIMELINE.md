# Smart Trim & Multitrack Timeline Engine (`runner/editor/timeline.py` & `edl.py`)

## 1. Cấu trúc 7 Track chuẩn (`TRACK_DEFINITIONS`)
- **`V1`**: Main Video (cảnh chính).
- **`V2`**: B-roll (cảnh phụ bổ sung khi lời thoại dài hơn clip chính).
- **`V3`**: Overlay (tùy chọn).
- **`A1`**: Voiceover (lời thoại có sẵn).
- **`A2`**: Background Music (nhạc nền có sẵn).
- **`A3`**: Original Video Audio (tắt mặc định, có thể giữ/giảm/ambient).
- **`A4`**: Sound Effects (tùy chọn).

## 2. Smart Trim & Presets
Phân biệt rõ: `source_duration`, `selected_clip_duration`, `timeline_duration`, `voiceover_duration` và `target_project_duration`.
- **Muse Preset (`muse`)**: clip nguồn 10s → sử dụng 8.0s đầu theo mặc định.
- **Google Flow / Veo Preset (`flow_veo`)**: clip nguồn 8.0s.
- **Custom (`custom`)**: tùy chỉnh theo thời lượng thực tế đọc từ FFprobe.

### Xử lý chênh lệch thời lượng
- **Lời thoại dài hơn video**: (1) tự tìm clip B-roll liên quan từ kho nguồn, (2) chỉ điều chỉnh tốc độ nhẹ hoặc freeze frame cuối clip khi người dùng bật cờ cho phép (`allow_speed_adjust` / `allow_freeze_frame`), (3) nếu vẫn thiếu thì ghi cảnh báo rõ ràng (không tự ý ép cắt lời thoại hay gọi AI tốn quota).
- **Video dài hơn lời thoại**: ưu tiên cắt gần điểm ranh giới shot (`shot_boundaries`) thay vì cắt đột ngột giữa hành động.
- **Khóa thời lượng (`lock_timeline_duration=True`)**: không tự ý bóp/kéo tổng thời lượng dự án.

## 3. Chỉnh sửa thủ công & OpenTimelineIO
Mọi quyết định do Editing Agent sinh ra đều có thể chỉnh sửa trực tiếp qua API `/api/editor/edit` và giao diện `EditorPage`:
- `trim`, `split`, `replace`, `reorder`, `delete` (ripple), `track_control` (mute/solo/volume_db), `undo`, `redo` (stack tối đa 50 trạng thái).
- Timeline JSON (`schema: "hanamedia.timeline.v1"`) là nguồn sự thật chính; xuất định dạng tương thích **OpenTimelineIO** (`OTIO_SCHEMA: "Timeline.1"`, `GET /api/editor/otio/<project_id>`).
