"""Định danh trên máy chủ bán proxy.

* Khách: gửi key bản quyền HanaMedia (đã ký Ed25519 bởi Super Admin, vốn có trên máy khách) → server kiểm chữ ký bằng khóa
  công khai cấu hình (HANA_STORE_LICENSE_KEYS) và hạn dùng → cấp token phiên scope "customer" (HMAC, có hạn). Không nhận
  khóa ký, OTP hay mật khẩu.
* Chủ cửa hàng: token quản trị do chủ tạo; server chỉ giữ SHA-256 (HANA_STORE_ADMIN_TOKEN_SHA256) → scope "seller".
  Super Admin trên máy cục bộ KHÔNG tự động là seller.
"""
import base64
import hashlib
import hmac
import json
import time
from datetime import date


class AuthError(PermissionError):
    pass


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Tokens:
    def __init__(self, secret, clock=time.time, ttl=12 * 3600):
        if not secret or len(secret) < 32:
            raise ValueError("HANA_STORE_TOKEN_SECRET phải dài ít nhất 32 ký tự.")
        self.secret = secret.encode() if isinstance(secret, str) else secret
        self.clock, self.ttl = clock, ttl

    def issue(self, subject, scope, name=""):
        body = _b64(json.dumps({"sub": subject, "scope": scope, "name": name, "exp": int(self.clock() + self.ttl)},
                               separators=(",", ":")).encode())
        return f"hps1.{body}.{_b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())}"

    def verify(self, token):
        parts = str(token or "").split(".")
        if len(parts) != 3 or parts[0] != "hps1":
            raise AuthError("Cần đăng nhập cửa hàng.")
        expected = _b64(hmac.new(self.secret, parts[1].encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(expected, parts[2]):
            raise AuthError("Phiên cửa hàng không hợp lệ.")
        data = json.loads(_unb64(parts[1]))
        if data.get("exp", 0) < self.clock():
            raise AuthError("Phiên cửa hàng đã hết hạn. Đăng nhập lại.")
        return data


def license_identity(license_token, trusted, today=date.today, revoked_ids=None):
    """Kiểm key bản quyền (chữ ký + hạn dùng bắt buộc + thu hồi) → (license_id, tên, chain_ids)."""
    from runner.license import LicenseError, verify
    try:
        payload = verify(license_token, trusted)
    except LicenseError as error:
        raise AuthError(f"Key bản quyền không hợp lệ: {error}") from None
    expires_raw = str(payload.get("expires") or "").strip()
    if not expires_raw:
        raise AuthError("Key bản quyền thiếu ngày hết hạn.")
    try:
        expires_day = date.fromisoformat(expires_raw)
    except ValueError:
        raise AuthError("Key bản quyền có ngày hết hạn không hợp lệ.") from None
    if expires_day < today():
        raise AuthError("Key bản quyền đã hết hạn.")
    lic_id = str(payload.get("id") or "").strip()
    if not lic_id:
        raise AuthError("Key bản quyền thiếu mã định danh.")
    revoked = revoked_ids() if callable(revoked_ids) else (revoked_ids or ())
    revoked_set = set(revoked)
    chain_ids = [str(c) for c in (payload.get("chain_ids") or []) if c]
    if lic_id in revoked_set or (revoked_set & set(chain_ids)):
        raise AuthError("Key bản quyền đã bị thu hồi.")
    return lic_id, str(payload.get("name") or "")[:80]


def load_revoked_from_file(path, trusted):
    """Đọc danh sách thu hồi đã ký HANAREV1 từ file cục bộ (nếu cấu hình HANA_STORE_REVOCATIONS_FILE)."""
    from pathlib import Path
    from runner.license import verify_revocations
    file = Path(path)
    if not file.is_file():
        return set()
    payload = verify_revocations(file.read_text(encoding="utf-8"), trusted)
    return {str(i) for i in payload.get("ids") or []}


def admin_ok(token, sha256_hex):
    if not token or not sha256_hex:
        return False
    return hmac.compare_digest(hashlib.sha256(str(token).encode()).hexdigest(), sha256_hex.lower())
