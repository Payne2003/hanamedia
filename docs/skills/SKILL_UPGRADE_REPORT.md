# Skill Upgrade Report — HanaMedia V2 → V3.0 / Prompt V4.0

## 1. Tóm tắt nâng cấp
- **Không xóa kỹ năng cũ**: toàn bộ kỹ năng workflow hiện có trong `runner/workflows.py`, `runner/story_skills.py`, `runner/skillcenter/registry.py` được giữ nguyên 100% tương thích ngược.
- **Bổ sung tầng Skill Engine V3.0 (`runner/skillcenter/v3/`)** gồm **17 kỹ năng chuẩn hóa 18 trường** với cơ chế Progressive Disclosure (Level 1 / 2 / 3), backup snapshot tự động, từ chối tăng phiên bản hình thức, so sánh diff và rollback tức thời.
- **Tích hợp 24 nguồn GitHub đã xác minh trực tiếp qua `gh api`** (kiểm tra thật Stars, commit SHA, LICENSE SPDX), chặn hoàn toàn giấy phép copyleft không tương thích (như `GPL-3.0`) và quét prompt-injection + secret trước khi cho phép đề xuất/nhập.

## 2. So sánh trước và sau nâng cấp

| Khía cạnh | Trước nâng cấp (V2) | Sau nâng cấp (V3.0 / V4.0) |
|---|---|---|
| Định dạng Skill | `SKILL.md` phẳng theo thư mục workflow | 18 trường có schema, rubric, negative examples, test_cases, changelog + xuất `SKILL.md` |
| Tải ngữ cảnh | Nạp toàn bộ vào prompt | Progressive Disclosure 3 tầng (L1 metadata / L2 instructions / L3 resources) |
| Phân tích Video & Hành động | Mô tả chung theo tờ ảnh | Timeline 0.5s–8s + Shot Boundary, 15 trường hành động, 16 action primitives, riêng cho động vật & máy móc |
| Ngôn ngữ Điện ảnh | Rải rác trong các prompt mẫu | Chuẩn hóa 69 thuật ngữ (13 angles, 12 shot sizes, 20 camera moves, 12 compositions, 12 lighting styles) |
| Prompt Engineering | Dễ dính từ khóa rỗng (`cinematic`, `4K`) | Pipeline 10 bước, 26 chiều chọn lọc, Rubric 100 điểm, 7 Model Skills + 3 Mode Skills, bảo vệ 100% prompt khóa/ChatGPT |
| Continuity | Quản lý thủ công theo từng cảnh | `GlobalProductionBible` 11 mục tích hợp trực tiếp `Store.characters` |
| Multi-Agent | Gán tĩnh theo workflow | 14 vai trò Agent + định tuyến chọn lọc `TASK_AGENT_ROUTES` |
| Cập nhật từ GitHub | Không có | `GitHubSkillUpdater` 10 bước có kiểm tra License, Security Scan, Diff Preview, Approval Gate & Rollback |
| Giao diện Skill Center | 12 tab | **13 tab** (thêm tab `Skill Engine V3 & GitHub` với 4 nút `CHECK GITHUB UPDATES`, `UPDATE ALL SKILLS`, `RUN SKILL QUALITY TEST`, `ROLLBACK SKILL VERSION`) |
| Điểm chuẩn 200 prompt | `64.07 / 100` (406 lỗi) | **`95.73 / 100`** (5 lỗi, +31.66đ, 0 regression) |

## 3. Khả năng Rollback
- Mọi lần nâng cấp Skill V3 tự động chụp snapshot vào `skillcenter/v3/backups/<skill_id>/`.
- Super Admin có thể so sánh phiên bản (`v3-compare`) và khôi phục về phiên bản trước (`v3-rollback` hoặc nút `ROLLBACK SKILL VERSION`) bất kỳ lúc nào mà không ảnh hưởng dữ liệu người dùng.
