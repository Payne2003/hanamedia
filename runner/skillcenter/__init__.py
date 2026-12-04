"""AI Skill Center: kho kỹ năng (Skill Registry) dùng chung cho Claude Code và Codex.

Các phần:
  manifest.py      skill.json cạnh SKILL.md (ID, phiên bản, trạng thái, quyền, schema vào/ra, kiểm thử...)
  registry.py      sổ kỹ năng + lịch sử phiên bản + kết quả kiểm thử + nhật ký thao tác (SQLite trong <HanaMedia>/skillcenter/)
  installer.py     kiểm tra môi trường, nhập kỹ năng an toàn (thư mục / zip), đồng bộ có bảo vệ bản người dùng tự sửa
  security.py      phân quyền phía backend + che thông tin xác thực trong log
  agents.py        9 agent ↔ kỹ năng, tương thích 4 slot cũ (conductor / analyst / writer / studio)
  workflow.py      máy trạng thái công việc theo dự án / Scene ID, quy tắc thử lại (không tự gửi lại tác vụ tốn phí)
  learning.py      học từ lỗi: nguyên nhân → bản nháp sửa kỹ năng → diff → kiểm thử hồi quy → duyệt → phát hành → rollback
  engine_runner.py gọi Claude Code / Codex chạy nền cho một việc (không phải workflow)
  script_review.py duyệt / sửa kịch bản trước khi vào Studio
  outlines.py      thư viện sườn kịch bản theo hồi
Không có phần nào điều khiển đăng nhập / OTP / tự gửi prompt Muse (những module đó giữ nguyên, ngoài phạm vi Skill Center).
"""
