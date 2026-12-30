"""Chính sách phân quyền & bản quyền tập trung (Single Source of Truth) cho Local HTTP API (app.py).

Mọi route đột biến (POST/PATCH/DELETE) và các route GET nhạy cảm đều đi qua `required_permission()` / `authorize()`
trước khi xử lý nghiệp vụ. Quyền Super Admin luôn được kiểm tại backend (không bao giờ chỉ dựa vào ẩn nút giao diện).
"""

# Route tĩnh → quyền bản quyền bắt buộc trong LicenseManager.check(...)
EXACT_PERMISSIONS = {
    # Hàng đợi video & tài khoản Muse
    "/api/jobs": "create_jobs",
    "/api/start": "create_jobs",
    "/api/jobs/update": "create_jobs",
    "/api/jobs/apply-settings": "create_jobs",
    "/api/jobs/rerun": "create_jobs",
    "/api/jobs/delete": "create_jobs",
    "/api/jobs/network-run": "create_jobs",
    "/api/jobs/network-stop": "create_jobs",
    "/api/jobs/network-resume": "create_jobs",
    "/api/jobs/redownload": "create_jobs",
    "/api/retry": "create_jobs",
    "/api/jobs/fetch": "create_jobs",
    "/api/login": "create_jobs",
    "/api/accounts": "create_jobs",
    "/api/accounts/delete": "create_jobs",
    "/api/accounts/update": "create_jobs",
    "/api/accounts/unblock": "create_jobs",
    "/api/accounts/check": "create_jobs",
    "/api/accounts/check-all": "create_jobs",
    # Veo 3 Batch
    "/api/veo/enqueue": "create_jobs",
    "/api/veo/start": "create_jobs",
    "/api/veo/retry": "create_jobs",
    "/api/veo/delete": "create_jobs",
    "/api/veo/login": "create_jobs",
    "/api/veo/settings": "create_jobs",
    # Thư viện Media
    "/api/media/upload": "upload_media",
    "/api/media/delete-batch": "upload_media",
    "/api/media/restore": "upload_media",
    "/api/image-upload": "upload_media",
    # Claude / Codex Bridge — bắt buộc bản quyền hợp lệ & quyền tương ứng (HIGH-05)
    "/api/claude/send": "create_jobs",
    "/api/claude/open-chat": "create_jobs",
    "/api/claude/install": "engine_login",
    "/api/claude/login": "engine_login",
    "/api/claude/unqueue": "create_jobs",
    "/api/claude/characters": "create_jobs",
    # Cài đặt proxy Muse, Muse Network & kiểm duyệt video (Samwise Sweep SWEEP-05)
    "/api/settings/muse-proxy": "create_jobs",
    "/api/settings/muse-network": "create_jobs",
    "/api/video-review/settings": "create_jobs",
}

# Route chỉ dành cho máy Super Admin (giữ khóa ký gốc)
OWNER_ONLY_PATHS = frozenset({
    "/api/license/init-signing",
    "/api/license/publisher",
    "/api/license/publish",
    "/api/license/clients",
    "/api/license/beacon",
    "/api/license/beacon-status",
    "/api/license/rotate",
    "/api/workflows/save",
    "/api/workflows/delete",
    "/api/workflows/import",
    "/api/workflows/remove-skill",
    "/api/workflows/report-error",
})

# Route dành cho máy có quyền cấp key (Super Admin hoặc đại lý được ủy quyền)
ISSUER_ONLY_PATHS = frozenset({
    "/api/license/accounts",
    "/api/license/renew",
    "/api/license/lock",
    "/api/license/delete",
})

# Route công khai nội bộ (xem trạng thái, kích hoạt bản quyền, cài đặt giao diện)
PUBLIC_READ_OR_ACTIVATE = frozenset({
    "/api/license/activate",
    "/api/license/deactivate",
    "/api/license/check",
})


def required_permission(method, path):
    """Trả về tên quyền bản quyền bắt buộc cho (method, path), hoặc None nếu do lớp riêng kiểm (skills/license/public)."""
    if path in PUBLIC_READ_OR_ACTIVATE:
        return None
    if method in ("PATCH", "DELETE") and path.startswith("/api/media/item/"):
        return "upload_media"
    if path.startswith("/api/voice/"):
        return "ai_voice"
    if path.startswith("/api/narration/"):
        return "narration"
    if path.startswith("/api/references/"):
        return "reference_studio"
    if path in EXACT_PERMISSIONS:
        return EXACT_PERMISSIONS[path]
    if method == "POST" and path.startswith("/api/muse-training/"):
        return "create_jobs"
    if method == "POST" and path.startswith("/api/content/"):
        return "create_jobs"
    if method == "POST" and path.startswith("/api/image-studio/"):
        return "reference_studio"
    if method == "POST" and path.startswith("/api/automation/"):
        return "create_jobs"
    if method == "POST" and path.startswith("/api/claim-studio/"):
        return "create_jobs"
    if method == "POST" and path in ("/api/workflows/run", "/api/workflows/outline-run", "/api/workflows/sync"):
        return "create_jobs"
    return None


def authorize(license_manager, method, path, is_owner=False):
    """Kiểm tra phân quyền tập trung trước khi chạy handler. Trả về None nếu hợp lệ, nêu PermissionError nếu bị chặn."""
    if path in OWNER_ONLY_PATHS:
        if not is_owner:
            # Trừ /api/license/init-signing khi chưa bật khóa bản quyền (chưa gắn TRUSTED_KEYS)
            if path == "/api/license/init-signing" and not license_manager.enforced():
                return
            raise PermissionError("Chức năng này chỉ dành cho máy Super Admin.")
        return
    if path in ISSUER_ONLY_PATHS:
        if not license_manager.issuer_context():
            raise PermissionError("Máy này không có quyền quản lý / cấp bản quyền.")
        return
    perm = required_permission(method, path)
    if not perm:
        return
    if is_owner:
        return
    # Riêng engine_login (/api/claude/install, /api/claude/login): đòi hỏi bản quyền đang có hiệu lực
    # (active / expiring / owner / not_enforced) + có quyền engine_login hoặc vai trò Skill Center cho phép install_engine.
    if perm == "engine_login":
        status = license_manager.status()
        if status.get("state") not in ("active", "expiring", "owner", "not_enforced"):
            raise PermissionError(status.get("message") or "Cần bản quyền đang hiệu lực để cài đặt / đăng nhập engine.")
        # Nếu bản quyền đang bật (enforced), kiểm tra có quyền engine_login hoặc quyền cơ bản create_jobs
        if status.get("enforced") and "engine_login" not in status.get("allowed", []) and status.get("role") not in ("super_admin", "admin", "manager"):
            raise PermissionError("Tài khoản chưa được cấp quyền cài đặt / đăng nhập Claude Code, Codex (engine_login).")
        return
    license_manager.check(perm)
