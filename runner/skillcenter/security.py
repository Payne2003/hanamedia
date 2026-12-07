"""Phân quyền Skill Center (thực thi phía backend) + che thông tin xác thực trước khi ghi log / nhật ký.

Vai trò Skill Center suy ra từ bản quyền sẵn có của app:
  super_admin  máy Super Admin (giữ khóa ký gốc, Handler.is_owner()) — mọi quyền, kể cả duyệt / phát hành / rollback
  dev          role "admin" trong bản quyền — nhập, sửa bản nháp, kiểm thử, đồng bộ (không duyệt / phát hành)
  editor       role "manager" — như content + chạy workflow
  content      key gắn skill_content (khách: chỉ key cấp từ bản 1.1.348) — xem, chạy workflow, sửa kịch bản / sườn, báo lỗi
  viewer       khách hàng (role "user" / "viewer"), máy chưa kích hoạt / chưa bật bản quyền — chỉ xem;
               key khách cấp trước bản 1.1.348 gắn skill_content cũng thành Chỉ xem; key cấp sau đó dùng đúng vai trò đã chọn
Super Admin gán vai trò riêng cho từng tài khoản ở mục Bản quyền (ô «Vai trò AI Skill Center», ghi vào key dưới dạng
quyền skill_dev / skill_editor / skill_content / skill_viewer) — có thì dùng vai trò đó thay cho bảng suy từ role ở trên.
Super Admin chỉnh được ma trận (tab Phân quyền), nhưng các quyền "approve", "publish", "rollback", "resolve_conflict",
"manage_permissions" luôn chỉ dành cho super_admin (không mở rộng được). "install_engine" (cài / đăng nhập Claude Code,
Codex) mở cho MỌI khách hàng, mọi vai trò (EVERYONE) — không cần tick.
"""
import json
import re
from pathlib import Path

ROLES = ("super_admin", "dev", "editor", "content", "viewer")
ROLE_NAMES = {"super_admin": "Super Admin", "dev": "Dev", "editor": "Edit", "content": "Content", "viewer": "Chỉ xem"}
ACTIONS = {
    "view": "Xem Skill Center",
    "view_logs": "Xem nhật ký chạy",
    "run_workflow": "Chạy workflow / viết kịch bản bằng AI",
    "edit_script": "Sửa và duyệt kịch bản",
    "edit_outline": "Tạo / sửa sườn kịch bản",
    "report_error": "Báo lỗi video, gửi đề xuất sửa kỹ năng",
    "import_skill": "Nhập kỹ năng (thư mục / zip)",
    "edit_draft": "Sửa bản nháp kỹ năng",
    "test_skill": "Chạy kiểm thử kỹ năng",
    "sync": "Đồng bộ kỹ năng sang Claude Code / Codex",
    "assign_agents": "Phân công agent ↔ kỹ năng",
    "manage_workflow": "Tạo / sửa / hủy công việc trong Workflow Builder",
    "approve": "Duyệt kỹ năng",
    "publish": "Phát hành kỹ năng",
    "rollback": "Quay lại phiên bản cũ",
    "resolve_conflict": "Giải quyết xung đột đồng bộ (ghi đè bản người dùng sửa)",
    "install_engine": "Cài / đăng nhập Claude Code, Codex",
    "manage_permissions": "Sửa phân quyền",
}
OWNER_ONLY = ("approve", "publish", "rollback", "resolve_conflict", "manage_permissions")
# Quyền trong key bản quyền → thao tác Skill Center cấp thêm cho đúng tài khoản đó (Super Admin tick ở mục Bản quyền)
KEY_GRANTS = {"engine_login": "install_engine"}
# Thao tác mọi tài khoản / mọi vai trò đều được làm (kể cả Chỉ xem): khách nào cũng tự cài và đăng nhập Claude Code, Codex.
EVERYONE = ("install_engine",)
DEFAULTS = {
    "super_admin": list(ACTIONS),
    "dev": ["view", "view_logs", "run_workflow", "edit_script", "edit_outline", "report_error", "import_skill",
            "edit_draft", "test_skill", "sync", "assign_agents", "manage_workflow"],
    "editor": ["view", "view_logs", "run_workflow", "edit_script", "edit_outline", "report_error", "manage_workflow"],
    "content": ["view", "view_logs", "run_workflow", "edit_script", "edit_outline", "report_error"],
    "viewer": ["view"],
}
LICENSE_ROLE = {"super_admin": "super_admin", "admin": "dev", "manager": "editor", "user": "viewer", "viewer": "viewer"}
# Role bản quyền của khách hàng: Skill Center mặc định Chỉ xem, chỉ mở khi key gắn Dev / Edit.
CUSTOMER_ROLES = ("user", "viewer")
# Từ bản 1.1.348 (phát hành lúc này) ô «Vai trò AI Skill Center» mặc định Chỉ xem: key cấp từ đó trở đi mà gắn Content là
# Super Admin chủ động chọn → dùng đúng Content. Key khách cấp trước mốc này (ô mặc định Content) vẫn ép về Chỉ xem.
EXPLICIT_ROLE_SINCE = 1796444546  # 2026-12-05T04:22:26Z
# Quyền trong key bản quyền → vai trò Skill Center (Super Admin chọn cho từng tài khoản ở mục Bản quyền)
KEY_ROLE = {"skill_dev": "dev", "skill_editor": "editor", "skill_content": "content", "skill_viewer": "viewer"}

# Mẫu thông tin xác thực: che trước khi ghi log / nhật ký / audit và dùng để chặn khi nhập kỹ năng.
SECRET_PATTERNS = [
    re.compile(r"sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{16,}"),             # Anthropic / OpenAI
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),                            # Google API key
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),                          # GitHub token
    re.compile(r"xox[abpr]-[A-Za-z0-9\-]{10,}"),                        # Slack
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{20,}"),
    re.compile(r"(?i)\b(api[_-]?key|secret|password|passwd|token|otp|access[_-]?key)\b(\s*[:=]\s*)(\"[^\"]{4,}\"|'[^']{4,}'|[^\s,;]{4,})"),
]


def redact(text):
    """Che khóa / mật khẩu / token trong văn bản (giữ nhãn, thay giá trị bằng ***)."""
    text = str(text or "")
    for pattern in SECRET_PATTERNS:
        if pattern.groups >= 3:
            text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
        elif pattern.groups == 1:
            text = pattern.sub(lambda m: f"{m.group(1)} ***", text)
        else:
            text = pattern.sub("***", text)
    return text


def find_secrets(text):
    """Các đoạn trông như thông tin xác thực (đã cắt ngắn, để báo lỗi khi nhập kỹ năng — không in giá trị đầy đủ)."""
    found = []
    for pattern in SECRET_PATTERNS:
        for match in pattern.finditer(str(text or "")):
            value = match.group(0)
            found.append(value[:6] + "…")
    return found[:10]


class Permissions:
    def __init__(self, path):
        self.path = Path(path)

    def matrix(self):
        data = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        out = {}
        for role in ROLES:
            wanted = data.get(role) if isinstance(data.get(role), list) else DEFAULTS[role]
            allowed = [a for a in wanted if a in ACTIONS]
            if role != "super_admin":
                allowed = [a for a in allowed if a not in OWNER_ONLY]
            else:
                allowed = list(ACTIONS)
            out[role] = allowed + [a for a in EVERYONE if a not in allowed]
        return out

    def save(self, matrix):
        if not isinstance(matrix, dict):
            raise PermissionError("Ma trận quyền không hợp lệ.")
        clean = {}
        for role in ROLES:
            if role == "super_admin":
                continue
            items = matrix.get(role) if isinstance(matrix.get(role), list) else DEFAULTS[role]
            clean[role] = [a for a in dict.fromkeys(items) if a in ACTIONS and a not in OWNER_ONLY]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")
        return self.matrix()

    def allows(self, role, action, grants=()):
        if action not in ACTIONS:
            return False
        if action in EVERYONE or (action in grants and action not in OWNER_ONLY):
            return True
        return action in self.matrix().get(role if role in ROLES else "viewer", [])

    def allowed(self, role, grants=()):
        """Thao tác được phép của vai trò + quyền cấp riêng trong key (giữ thứ tự ACTIONS)."""
        return [a for a in ACTIONS if self.allows(role, a, grants)]

    def require(self, role, action, grants=()):
        if not self.allows(role, action, grants):
            raise PermissionError(f"Vai trò «{ROLE_NAMES.get(role, role)}» không có quyền: {ACTIONS.get(action, action)}.")


def role_for(is_owner, license_status):
    """Vai trò Skill Center từ trạng thái bản quyền (dict của LicenseManager.status())."""
    if is_owner:
        return "super_admin"
    status = license_status or {}
    if status.get("state") not in ("active", "expiring", "owner", "not_enforced"):
        return "viewer"
    if status.get("state") == "not_enforced":
        return "viewer"
    role = str(status.get("role") or "")
    if role == "super_admin":
        return "super_admin"
    chosen = [KEY_ROLE[p] for p in status.get("allowed") or [] if p in KEY_ROLE]
    if role in CUSTOMER_ROLES and int(status.get("issued") or 0) < EXPLICIT_ROLE_SINCE:
        # Key khách cũ: ô vai trò mặc định Content (không phải Super Admin chọn) → Chỉ xem, trừ khi gắn Dev / Edit.
        chosen = [c for c in chosen if c in ("dev", "editor")]
    if chosen:  # vai trò gán riêng cho tài khoản này; lỡ có nhiều thì lấy vai trò ít quyền nhất
        return max(chosen, key=ROLES.index)
    return LICENSE_ROLE.get(role, "viewer")


def grants_for(is_owner, license_status):
    """Thao tác Skill Center cấp riêng cho máy này qua quyền trong key (chỉ khi bản quyền đang hiệu lực)."""
    status = license_status or {}
    if is_owner or status.get("state") not in ("active", "expiring"):
        return ()
    return tuple(KEY_GRANTS[p] for p in status.get("allowed") or [] if p in KEY_GRANTS)
