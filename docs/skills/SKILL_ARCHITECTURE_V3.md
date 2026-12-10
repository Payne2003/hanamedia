# HanaMedia Skill Architecture V3.0

## 1. Kiến trúc Modular & Progressive Disclosure

Skill Engine V3.0 (`runner/skillcenter/v3/`) chuyển toàn bộ hệ thống kỹ năng của HanaMedia sang chuẩn modular 18 trường (`runner/skillcenter/v3/schema.py`) và tải ngữ cảnh 3 tầng **Progressive Disclosure** nhằm tránh nhồi toàn bộ prompt vào một system prompt khổng lồ:

- **Level 1 — Skill Metadata** (`resolve(skill_id, level=1)`): chỉ trả về `skill_id`, `name`, `description`, `version`, `category`, `activation_conditions`, `dependencies`, `enabled`, `quality_score`. Dùng cho bộ định tuyến (`route()`) và hiển thị danh sách.
- **Level 2 — Skill Instructions** (`resolve(skill_id, level=2)`): tải thêm `input_schema`, `output_schema`, `instructions`, `workflow`, `validation_rules` khi kỹ năng thực sự được kích hoạt cho tác vụ.
- **Level 3 — Skill Resources** (`resolve(skill_id, level=3)`): tải thêm `examples`, `negative_examples`, `quality_rubric`, `source_references`, `test_cases`, `changelog` khi kiểm thử, đánh giá, chỉnh sửa hoặc học ví dụ.

## 2. Cấu trúc 18 trường chuẩn của mỗi Skill V3

| Trường | Mô tả |
|---|---|
| `skill_id` | Định danh duy nhất dạng kebab-case |
| `name` | Tên hiển thị chuyên môn |
| `description` | Mục đích & phạm vi áp dụng |
| `version` | SemVer (`MAJOR.MINOR.PATCH`) — chỉ tăng khi có thay đổi nội dung thực chất |
| `category` | `analysis`, `action`, `cinematography`, `script`, `prompt`, `model`, `mode`, `continuity`, `editing` |
| `activation_conditions` | Từ khóa, model, mode kích hoạt tự động |
| `input_schema` | Cấu trúc dữ liệu đầu vào |
| `output_schema` | Cấu trúc đầu ra có thể kiểm chứng |
| `instructions` | Hướng dẫn nghiệp vụ chi tiết (Markdown) |
| `workflow` | Chuỗi bước thực thi chuẩn hóa |
| `examples` | Ví dụ đạt chuẩn |
| `negative_examples` | Ví dụ sai thường gặp cần tránh |
| `validation_rules` | Quy tắc kiểm tra tự động |
| `quality_rubric` | Tiêu chí chấm điểm |
| `dependencies` | Danh sách `skill_id` phụ thuộc (được kiểm tra chu trình) |
| `source_references` | URL GitHub, Commit SHA, LICENSE đã xác minh |
| `test_cases` | Bộ kiểm thử tĩnh/hành vi tích hợp sẵn |
| `changelog` | Lịch sử nâng cấp có tác giả & thời gian |

## 3. Các thành phần lõi (`runner/skillcenter/v3/registry_v3.py`)

- **SkillRegistryV3**: quản lý vòng đời 17 built-in V3/V4 skills + custom skills, hỗ trợ tìm kiếm, lọc, bật/tắt, export/import JSON có quét bảo mật.
- **SkillResolver & SkillRouter (`route()`)**: tự động chọn đúng tập skill cần thiết theo tác vụ, model (`veo`, `flow`, `muse`, `seedance`, `kling`, `hailuo`, `image_gen`) và mode (`text_to_video`, `image_to_video`, `reference_to_video`).
- **SkillDependencyManager**: sắp xếp topo (topological sort) và phát hiện phụ thuộc vòng (cycle detection).
- **SkillConflictDetector**: phát hiện xung đột quy tắc giữa các skill được nạp cùng lúc (ví dụ tắt âm thanh vs yêu cầu dialogue).
- **SkillVersionManager & RollbackManager**: sao lưu snapshot trước mỗi lần nâng cấp, **từ chối tăng phiên bản hình thức** khi nội dung không đổi, hỗ trợ `compare_versions()` và `rollback()` tức thời.
- **SkillEvaluationEngine (`run_tests()`)**: chạy bộ test tích hợp của từng skill hoặc toàn hệ thống.

## 4. Tích hợp API & Phân quyền

Mọi thao tác V3 đi qua `POST /api/skills/v3-*` trong `runner/skillcenter/center.py` với kiểm soát RBAC ở backend:
- `view`: `v3-overview`, `v3-list`, `v3-get`, `v3-route`, `v3-compare`, `v3-export`, `v3-agents`, `v3-github-sources`, `v3-evaluate-prompt`, `v3-optimize-prompt`.
- `test_skill`: `v3-test`, `v3-benchmark`, `v3-github-check`.
- `import_skill` / `edit_draft`: `v3-import`, `v3-github-propose`.
- `publish` / `rollback` (**OWNER_ONLY — chỉ Super Admin**): `v3-toggle`, `v3-upgrade`, `v3-update-all`, `v3-github-approve`, `v3-rollback`.
