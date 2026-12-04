# AI Skill Center — vai trò Dev

Gồm quyền của [Edit](edit.md), thêm: nhập / sửa / kiểm thử kỹ năng, đồng bộ, phân công agent.

## Nhập kỹ năng (thư mục hoặc .zip)
**Cài đặt & Đồng bộ** › chọn workflow nhận › đường dẫn › **Kiểm tra & nhập vào khu chờ**.
Tool kiểm tra trước khi nhận: `SKILL.md` có frontmatter `name` + `description`; chỉ file văn bản / ảnh / script cho phép; ZIP không có đường dẫn thoát thư mục, symlink, file quá lớn hay tỉ lệ nén bất thường (≤300 file, ≤25 MB); không chứa API key / mật khẩu / token. Kỹ năng hợp lệ thành **bản nháp** — bản đang dùng không đổi.

## Sửa kỹ năng
**Thư viện Skill** › chọn kỹ năng › **Tạo bản nháp để sửa** › sửa `SKILL.md` › **Lưu** › **Kiểm thử**. Kết quả hiện từng mục; mục «Hồi quy · …» là test của bản đang dùng — bản mới phải vẫn đạt.

## Học từ lỗi video
**Trung tâm lỗi** › báo cáo › **Nhờ AI viết luật**: Claude Code / Codex chỉ được sửa thư mục bản nháp (staging), thêm luật vào mục «Luật rút ra từ lỗi video» và một test `must_contain` để chống tái phát. Sau đó kiểm thử như thường.

## Phân công Agent
**Phân công Agent** › workflow › mỗi agent: bật / tắt, kỹ năng (theo thứ tự), engine (auto / Claude Code / Codex), chạy sau agent nào, thứ tự › **Lưu**. Vòng lặp phụ thuộc bị từ chối. Bốn ô cũ (Điều phối, Phân tích, Viết prompt, Studio) được ghi lại vào `workflow.json` để workflow cũ chạy như trước.

## Cấu trúc `skill.json`
```json
{"id": "kich-ban/story-outline-writer", "name": "...", "version": "1.2.0", "state": "Published",
 "category": "content", "engines": ["claude", "codex"], "permissions": ["read_input", "write_output"],
 "inputs": "...", "outputs": "...", "tests": [{"name": "...", "must_contain": ["..."], "must_not_contain": []}],
 "changelog": [{"version": "1.2.0", "date": "...", "note": "...", "by": "..."}]}
```
Mã nguồn: `runner/skillcenter/` (manifest, registry, installer, engine_runner, agents, workflow, learning, outlines, script_review, center). Test: `python -m unittest tests.test_skill_registry tests.test_skill_installer tests.test_skill_workflow tests.test_outlines_review tests.test_skill_api` — dùng engine **giả** `tests/fake_skill_engine.py`, không gọi Claude Code / Codex thật.

Dev không duyệt / phát hành / khôi phục / xử lý xung đột / cài engine / sửa phân quyền.
