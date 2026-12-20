# Quy trình sản xuất thống nhất

Tài liệu mô tả cách các trang **Viết kịch bản → Tạo video hàng loạt** và **AI Skill Center** phối hợp sau đợt tái cấu trúc.
Tên trang trong menu đã đổi, nhưng mã nội bộ (`agents`, `studio`, `skills`…) giữ nguyên để cấu hình và dữ liệu cũ vẫn dùng được.

## Viết kịch bản (`agents`) — một không gian 5 bước

`hanaqt/pages/script/workspace.py` (`ScriptWorkspace`) gồm thanh bước ngang và 5 panel; bước nào cũng nhảy tới được, không mất dữ liệu.

| Bước | Panel | Việc chính |
|---|---|---|
| 01 Sườn kịch bản | `outline.py` | thư viện sườn, chỉnh sườn, giao Agent viết kịch bản theo sườn |
| 02 Viết kịch bản | `AgentsPage` (nhúng) | Agent / workflow viết kịch bản |
| 03 Viết Prompt | `prompts.py` | bảng cảnh, viết/sửa prompt, ảnh tham chiếu, chọn Skill (`SkillPicker`) |
| 04 Kiểm duyệt | `review.py` | kiểm tra tự động (`services/script_checks.py`), duyệt cả kịch bản, `review_required` giữ nguyên |
| 05 Xuất kết quả | `export.py` | chuyển sang Tạo video hàng loạt / Ảnh tham chiếu / AI Voice; xuất Prompt TXT, Thoại TXT, Kịch bản TXT, Dự án JSON |

- Trạng thái dự án (bước hiện tại, Skill đã chọn, cảnh khoá, cảnh đã duyệt từng phần) nằm ở `services/project_state.py`:
  tự lưu có debounce, di trú idempotent có sao lưu, không lưu khoá/token, kết quả AI đến muộn bị bỏ nếu người dùng đã sửa (`claim` / `still_current`).
- Duyệt ở backend vẫn là duyệt **cả kịch bản**; duyệt từng cảnh chỉ là đánh dấu của giao diện. Chuyển sang video chỉ chạy khi bản duyệt ở trạng thái Approved.
- Prompt TXT: UTF-8 không BOM, LF, mỗi prompt một dòng, không dòng trống, không tiêu đề; đánh số chỉ khi người dùng chọn.
- Không bước nào mở AI Skill Center; Skill chỉ chọn trực tiếp tại bước cần dùng.

## Tạo video hàng loạt (`studio`)

Bốn mục ngang: **01 Nhập dữ liệu · 02 Thiết lập · 03 Hàng đợi · 04 Kết quả**. Mọi chức năng cũ (chống trùng, tải, Muse/Veo/Flow) giữ nguyên.

Mọi đường chuyển cảnh vào hàng đợi (từ Kiểm duyệt, Xuất kết quả, Agent) dùng **một** dịch vụ: `hanaqt/services/studio_transfer.py`.
- Định tuyến: Muse → `/api/jobs`; Veo / Flow → `/api/veo/enqueue`.
- Tách nhóm ≤ 200 prompt (giới hạn backend), cùng một mã lô; mã lô sinh tất định (uuid5 từ nội dung) nên gửi lại không tạo job trùng.
- Tiến độ lưu theo từng nhóm: bị ngắt giữa chừng thì gửi tiếp đúng các nhóm còn thiếu.
- Không tự chạy hàng đợi; không cần xuất rồi nhập tệp.

## AI Skill Center (`skills`)

Không còn thanh bên trong trang. Hai mục ngang:
1. **THƯ VIỆN SKILL** — lưới/danh sách thẻ, tìm kiếm, lọc nhóm/trạng thái, ghim, nhập Skill; cửa sổ chi tiết có Thông tin / Phiên bản & khôi phục / Kiểm thử.
2. **CÀI ĐẶT SKILL & HỆ THỐNG** — các nhóm gập A–F: A AI Engine, B Thư viện Skill, C GitHub & Update, D Agent & Workflow mặc định, E Phân quyền, F Chẩn đoán.

Tab cũ đều có chỗ trong cấu trúc mới (`TAB_GROUP` trong `hanaqt/pages/skills.py`); sườn / duyệt kịch bản chuyển sang trang Viết kịch bản.

## Kiểm thử

`tests/test_unified_workflow.py` dùng `runner.store.Store` thật (SQLite tạm) cho kiểm tra chia nhóm 1/10/50/200/201/500/1000 cảnh,
gửi lại không trùng, tiếp tục sau khi bị ngắt; các test còn lại phủ xuất TXT, trạng thái dự án, kiểm tra kịch bản, cấu trúc workspace / Skill Center / menu.
Muse, Veo, Claude Code, Codex, Gemini và Windows thật **chưa** được kiểm thử trong đợt này.
