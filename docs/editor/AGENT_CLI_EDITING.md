# Sửa video bằng Agent CLI (Codex / Claude Code)

AI Video Editor cho phép nhờ **Codex CLI** hoặc **Claude Code** sửa timeline bằng lời nói thường.

## Cách dùng trong app
1. Mở **AI Video Editor** → Phân tích nguồn → Lập kế hoạch dựng (cần có timeline).
2. Mục **5. Sửa video bằng AI Agent**: gõ yêu cầu, ví dụ
   - «Thay clip cảnh 3 bằng clip có con hổ, bỏ cảnh 7, nhạc nền nhỏ lại 4 dB»
   - «Cảnh nào đang MISSING ASSET thì chọn clip chưa dùng hợp nội dung nhất»
3. Chọn Codex hoặc Claude Code → **Chạy Agent sửa video**.
4. Xong: app tự áp (hoặc hiện đề xuất để bấm **Áp dụng đề xuất** nếu tắt «Tự áp dụng»). **Undo** hoàn tác cả lô.

Chạy tay trong terminal: bấm **Chép lệnh chạy tay**, dán vào terminal, chạy xong bấm **Áp dụng edit_ops.json**.

## Cách hoạt động
- Thư mục làm việc: `<dữ liệu app>/editor/agent/<project_id>/`
  - `AGENTS.md` / `CLAUDE.md`: luật + bảng thao tác được phép.
  - `project.json`: cảnh, thoại, kho video (`used`), timeline với `clip_id`, ứng viên clip mỗi cảnh, cảnh báo EDL, QC gần nhất.
  - `request.md`: yêu cầu của bạn. `frames/`: ảnh khung hình Agent trích ra để xem.
  - `edit_ops.json`: kết quả Agent ghi — `{"summary": "...", "ops": [...]}`.
- Agent **không** chạy lệnh sửa video, không sửa file gốc, không render. App kiểm tra từng thao tác rồi áp
  kiểu *tất cả hoặc không* (lỗi 1 thao tác → giữ nguyên timeline, báo thao tác số mấy sai).

## Thao tác (dùng chung với API `POST /api/editor/ops`)
| op | trường | ý nghĩa |
|---|---|---|
| `trim` | clip_id, source_in?, source_out? | cắt đầu / đuôi clip |
| `split` | clip_id, at | tách clip |
| `replace` | clip_id, source, source_in?, source_out? | thay nguồn (tên file trong kho hoặc đường dẫn) |
| `move_scene` | scene_id, index | dời cả cảnh (hình + B-roll + thoại + nhạc) |
| `delete_clip` / `delete_scene` | clip_id / scene_id | xóa clip / cả cảnh |
| `speed` / `freeze` | clip_id, factor / seconds | tốc độ 0.5–2.0 / giữ khung cuối 0–10s |
| `transition` | clip_id, type | hard_cut, fade_from_black, dip_to_black |
| `track` | track_id, muted?, solo?, volume_db? | điều khiển track |
| `gain` | clip_id, db | âm lượng 1 clip âm thanh |
| `add_audio` | track_id (A2/A4), source, scene_id, offset?, duration?, gain_db? | thêm SFX / nhạc neo theo cảnh |
| `replan` | mode, trim_preset, allow_* … | lập lại kế hoạch dựng (chỉ được đứng đầu) |

## API
- `POST /api/editor/agent-run` `{project_id, engine: codex|claude, instruction, auto_apply}`
- `GET /api/editor/agent/<project_id>` — trạng thái, nhật ký, đề xuất
- `POST /api/editor/agent-stop` · `agent-apply` · `agent-prepare` · `agent-apply-file`
- `POST /api/editor/ops` `{project_id, ops, summary}`
