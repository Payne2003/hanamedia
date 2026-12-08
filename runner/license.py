"""Bản quyền HANA MEDIA bằng key ký số (Ed25519), không cần máy chủ.

Máy Super Admin giữ khóa ký (data/license/signing.key, không bao giờ rời máy). Mỗi khách hàng là một bản ghi trong
sổ bản quyền của Super Admin; mỗi lần tạo/gia hạn, tool sinh một key:  HANA1.<nội dung base64>.<chữ ký base64>.
Nội dung gồm: mã bản quyền, tên, email, role, quyền, gói, ngày bắt đầu/hết hạn, mã máy được phép, quota video.

Máy khách dán key; tool kiểm tra chữ ký bằng khóa công khai GẮN CỨNG trong app (runner/license_trust.py), mã máy,
hạn dùng và đồng hồ máy. Hết hạn / sai máy / key giả: khóa chạy video và tải media, vẫn xem được dữ liệu.
Chưa gắn khóa công khai nào (TRUSTED_KEYS rỗng) thì chưa bật khóa bản quyền: tool chạy như trước.

Thu hồi online: khi Super Admin khóa/xóa tài khoản, tool ký một "danh sách thu hồi" (HANAREV1.…) và đăng lên kho GitHub
(runner/license_trust.py). Máy khách tải danh sách đó khi mở app và mỗi giờ; key nằm trong danh sách thì ngừng ngay.
Danh sách có chữ ký nên không làm giả được; không kiểm tra được quá GRACE_DAYS ngày (tắt mạng để né) thì tạm khóa.

Giới hạn (nói rõ với người dùng): người rành kỹ thuật vẫn có thể sửa mã app trên máy họ để bỏ kiểm tra.
"""
import base64
import calendar
import hashlib
import platform
import secrets
import socket
import subprocess
import sys
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import date, timedelta
from pathlib import Path

from . import license_trust
from .paths import frozen

ROLES = ("super_admin", "admin", "manager", "user", "viewer")
ROLE_NAMES = {"super_admin": "Super Admin", "admin": "Admin / Reseller", "manager": "Manager / Team Lead",
              "user": "User / Operator", "viewer": "Viewer / Support"}
PERMISSIONS = ("create_users", "renew", "manage_roles", "view_revenue", "manage_quota", "view_audit", "create_jobs",
               "upload_media", "ai_voice", "narration", "universal", "reference_studio", "engine_login",
               "skill_dev", "skill_editor", "skill_content", "skill_viewer")
FEATURES = ("ai_voice", "narration", "universal", "reference_studio")  # chức năng riêng: chỉ tài khoản được Super Admin tick mới dùng
PERMISSION_NAMES = {"create_users": "Tạo tài khoản con", "renew": "Gia hạn tài khoản", "manage_roles": "Quản lý role",
                    "view_revenue": "Xem doanh thu", "manage_quota": "Quản lý quota", "view_audit": "Xem audit logs",
                    "create_jobs": "Tạo job", "upload_media": "Tải media",
                    "ai_voice": "AI Voice (nhân bản giọng, đọc văn bản)", "narration": "Thoại phim (viết thoại + ghép giọng)",
                    "universal": "Universal (phân tích hàng loạt video, chạy lần lượt theo dự án)",
                    "reference_studio": "Reference Studio (tạo ảnh Master, ảnh cảnh qua Muse, Agent QC ảnh)",
                    "engine_login": "Cài / đăng nhập Claude Code, Codex (AI Skill Center)",
                    "skill_dev": "AI Skill Center: Dev", "skill_editor": "AI Skill Center: Edit",
                    "skill_content": "AI Skill Center: Content", "skill_viewer": "AI Skill Center: Chỉ xem"}
# Vai trò AI Skill Center gán cho từng tài khoản (tối đa một). Không chọn = suy từ role bản quyền như trước.
# Không có "skill_super_admin": duyệt / phát hành / khôi phục kỹ năng luôn chỉ máy Super Admin làm được.
SKILL_ROLE_PERMISSIONS = ("skill_dev", "skill_editor", "skill_content", "skill_viewer")
ROLE_DEFAULTS = {
    "super_admin": [p for p in PERMISSIONS if p not in SKILL_ROLE_PERMISSIONS],
    "admin": ["create_users", "renew", "manage_roles", "view_revenue", "manage_quota", "create_jobs", "upload_media"],
    "manager": ["create_users", "renew", "view_revenue", "create_jobs", "upload_media"],
    "user": ["create_jobs", "upload_media"],
    "viewer": [],
}
ROLE_RANK = {role: rank for rank, role in enumerate(ROLES)}  # số nhỏ = quyền cao
ISSUE_PERMISSIONS = ("create_users", "renew")  # có một trong hai thì máy được cấp/gia hạn key cho người dưới
MAX_CHAIN = 3
PLANS = {"trial": 0, "1m": 1, "1y": 12, "3y": 36}  # số tháng; gói dùng thử tính theo ngày (PLAN_DAYS)
PLAN_DAYS = {"trial": 2}
PLAN_NAMES = {"trial": "Dùng thử 2 ngày", "1m": "1 tháng", "1y": "1 năm", "3y": "3 năm"}
# Giá gia hạn mỗi khách (VNĐ). Gói 3 năm chưa có giá niêm yết: nhập tay. Số tiền để trống = lấy theo bảng giá này.
PLAN_PRICES = {"trial": 0, "1m": 599_000, "1y": 1_599_000}
PREFIX = "HANA1"
REV_PREFIX = "HANAREV1"
CHECK_INTERVAL = 300  # máy khách tải danh sách thu hồi + key mới (gia hạn / đổi role) mỗi 5 phút và mỗi lần mở app
RETRY_INTERVAL = 600  # đang mất kết nối: thử lại mỗi 10 phút
GRACE_DAYS = 3  # không kiểm tra được quá số ngày này thì tạm khóa đến khi có mạng
MACHINE = re.compile(r"^[0-9A-F]{4}(-[0-9A-F]{4}){3}$")
PUBLIC = re.compile(r"^[A-Za-z0-9_-]{43}$")


_KEY_LOCK = threading.Lock()


# Mã kích hoạt ngắn: HANA-XXXX-XXXX-XXXX (Crockford base32, 80 bit ngẫu nhiên). Key đầy đủ được mã hóa bằng chính mã
# này rồi đăng lên kho GitHub công khai; chỉ người có mã mới giải mã được, và key vẫn phải qua kiểm tra chữ ký.
SHORT_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
SHORT_CODE = re.compile(r"^HANA-[0-9A-HJKMNP-TV-Z]{4}(?:-[0-9A-HJKMNP-TV-Z]{4}){3}$")


def normalize_short(text):
    """Chuẩn hóa mã khách gõ: bỏ khoảng trắng, viết hoa, O→0, I/L→1. Không phải mã ngắn thì trả ''."""
    value = re.sub(r"\s+", "", str(text or "")).upper()
    if not value.startswith("HANA-") or value.startswith("HANA1."):
        return ""
    body = value[5:].replace("-", "").translate(str.maketrans("OIL", "011"))
    code = "HANA-" + "-".join(body[i:i + 4] for i in range(0, len(body), 4))
    return code if SHORT_CODE.fullmatch(code) else ""


def new_short_code():
    body = "".join(secrets.choice(SHORT_ALPHABET) for _ in range(16))
    return "HANA-" + "-".join(body[i:i + 4] for i in range(0, 16, 4))


def new_update_token():
    """Khóa bí mật 256-bit riêng cho kênh tự cập nhật (tách biệt hoàn toàn khỏi license_id công khai)."""
    return secrets.token_urlsafe(32)


def short_secret(code):
    """(tên file trên kho, khóa Fernet) suy ra từ mã ngắn. Tên file không để lộ mã."""
    name = hashlib.sha256(("hana-short-name:" + code).encode()).hexdigest()[:32]
    key = base64.urlsafe_b64encode(hashlib.sha256(("hana-short-key:" + code).encode()).digest())
    return f"keys/{name}.txt", key


def update_channel_secret(update_token):
    """(tên file, khóa Fernet) cho kênh tự cập nhật v2: suy ra từ update_token ngẫu nhiên 256-bit (KHÔNG dùng license_id).
    Thu hồi license_id trên danh sách công khai không bao giờ làm lộ tên file hay khóa giải mã kênh cập nhật."""
    token = str(update_token or "").strip()
    if len(token) < 24:
        raise LicenseError("Update token không hợp lệ.")
    name = hashlib.sha256(("hana-update-v2-name:" + token).encode()).hexdigest()[:32]
    key = base64.urlsafe_b64encode(hashlib.sha256(("hana-update-v2-key:" + token).encode()).digest())
    return f"keys/v2-{name}.txt", key


def legacy_update_secret(license_id):
    """Kênh cập nhật v1 cũ (CHỈ dùng để gỡ file cũ / migration một chiều cho key cũ chưa có utok)."""
    name = hashlib.sha256(("hana-update-name:" + str(license_id)).encode()).hexdigest()[:32]
    key = base64.urlsafe_b64encode(hashlib.sha256(("hana-update-key:" + str(license_id)).encode()).digest())
    return f"keys/u-{name}.txt", key


def update_secret(license_id):
    """Alias tương thích ngược: trả kênh v1 cũ. Luồng phát hành mới LUÔN dùng update_channel_secret(update_token)."""
    return legacy_update_secret(license_id)


class _Conflict(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class LicenseError(ValueError):
    pass


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def key_id(public_raw):
    return hashlib.sha256(public_raw).hexdigest()[:12]


def add_months(start, months):
    """Ngày hết hạn = ngày bắt đầu + số tháng - 1 ngày (01/03 + 1 tháng → 31/03; + 1 năm → 28/02 năm sau)."""
    month = start.month - 1 + months
    year, month = start.year + month // 12, month % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day) - timedelta(days=1)


def plan_end(start, plan):
    """Ngày hết hạn của gói tính từ ngày bắt đầu (tính cả ngày bắt đầu): dùng thử 2 ngày 07/11 → 08/11."""
    if plan in PLAN_DAYS:
        return start + timedelta(days=PLAN_DAYS[plan] - 1)
    return add_months(start, PLANS[plan])


_MACHINE = None


def machine_code():
    """Mã máy ổn định (không lộ thông tin máy): băm của MachineGuid Windows hoặc /etc/machine-id."""
    global _MACHINE
    if _MACHINE:
        return _MACHINE
    raw = ""
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                                0, winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)) as handle:
                raw = winreg.QueryValueEx(handle, "MachineGuid")[0]
        except OSError:
            raw = ""
    elif sys.platform == "darwin":
        try:
            output = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True,
                                    timeout=10).stdout
            found = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', output)
            raw = found.group(1) if found else ""
        except (OSError, subprocess.SubprocessError):
            raw = ""
    else:
        for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                raw = Path(path).read_text().strip()
                break
            except OSError:
                continue
    if not raw:
        raw = os.environ.get("COMPUTERNAME") or platform.node() or socket.gethostname() or "unknown-host"
    digest = hashlib.sha256(("hanamedia-machine:" + raw).encode()).hexdigest()[:16].upper()
    _MACHINE = "-".join(digest[i:i + 4] for i in range(0, 16, 4))
    return _MACHINE


def public_from_private(private_raw):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    key = Ed25519PrivateKey.from_private_bytes(private_raw)
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def sign(private_raw, payload, prefix=PREFIX):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    body = b64(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode())
    signature = Ed25519PrivateKey.from_private_bytes(private_raw).sign(f"{prefix}.{body}".encode())
    return f"{prefix}.{body}.{b64(signature)}"


def verify_revocations(text, trusted):
    """Danh sách thu hồi phải do chính khóa gốc Super Admin ký (máy đại lý không ký được). Nêu LicenseError."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    parts = re.sub(r"\s+", "", str(text or "")).split(".")
    if len(parts) != 3 or parts[0] != REV_PREFIX:
        raise LicenseError("Danh sách thu hồi không đúng định dạng.")
    try:
        payload, signature = json.loads(unb64(parts[1])), unb64(parts[2])
    except (ValueError, TypeError):
        raise LicenseError("Danh sách thu hồi bị hỏng.") from None
    public = trusted.get(payload.get("kid")) if isinstance(payload, dict) else None
    if not public:
        raise LicenseError("Danh sách thu hồi không do Super Admin ký.")
    try:
        Ed25519PublicKey.from_public_bytes(public).verify(signature, f"{REV_PREFIX}.{parts[1]}".encode())
    except InvalidSignature:
        raise LicenseError("Chữ ký danh sách thu hồi không hợp lệ.") from None
    if type(payload.get("seq")) is not int or not isinstance(payload.get("ids"), list):
        raise LicenseError("Danh sách thu hồi bị hỏng.")
    return payload


def http_request(method, url, headers=None, body=None, timeout=15):
    """Gọi HTTP đơn giản (urllib, theo proxy của máy). Trả về (mã trạng thái, nội dung bytes); lỗi mạng nêu OSError."""
    request = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": "HanaMedia", **(headers or {})})
    try:
        from .net import urlopen  # dự phòng chứng chỉ certifi khi kho chứng chỉ Windows thiếu gốc
        with urlopen(request, timeout=timeout) as response:
            return response.status, response.read(2_000_000)
    except urllib.error.HTTPError as error:
        return error.code, error.read(200_000)


def verify(token, trusted, depth=0):
    """Trả về nội dung key nếu hợp lệ. Key ký bằng khóa gốc (trusted: kid -> raw) hoặc ký bằng khóa của một máy được
    ủy quyền: khi đó key mang theo key của máy đó ("chain") và phải nằm trong giới hạn của nó (role không cao hơn,
    quyền là tập con, hạn không vượt quá). Nêu LicenseError."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    token = re.sub(r"\s+", "", str(token or ""))
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != PREFIX or len(token) > 40000:
        raise LicenseError("Key không đúng định dạng HANA1.")
    try:
        payload = json.loads(unb64(parts[1]))
        signature = unb64(parts[2])
    except (ValueError, TypeError):
        raise LicenseError("Key bị hỏng hoặc chép thiếu ký tự.") from None
    if not isinstance(payload, dict):
        raise LicenseError("Key bị hỏng.")
    public, parent = trusted.get(payload.get("kid")), None
    if not public and payload.get("chain") and depth < MAX_CHAIN:
        parent = verify(payload["chain"], trusted, depth + 1)
        for candidate in parent.get("delegates") or []:
            try:
                raw = unb64(candidate)
            except (ValueError, TypeError):
                continue
            if len(raw) == 32 and key_id(raw) == payload.get("kid"):
                public = raw
                break
    if not public:
        raise LicenseError("Key không do Reelix cấp (khóa ký không được tin cậy).")
    try:
        Ed25519PublicKey.from_public_bytes(public).verify(signature, f"{PREFIX}.{parts[1]}".encode())
    except InvalidSignature:
        raise LicenseError("Chữ ký key không hợp lệ (key đã bị sửa hoặc giả).") from None
    if parse_day(payload.get("expires"), None) is None:
        raise LicenseError("Key thiếu hoặc sai định dạng ngày hết hạn.")
    if parent is not None:
        if not set(parent.get("permissions") or []) & set(ISSUE_PERMISSIONS):
            raise LicenseError("Key do một tài khoản không có quyền cấp key tạo ra.")
        if ROLE_RANK.get(payload.get("role"), -1) < ROLE_RANK.get(parent.get("role"), 99):
            raise LicenseError("Key có role cao hơn người cấp.")
        if not set(payload.get("permissions") or []) <= set(parent.get("permissions") or []):
            raise LicenseError("Key có quyền vượt quá quyền của người cấp.")
        parent_exp = parse_day(parent.get("expires"), None)
        child_exp = parse_day(payload.get("expires"), None)
        if not parent_exp or not child_exp or child_exp > parent_exp:
            raise LicenseError("Key có hạn dùng vượt quá hạn của người cấp.")
        payload = {**payload, "issued_by": parent.get("name"), "issued_by_role": parent.get("role"),
                   "chain_ids": [*(parent.get("chain_ids") or []), parent.get("id")]}
    return payload


def clean_record(data):
    """Kiểm tra dữ liệu tài khoản bản quyền từ giao diện."""
    name = re.sub(r"\s+", " ", str(data.get("name") or "")).strip()[:80]
    email = str(data.get("email") or "").strip().lower()[:120]
    if not name:
        raise LicenseError("Nhập tên tài khoản.")
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise LicenseError("Email không hợp lệ.")
    role = data.get("role")
    if role not in ROLES:
        raise LicenseError("Role không hợp lệ.")
    permissions = data.get("permissions")
    if permissions is None:
        permissions = ROLE_DEFAULTS[role]
    if not isinstance(permissions, list) or any(p not in PERMISSIONS for p in permissions):
        raise LicenseError("Quyền không hợp lệ.")
    permissions = list(dict.fromkeys(permissions))
    if sum(p in SKILL_ROLE_PERMISSIONS for p in permissions) > 1:
        raise LicenseError("Chỉ chọn một vai trò AI Skill Center cho mỗi tài khoản.")
    entries = data.get("devices") or []
    if isinstance(entries, str):
        entries = [d for d in re.split(r"[\s,;]+", entries) if d]
    devices, delegates, full = [], [], []
    for entry in entries:
        code, _, public = str(entry).strip().partition(".")
        code = code.upper()
        if not MACHINE.match(code) or (public and not PUBLIC.match(public)):
            raise LicenseError("Mã máy phải là chuỗi khách gửi, dạng XXXX-XXXX-XXXX-XXXX.xxxxxxxx (tối đa 20 máy).")
        devices.append(code)
        full.append(f"{code}.{public}" if public else code)
        if public:
            delegates.append(public)
    for public in data.get("delegates") or []:
        if not PUBLIC.match(str(public)):
            raise LicenseError("Mã máy không hợp lệ.")
        delegates.append(str(public))
    if len(devices) > 20:
        raise LicenseError("Tối đa 20 máy cho một tài khoản.")
    quota = data.get("quota") or 0
    if type(quota) is not int or not 0 <= quota <= 10_000_000:
        raise LicenseError("Quota phải là số video từ 0 (không giới hạn) trở lên.")
    return {"name": name, "email": email, "role": role, "permissions": sorted(set(permissions), key=PERMISSIONS.index),
            "devices": list(dict.fromkeys(full)), "delegates": list(dict.fromkeys(delegates)), "quota": quota}


def split_devices(entries):
    """Mã máy lưu như khách gửi ("CODE" hoặc "CODE.khóa"): tách thành (mã phần cứng, khóa công khai của máy)."""
    codes, delegates = [], []
    for entry in entries:
        code, _, public = str(entry).partition(".")
        codes.append(code)
        if public:
            delegates.append(public)
    return codes, delegates


def parse_day(value, fallback=None):
    try:
        return date.fromisoformat(str(value)) if value else fallback
    except ValueError:
        raise LicenseError("Ngày không hợp lệ (dạng YYYY-MM-DD).") from None


class LicenseManager:
    SCHEMA = """
    CREATE TABLE IF NOT EXISTS licenses (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL DEFAULT '', role TEXT NOT NULL,
        permissions TEXT NOT NULL, plan TEXT NOT NULL, start TEXT NOT NULL, expires TEXT NOT NULL,
        devices TEXT NOT NULL DEFAULT '[]', quota INTEGER NOT NULL DEFAULT 0, locked INTEGER NOT NULL DEFAULT 0,
        token TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS license_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, license_id TEXT NOT NULL, at REAL NOT NULL, action TEXT NOT NULL,
        plan TEXT NOT NULL DEFAULT '', expires TEXT NOT NULL DEFAULT '', amount INTEGER NOT NULL DEFAULT 0,
        actor TEXT NOT NULL DEFAULT 'Super Admin', detail TEXT NOT NULL DEFAULT '');
    CREATE INDEX IF NOT EXISTS license_events_at ON license_events(at);
    CREATE TABLE IF NOT EXISTS license_revoked (id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', at REAL NOT NULL);
    """

    def __init__(self, store, data, trusted=None, today=None, clock=time.time, revocation=None, http=None):
        """trusted: khóa công khai gốc được tin cậy. Mặc định: danh sách gắn cứng, chỉ áp dụng cho bản app đã đóng gói
        (.exe phát cho khách); chạy từ mã nguồn thì chưa khóa (ai có mã nguồn cũng sửa được phần kiểm tra)."""
        self.store = store
        self.usage_lock = threading.Lock()
        self.dir = Path(data) / "license"
        self.today = today or date.today
        self.clock = clock
        if trusted is None:
            trusted = license_trust.TRUSTED_KEYS if frozen() else []
        self.trusted = {key_id(unb64(k)): unb64(k) for k in trusted}
        # Nơi đăng danh sách thu hồi: {"repo","branch","file"}; trống = không kiểm tra online (chạy từ mã nguồn).
        if revocation is None:
            revocation = license_trust.REVOCATION if frozen() else {}
        self.revocation = revocation or {}
        self.http = http or http_request
        self.sleep = time.sleep
        with store.connect() as db:
            db.executescript(self.SCHEMA)
        self.apply_price_list()
        with store.connect() as db:
            columns = {row["name"] for row in db.execute("PRAGMA table_info(licenses)")}
            if "delegates" not in columns:
                db.execute("ALTER TABLE licenses ADD COLUMN delegates TEXT NOT NULL DEFAULT '[]'")
            if "short_code" not in columns:
                db.execute("ALTER TABLE licenses ADD COLUMN short_code TEXT NOT NULL DEFAULT ''")
            if "update_token" not in columns:
                db.execute("ALTER TABLE licenses ADD COLUMN update_token TEXT NOT NULL DEFAULT ''")
            for row in db.execute("SELECT id FROM licenses WHERE update_token=''").fetchall():
                db.execute("UPDATE licenses SET update_token=? WHERE id=?", (new_update_token(), row["id"]))

    PRICE_MIGRATION = "license_prices_v1"

    def apply_price_list(self):
        """Một lần khi cập nhật: đặt lại số tiền của MỌI lần tạo / gia hạn gói 1 tháng (599.000đ) và 1 năm (1.599.000đ) theo bảng giá mới,
        để doanh thu hiện tại khớp giá niêm yết. Gói dùng thử và 3 năm giữ nguyên."""
        if self.store.setting(self.PRICE_MIGRATION):
            return 0
        changed = 0
        with self.store.connect() as db:
            for plan, price in PLAN_PRICES.items():
                if price:
                    changed += db.execute("UPDATE license_events SET amount=? WHERE plan=? AND action IN ('create','renew')"
                                          " AND amount!=?", (price, plan, price)).rowcount
        self.store.save_setting(self.PRICE_MIGRATION, {"at": int(time.time()), "changed": changed})
        return changed

    # ---- khóa của máy ------------------------------------------------------------------------------------------
    @property
    def key_file(self):
        return self.dir / "signing.key"

    @staticmethod
    def read_key(path):
        try:
            raw = unb64(path.read_text().strip())
            return raw if len(raw) == 32 else None
        except (OSError, ValueError):
            return None

    def write_key(self, path):
        """Tạo khóa mới; không ghi đè khóa đã có (nêu FileExistsError). Ghi file tạm rồi mới đặt tên thật để luồng khác
        không bao giờ đọc phải file rỗng / ghi dở."""
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        raw = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                          serialization.NoEncryption())
        self.dir.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(b64(raw))
        try:
            os.link(temp, path)  # nguyên tử, lỗi nếu khóa đã tồn tại
        except FileExistsError:
            raise
        except OSError:  # hệ thống file không hỗ trợ hard link
            if path.exists():
                raise FileExistsError(path) from None
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return raw

    def signing_key(self):
        """Khóa ký GỐC của Super Admin (chỉ có trên máy Super Admin)."""
        return self.read_key(self.key_file)

    def device_key(self):
        """Khóa riêng của máy này, tự tạo; dùng khi máy được cấp quyền quản lý (cấp key cho người dưới)."""
        path = self.dir / "device.key"
        raw = self.read_key(path)
        if raw:
            return raw
        with _KEY_LOCK:
            raw = self.read_key(path)
            if raw:
                return raw
            try:
                return self.write_key(path)
            except FileExistsError:
                return self.read_key(path)

    def device_public(self):
        return b64(public_from_private(self.device_key()))

    def request_code(self):
        """Mã máy gửi cho người bán: mã phần cứng + khóa công khai riêng của máy."""
        return f"{machine_code()}.{self.device_public()}"

    def init_signing_key(self):
        if self.enforced():
            raise LicenseError("App đã gắn khóa Super Admin. Chỉ máy Super Admin cấp quyền; máy này nhận key.")
        if self.signing_key():
            raise LicenseError("Máy này đã có khóa Super Admin. Không tạo lại để khỏi làm hỏng các key đã cấp.")
        self.write_key(self.key_file)
        self.audit("init_signing", "Tạo khóa ký Super Admin trên máy này")
        return self.public_key()

    def public_key(self):
        raw = self.signing_key()
        return b64(public_from_private(raw)) if raw else None

    def issuer_trusted(self):
        """Khóa ký gốc trên máy này có nằm trong danh sách gắn cứng của app không (tức là Super Admin thật)."""
        raw = self.signing_key()
        return bool(raw) and key_id(public_from_private(raw)) in self.trusted

    # ---- trạng thái bản quyền của máy này ------------------------------------------------------------------------
    def enforced(self):
        return bool(self.trusted)

    def clock_ok(self):
        """Phát hiện chỉnh lùi đồng hồ máy để kéo dài hạn dùng."""
        now = self.clock()
        seen = float(self.store.setting("license_clock", 0) or 0)
        if now + 86400 < seen:
            return False
        if now > seen + 3600:
            self.store.save_setting("license_clock", now)
        return True

    def license_status(self):
        """Trạng thái của key đã kích hoạt trên máy này (kèm nội dung key nếu hợp lệ)."""
        machine = machine_code()
        token = self.store.setting("license_token")
        if not token:
            return {"state": "missing", "allowed": [], "message": "Chưa kích hoạt bản quyền. Dán key để dùng tool."}, None
        try:
            payload = verify(token, self.trusted)
        except LicenseError as error:
            return {"state": "invalid", "allowed": [], "message": str(error)}, None
        info = {"id": payload.get("id"), "name": payload.get("name"), "email": payload.get("email"),
                "role": payload.get("role"), "plan": payload.get("plan"), "start": payload.get("start"),
                "expires": payload.get("expires"), "quota": payload.get("quota", 0), "used": self.used(payload.get("id")),
                "permissions": payload.get("permissions", []), "issued_by": payload.get("issued_by"),
                "issued": int(payload.get("issued") or 0),
                "beacon": bool(payload.get("beacon"))}
        if payload.get("devices") and machine not in payload["devices"]:
            return {**info, "state": "wrong_device", "allowed": [],
                    "message": "Key không cấp cho máy này. Gửi mã máy của máy này cho người bán."}, payload
        if not self.clock_ok():
            return {**info, "state": "clock", "allowed": [],
                    "message": "Đồng hồ máy bị chỉnh lùi. Chỉnh lại ngày giờ đúng."}, payload
        revoked = self.revoked_reason(payload)
        if revoked:
            return {**info, **revoked, "allowed": []}, payload
        today = self.today()
        try:
            start = parse_day(payload.get("start"), today)
            expires = parse_day(payload.get("expires"), None)
        except LicenseError as error:
            return {**info, "state": "invalid", "allowed": [], "message": str(error)}, payload
        if expires is None:
            return {**info, "state": "invalid", "allowed": [],
                    "message": "Key thiếu ngày hết hạn hợp lệ."}, payload
        if today < start:
            return {**info, "state": "not_started", "allowed": [],
                    "message": f"Bản quyền bắt đầu từ {start:%d/%m/%Y}."}, payload
        if today > expires:
            return {**info, "state": "expired", "allowed": [],
                    "message": f"Bản quyền đã hết hạn ngày {expires:%d/%m/%Y}. Liên hệ để gia hạn."}, payload
        days = (expires - today).days
        return {**info, "state": "expiring" if days < 7 else "active", "days_left": days,
                "allowed": [p for p in payload.get("permissions", []) if p in PERMISSIONS],
                "message": f"Còn {days + 1} ngày (hết hạn {expires:%d/%m/%Y})."}, payload

    def issuer_context(self):
        """Máy này có cấp key được không: 'root' (khóa gốc), 'delegate' (được cấp quyền quản lý) hoặc None."""
        if not self.enforced():
            raw = self.signing_key()
            return {"mode": "root", "raw": raw, "chain": None, "limits": None} if raw else None
        if self.issuer_trusted():
            return {"mode": "root", "raw": self.signing_key(), "chain": None, "limits": None}
        status, payload = self.license_status()
        if not payload or status["state"] not in ("active", "expiring"):
            return None
        permissions = set(payload.get("permissions") or [])
        if not permissions & set(ISSUE_PERMISSIONS) or self.device_public() not in (payload.get("delegates") or []):
            return None
        return {"mode": "delegate", "raw": self.device_key(), "chain": self.store.setting("license_token"),
                "limits": {"role": payload["role"], "permissions": permissions, "expires": payload["expires"],
                           "can_create": "create_users" in permissions, "can_renew": "renew" in permissions,
                           "name": payload.get("name")}}

    def status(self):
        base = {"enforced": self.enforced(), "machine": machine_code(), "request_code": self.request_code(),
                "issuer_trusted": self.issuer_trusted(), "public_key": self.public_key()}
        if not self.enforced():
            status = {"state": "not_enforced", "allowed": list(PERMISSIONS),
                      "message": "Chưa bật khóa bản quyền: tool chạy đầy đủ chức năng."}
        elif self.issuer_trusted():
            status = {"state": "owner", "role": "super_admin", "allowed": list(PERMISSIONS), "name": "Super Admin",
                      "message": "Máy Super Admin: toàn quyền."}
        else:
            status, _ = self.license_status()
        context = self.issuer_context()
        rev = self.store.setting("license_rev", {}) or {}
        return {**base, **status, "issuer": bool(context), "issuer_mode": context["mode"] if context else None,
                "online_check": bool(self.revocation_url()) and status["state"] not in ("owner", "not_enforced"),
                "checked_at": rev.get("ok_at"), "check_error": rev.get("error") or "",
                "updated_at": self.store.setting("license_updated_at"), "update_note": self.store.setting("license_update_note") or ""}

    def allows(self, permission):
        return permission in self.status()["allowed"]

    def check(self, permission):
        status = self.status()
        if permission not in status["allowed"]:
            reason = status["message"] if status["state"] not in ("active", "expiring", "owner", "not_enforced") \
                else f"Tài khoản không có quyền \"{PERMISSION_NAMES[permission]}\"."
            raise PermissionError(reason)
        return status

    def fetch_short(self, code):
        """Mã ngắn → key đầy đủ: tải bản mã hóa trên kho GitHub rồi giải mã bằng chính mã."""
        from cryptography.fernet import Fernet, InvalidToken
        r = self.revocation
        if not r.get("repo") or not r.get("branch"):
            raise LicenseError("Bản app này chưa hỗ trợ mã kích hoạt ngắn. Dán key đầy đủ HANA1.….")
        path, key = short_secret(code)
        code_, raw = self.http("GET", f"https://raw.githubusercontent.com/{r['repo']}/{r['branch']}/{path}", {}, None)
        if code_ == 404:
            raise LicenseError("Không tìm thấy mã kích hoạt. Kiểm tra lại mã; mã vừa tạo cần 1–2 phút mới dùng được.")
        if code_ != 200:
            raise LicenseError("Không tải được key (mạng/VPN?). Thử lại hoặc dán key đầy đủ HANA1.….")
        try:
            return Fernet(key).decrypt(raw.strip()).decode()
        except (InvalidToken, ValueError):
            raise LicenseError("Mã kích hoạt không đúng.") from None

    def activate(self, token):
        if not self.enforced():
            raise LicenseError("App này chưa gắn khóa công khai Reelix nên chưa cần kích hoạt.")
        short = normalize_short(token)
        if short:
            token = self.fetch_short(short)
        payload = verify(token, self.trusted)
        if payload.get("devices") and machine_code() not in payload["devices"]:
            raise LicenseError("Key không cấp cho máy này. Gửi mã máy của máy này cho người bán.")
        if parse_day(payload.get("expires"), None) is None:
            raise LicenseError("Key thiếu ngày hết hạn hợp lệ.")
        now = self.clock()
        self.store.save_setting("license_token", re.sub(r"\s+", "", token))
        # Chỉ ghi thời điểm kích hoạt lần đầu cho mỗi license_id: kích hoạt lại cùng key khi mất mạng KHÔNG reset hạn offline.
        activations = dict(self.store.setting("license_activations", {}) or {})
        lic_id = str(payload.get("id") or "")
        if lic_id and lic_id not in activations:
            activations[lic_id] = now
            self.store.save_setting("license_activations", activations)
            self.store.save_setting("license_activated_at", now)
        elif not lic_id and not self.store.setting("license_activated_at"):
            self.store.save_setting("license_activated_at", now)
        if self.revocation_url():
            self.check_revocations()
        return self.status()

    def deactivate(self):
        self.store.save_setting("license_token", None)

    # ---- thu hồi online (máy khách) ------------------------------------------------------------------------------
    def revocation_url(self):
        r = self.revocation
        if not r.get("repo") or not r.get("branch") or not r.get("file"):
            return ""
        return f"https://raw.githubusercontent.com/{r['repo']}/{r['branch']}/{r['file']}"

    def revoked_reason(self, payload):
        """Key (hoặc người cấp key) nằm trong danh sách thu hồi, hoặc quá lâu không kiểm tra được."""
        if not self.revocation_url():
            return None
        state = self.store.setting("license_rev", {}) or {}
        ids = set(state.get("ids") or [])
        if payload.get("id") in ids:
            return {"state": "revoked", "message": "Bản quyền này đã bị thu hồi. Liên hệ người bán."}
        if ids & set(payload.get("chain_ids") or []):
            return {"state": "revoked", "message": "Đại lý cấp key cho bạn đã bị thu hồi. Liên hệ người bán."}
        activations = self.store.setting("license_activations", {}) or {}
        lic_id = str(payload.get("id") or "")
        first_activated = float(activations.get(lic_id) or self.store.setting("license_activated_at", 0) or 0)
        ok_at = float(state.get("ok_at") or 0)
        reference = max(ok_at, first_activated)
        if not reference or self.clock() - reference > GRACE_DAYS * 86400:
            return {"state": "offline",
                    "message": f"Cần kết nối mạng để kiểm tra bản quyền (quá {GRACE_DAYS} ngày chưa kiểm tra được). "
                               "Kết nối mạng rồi bấm “Kiểm tra lại”."}
        return None

    def needs_check(self):
        if not self.revocation_url() or not self.enforced() or self.issuer_trusted() or not self.store.setting("license_token"):
            return False
        state = self.store.setting("license_rev", {}) or {}
        wait = RETRY_INTERVAL if state.get("error") else CHECK_INTERVAL
        return self.clock() - float(state.get("tried_at") or 0) >= wait

    def check_revocations(self):
        """Tải danh sách thu hồi đã ký. Trả về trạng thái kiểm tra (không nêu lỗi mạng)."""
        url = self.revocation_url()
        if not url:
            return {"ok": False, "error": "Bản app này không kiểm tra thu hồi online."}
        state = dict(self.store.setting("license_rev", {}) or {})
        now = self.clock()
        state["tried_at"] = now
        try:
            code, body = self.http("GET", f"{url}?t={int(now)}", {"Cache-Control": "no-cache"})
            if code == 404 and not state.get("seq"):
                state.update(ids=[], seq=0, ok_at=now, error="")  # Super Admin chưa thu hồi key nào
            elif code != 200:
                raise LicenseError(f"Máy chủ trả mã {code}.")
            else:
                payload = verify_revocations(body.decode("utf-8", "replace"), self.trusted)
                if payload["seq"] < int(state.get("seq") or 0):
                    raise LicenseError("Danh sách thu hồi cũ hơn bản đã có.")
                state.update(ids=[str(i) for i in payload["ids"]][:100000], seq=payload["seq"], ok_at=now, error="")
        except (OSError, LicenseError, ValueError) as error:
            state["error"] = str(error)[:200] or "Không kết nối được."
        self.store.save_setting("license_rev", state)
        updated = self.check_update() if not state["error"] else None
        return {"ok": not state["error"], "error": state["error"], "checked_at": state.get("ok_at"), "updated": updated}

    def check_update(self):
        """Tải key mới nhất của tài khoản này (Super Admin vừa gia hạn / đổi role / đổi quyền) và thay key cũ.
        Key mới dùng kênh v2 (utok bí mật 256-bit, tách biệt khỏi license_id). Key cũ chưa có utok thử kênh v1 một lần
        để tự nâng cấp sang key mới có utok."""
        from cryptography.fernet import Fernet, InvalidToken
        token = self.store.setting("license_token")
        r = self.revocation
        if not token or not r.get("repo") or not r.get("branch"):
            return None
        try:
            current = verify(token, self.trusted)
        except LicenseError:
            return None
        utok = str(current.get("utok") or "").strip()
        try:
            path, key = update_channel_secret(utok) if utok else legacy_update_secret(current.get("id"))
        except LicenseError:
            return None
        try:
            code, raw = self.http("GET", f"https://raw.githubusercontent.com/{r['repo']}/{r['branch']}/{path}?t={int(self.clock())}",
                                  {"Cache-Control": "no-cache"}, None)
            if code != 200:
                return None
            fresh = Fernet(key).decrypt(raw.strip()).decode()
            payload = verify(fresh, self.trusted)
        except (OSError, LicenseError, InvalidToken, ValueError):
            return None
        if payload.get("id") != current.get("id") or int(payload.get("issued") or 0) <= int(current.get("issued") or 0):
            return None
        if payload.get("devices") and machine_code() not in payload["devices"]:
            return None
        if parse_day(payload.get("expires"), None) is None:
            return None
        self.store.save_setting("license_token", re.sub(r"\s+", "", fresh))
        self.store.save_setting("license_updated_at", self.clock())
        changes = []
        if payload.get("expires") != current.get("expires"):
            changes.append(f"hạn mới {date.fromisoformat(payload['expires']):%d/%m/%Y}")
        if payload.get("role") != current.get("role"):
            changes.append(f"role {ROLE_NAMES.get(payload.get('role'), payload.get('role'))}")
        if sorted(payload.get("permissions") or []) != sorted(current.get("permissions") or []):
            changes.append("quyền mới")
        message = "Đã tự cập nhật bản quyền" + (": " + ", ".join(changes) if changes else "") + "."
        self.store.save_setting("license_update_note", message)
        return message

    # ---- quota video ---------------------------------------------------------------------------------------------
    def used(self, license_id):
        return int((self.store.setting("license_usage", {}) or {}).get(license_id or "", 0))

    def reserve_jobs(self, count):
        """Trừ quota video khi thêm prompt. Không giới hạn nếu quota = 0 hoặc chưa bật bản quyền."""
        status = self.status()
        if status["state"] in ("not_enforced", "owner") or not status.get("quota"):
            return None
        with self.usage_lock:
            usage = self.store.setting("license_usage", {}) or {}
            used = int(usage.get(status["id"], 0))
            if used + count > status["quota"]:
                raise PermissionError(f"Hết quota video: đã dùng {used}/{status['quota']}. Liên hệ để nâng quota.")
            usage[status["id"]] = used + count
            self.store.save_setting("license_usage", usage)
        return status["id"]

    def refund_jobs(self, license_id, count):
        if not license_id:
            return
        with self.usage_lock:
            usage = self.store.setting("license_usage", {}) or {}
            usage[license_id] = max(0, int(usage.get(license_id, 0)) - count)
            self.store.save_setting("license_usage", usage)

    # ---- sổ bản quyền (máy cấp key) ------------------------------------------------------------------------------
    def require_issuer(self):
        context = self.issuer_context()
        if not context:
            raise LicenseError("Máy này không có quyền cấp key.")
        return context

    def check_limits(self, limits, role, permissions, expires, action):
        """Máy được ủy quyền chỉ cấp trong phạm vi của chính nó."""
        if not limits:
            return
        if action == "create" and not limits["can_create"]:
            raise LicenseError("Tài khoản của bạn không có quyền tạo tài khoản con.")
        if action == "renew" and not limits["can_renew"]:
            raise LicenseError("Tài khoản của bạn không có quyền gia hạn.")
        if role is not None and ROLE_RANK[role] < ROLE_RANK[limits["role"]]:
            raise LicenseError(f"Bạn chỉ cấp được role từ {ROLE_NAMES[limits['role']]} trở xuống.")
        if permissions is not None and not set(permissions) <= limits["permissions"]:
            raise LicenseError("Bạn chỉ cấp được những quyền mà tài khoản của bạn có.")
        if expires is not None and expires.isoformat() > limits["expires"]:
            raise LicenseError(f"Hạn tối đa bạn cấp được là {date.fromisoformat(limits['expires']):%d/%m/%Y} "
                               "(ngày hết hạn bản quyền của bạn).")

    def actor(self, context):
        return "Super Admin" if context["mode"] == "root" else (context["limits"].get("name") or "Đại lý")

    def audit(self, action, detail, license_id=""):
        with self.store.connect() as db:
            db.execute("INSERT INTO license_events(license_id,at,action,detail) VALUES(?,?,?,?)",
                       (license_id, self.clock(), action, detail[:500]))

    def issue(self, db, row, context):
        update_token = (row["update_token"] if "update_token" in row.keys() else "") or ""
        if not update_token:
            update_token = new_update_token()
            db.execute("UPDATE licenses SET update_token=? WHERE id=?", (update_token, row["id"]))
        payload = {"v": 2, "kid": key_id(public_from_private(context["raw"])), "id": row["id"], "name": row["name"],
                   "email": row["email"], "role": row["role"], "permissions": json.loads(row["permissions"]),
                   "plan": row["plan"], "start": row["start"], "expires": row["expires"],
                   "devices": split_devices(json.loads(row["devices"]))[0],
                   "delegates": split_devices(json.loads(row["devices"]))[1],
                   "quota": row["quota"], "issued": int(self.clock()), "utok": update_token}
        if context["chain"]:
            payload["chain"] = context["chain"]
        if context["mode"] == "root":
            beacon = self.beacon_keys.public_info()
            if beacon:  # máy khách gửi nhịp tim (đã mã hóa) về bảng theo dõi của Super Admin
                payload["beacon"] = beacon
        token = sign(context["raw"], payload)
        db.execute("UPDATE licenses SET token=?,updated=? WHERE id=?", (token, self.clock(), row["id"]))
        return token

    def save_account(self, data):
        """Tạo mới (không có id) hoặc sửa tài khoản. Trả về (bản ghi, key mới)."""
        context = self.require_issuer()
        record = clean_record(data)
        now = self.clock()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if data.get("id"):
                row = db.execute("SELECT * FROM licenses WHERE id=?", (str(data["id"]),)).fetchone()
                if not row:
                    raise LicenseError("Không tìm thấy tài khoản.")
                plan = data.get("plan") or row["plan"]
                if plan not in PLANS:
                    raise LicenseError("Chọn gói dùng thử 2 ngày, 1 tháng, 1 năm hoặc 3 năm.")
                start = parse_day(data.get("start"), date.fromisoformat(row["start"]))
                expires = parse_day(data.get("expires"), date.fromisoformat(row["expires"]))
                if expires < start:
                    raise LicenseError("Ngày hết hạn phải sau ngày bắt đầu.")
                if context["limits"] and expires.isoformat() > row["expires"] and not context["limits"]["can_renew"]:
                    raise LicenseError("Tài khoản của bạn không có quyền gia hạn (kéo dài ngày hết hạn).")
                self.check_limits(context["limits"], record["role"], record["permissions"], expires, "create")
                db.execute("""UPDATE licenses SET name=?,email=?,role=?,permissions=?,devices=?,delegates=?,quota=?,
                              plan=?,start=?,expires=?,updated=? WHERE id=?""",
                           (record["name"], record["email"], record["role"], json.dumps(record["permissions"]),
                            json.dumps(record["devices"]), json.dumps(record["delegates"]), record["quota"], plan,
                            start.isoformat(), expires.isoformat(), now, row["id"]))
                db.execute("INSERT INTO license_events(license_id,at,action,actor,detail) VALUES(?,?,?,?,?)",
                           (row["id"], now, "update", self.actor(context),
                            f"Sửa {record['name']}: role {ROLE_NAMES[record['role']]}, hạn {expires:%d/%m/%Y}"))
                license_id = row["id"]
            else:
                plan = data.get("plan")
                if plan not in PLANS:
                    raise LicenseError("Chọn gói dùng thử 2 ngày, 1 tháng, 1 năm hoặc 3 năm.")
                start = parse_day(data.get("start"), self.today())
                expires = parse_day(data.get("expires"), plan_end(start, plan))
                if expires < start:
                    raise LicenseError("Ngày hết hạn phải sau ngày bắt đầu.")
                self.check_limits(context["limits"], record["role"], record["permissions"], expires, "create")
                license_id = uuid.uuid4().hex[:16]
                db.execute("""INSERT INTO licenses(id,name,email,role,permissions,plan,start,expires,devices,delegates,
                              quota,update_token,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (license_id, record["name"], record["email"], record["role"],
                            json.dumps(record["permissions"]), plan, start.isoformat(), expires.isoformat(),
                            json.dumps(record["devices"]), json.dumps(record["delegates"]), record["quota"],
                            new_update_token(), now, now))
                db.execute("""INSERT INTO license_events(license_id,at,action,plan,expires,amount,actor,detail)
                              VALUES(?,?,?,?,?,?,?,?)""", (license_id, now, "create", plan, expires.isoformat(),
                                                           self.amount(data.get("amount"), plan), self.actor(context),
                                                           f"Tạo {record['name']} ({PLAN_NAMES[plan]})"))
            row = db.execute("SELECT * FROM licenses WHERE id=?", (license_id,)).fetchone()
            token = self.issue(db, row, context)
        return self.account(license_id), token

    @staticmethod
    def amount(value, plan=None):
        """Số tiền thu (VNĐ). Không nhập (None) thì lấy giá niêm yết của gói; nhập 0 là miễn phí."""
        if value is None:
            value = PLAN_PRICES.get(plan, 0)
        if type(value) is not int or not 0 <= value <= 10_000_000_000:
            raise LicenseError("Số tiền phải là số nguyên VNĐ.")
        return value

    def renew(self, license_id, plan, amount=None):
        """Gia hạn: cộng thêm gói vào ngày hết hạn hiện tại (hoặc từ hôm nay nếu đã hết hạn), cấp key mới."""
        context = self.require_issuer()
        if plan not in PLANS:
            raise LicenseError("Chọn gói dùng thử 2 ngày, 1 tháng, 1 năm hoặc 3 năm.")
        amount = self.amount(amount, plan)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM licenses WHERE id=?", (license_id,)).fetchone()
            if not row:
                raise LicenseError("Không tìm thấy tài khoản.")
            base = max(date.fromisoformat(row["expires"]) + timedelta(days=1), self.today())
            expires = plan_end(base, plan)
            self.check_limits(context["limits"], None, None, expires, "renew")
            db.execute("UPDATE licenses SET plan=?,expires=?,locked=0,updated=? WHERE id=?",
                       (plan, expires.isoformat(), self.clock(), license_id))
            db.execute("""INSERT INTO license_events(license_id,at,action,plan,expires,amount,actor,detail)
                          VALUES(?,?,?,?,?,?,?,?)""", (license_id, self.clock(), "renew", plan, expires.isoformat(),
                                                       amount, self.actor(context),
                                                       f"Gia hạn {row['name']} thêm {PLAN_NAMES[plan]}"))
            token = self.issue(db, db.execute("SELECT * FROM licenses WHERE id=?", (license_id,)).fetchone(), context)
            was_locked = bool(row["locked"])
        if was_locked:  # gia hạn tài khoản đã khóa = mở khóa: gỡ khỏi danh sách thu hồi
            self.after_change(context)
        return self.account(license_id), token

    def set_locked(self, license_id, locked):
        context = self.require_issuer()
        with self.store.connect() as db:
            row = db.execute("SELECT name,short_code,update_token FROM licenses WHERE id=?", (license_id,)).fetchone()
            if not row:
                raise LicenseError("Không tìm thấy tài khoản.")
            db.execute("UPDATE licenses SET locked=?,updated=? WHERE id=?", (int(bool(locked)), self.clock(), license_id))
            db.execute("INSERT INTO license_events(license_id,at,action,actor,detail) VALUES(?,?,?,?,?)",
                       (license_id, self.clock(), "lock" if locked else "unlock", self.actor(context),
                        ("Khóa " if locked else "Mở khóa ") + row["name"]))
        if locked and context["mode"] == "root":
            # Khi khóa tài khoản: xóa mọi bản sao mã hóa của key trên kho công khai (cả v2, mã ngắn và v1 cũ)
            self.remove_short(row["short_code"])
            if row["update_token"]:
                self.remove_file(update_channel_secret(row["update_token"])[0])
            self.remove_file(legacy_update_secret(license_id)[0])
        return self.account(license_id), self.after_change(context)

    def delete_account(self, license_id):
        """Xóa tài khoản khỏi sổ. Máy Super Admin: key của tài khoản bị thu hồi vĩnh viễn (đăng lên danh sách)."""
        context = self.require_issuer()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT name,short_code,update_token FROM licenses WHERE id=?", (license_id,)).fetchone()
            if not row:
                raise LicenseError("Không tìm thấy tài khoản.")
            short, utok = row["short_code"], row["update_token"]
            db.execute("DELETE FROM licenses WHERE id=?", (license_id,))
            if context["mode"] == "root":
                db.execute("INSERT OR REPLACE INTO license_revoked(id,name,at) VALUES(?,?,?)",
                           (license_id, row["name"], self.clock()))
            db.execute("INSERT INTO license_events(license_id,at,action,actor,detail) VALUES(?,?,?,?,?)",
                       (license_id, self.clock(), "delete", self.actor(context), "Xóa " + row["name"]))
        self.remove_short(short)
        if utok:
            self.remove_file(update_channel_secret(utok)[0])
        self.remove_file(legacy_update_secret(license_id)[0])
        return self.after_change(context)

    def rotate_update_token(self, license_id, rotate_short=True):
        """Xoay vòng update_token (và mã ngắn) của một tài khoản: xóa file cũ trên kho công khai, cấp key mới và đăng lên kênh mới."""
        context = self.require_root()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM licenses WHERE id=?", (license_id,)).fetchone()
            if not row:
                raise LicenseError("Không tìm thấy tài khoản.")
            old_short, old_utok = row["short_code"], row["update_token"]
            fresh_utok = new_update_token()
            fresh_short = new_short_code() if rotate_short else old_short
            db.execute("UPDATE licenses SET update_token=?,short_code=?,updated=? WHERE id=?",
                       (fresh_utok, fresh_short, self.clock(), license_id))
            db.execute("INSERT INTO license_events(license_id,at,action,actor,detail) VALUES(?,?,?,?,?)",
                       (license_id, self.clock(), "rotate", self.actor(context), f"Xoay vòng khóa kênh cập nhật của {row['name']}"))
            updated_row = db.execute("SELECT * FROM licenses WHERE id=?", (license_id,)).fetchone()
            token = self.issue(db, updated_row, context)
        if old_utok:
            self.remove_file(update_channel_secret(old_utok)[0])
        self.remove_file(legacy_update_secret(license_id)[0])
        if rotate_short and old_short:
            self.remove_short(old_short)
        return self.account(license_id), token, self.share_code(license_id, token)

    # ---- đăng danh sách thu hồi (máy Super Admin) ------------------------------------------------------------------
    @property
    def token_file(self):
        return self.dir / "github.token"

    def publisher_token(self):
        try:
            return self.token_file.read_text().strip() or None
        except OSError:
            return None

    def set_publisher_token(self, token):
        """Lưu token GitHub (chỉ trên máy Super Admin, file riêng; không bao giờ trả về giao diện hay ghi log)."""
        context = self.require_issuer()
        if context["mode"] != "root":
            raise LicenseError("Chỉ máy Super Admin đăng danh sách thu hồi.")
        token = str(token or "").strip()
        if not token:
            self.token_file.unlink(missing_ok=True)
            return self.revocation_info()
        if not re.fullmatch(r"(ghp_|github_pat_)[A-Za-z0-9_]{20,250}", token):
            raise LicenseError("Token GitHub phải bắt đầu bằng github_pat_ hoặc ghp_.")
        self.dir.mkdir(parents=True, exist_ok=True)
        temp = self.token_file.with_suffix(".tmp")
        temp.unlink(missing_ok=True)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(token)
        os.replace(temp, self.token_file)
        self.audit("publisher", "Lưu token GitHub để đăng danh sách thu hồi")
        return self.publish()

    def revoked_ids(self):
        with self.store.connect() as db:
            ids = {r["id"] for r in db.execute("SELECT id FROM licenses WHERE locked=1")}
            ids |= {r["id"] for r in db.execute("SELECT id FROM license_revoked")}
        return sorted(ids)

    def revocation_list(self):
        """Danh sách thu hồi đã ký bằng khóa gốc (chuỗi HANAREV1.…)."""
        context = self.require_issuer()
        if context["mode"] != "root":
            raise LicenseError("Chỉ máy Super Admin ký danh sách thu hồi.")
        seq = max(int(self.clock() * 1000), int(self.store.setting("license_rev_published_seq", 0) or 0) + 1)
        self.store.save_setting("license_rev_published_seq", seq)
        ids = self.revoked_ids()
        payload = {"v": 1, "kid": key_id(public_from_private(context["raw"])), "seq": seq, "issued": int(self.clock()),
                   "ids": ids}
        return sign(context["raw"], payload, REV_PREFIX), len(ids)

    def after_change(self, context):
        """Sau khi khóa/mở khóa/xóa/gia hạn: máy Super Admin đăng lại danh sách thu hồi."""
        if context["mode"] != "root":
            return {"ok": False, "local": True,
                    "message": "Đã lưu trên máy bạn. Chỉ Super Admin thu hồi online được key đã cấp."}
        info = self.store.setting("license_rev_publish", {}) or {}
        self.store.save_setting("license_rev_publish", {**info, "pending": True})
        return self.publish()

    def github(self, method, path, token, body=None):
        code, raw = self.http(method, "https://api.github.com" + path,
                              {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                               "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json"},
                              json.dumps(body).encode() if body is not None else None)
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = {}
        return code, data if isinstance(data, dict) else {}

    def publish(self):
        """Đăng danh sách thu hồi lên GitHub (kho/nhánh/file trong license_trust.REVOCATION)."""
        context = self.require_issuer()
        if context["mode"] != "root":
            raise LicenseError("Chỉ máy Super Admin đăng danh sách thu hồi.")
        info = dict(self.store.setting("license_rev_publish", {}) or {})
        token, r = self.publisher_token(), self.revocation
        if not self.revocation_url():
            info.update(error="Bản app này chưa cấu hình nơi đăng danh sách thu hồi.")
        elif not token:
            info.update(error="Chưa nhập token GitHub nên chưa đăng được. Máy khách vẫn dùng được tới khi bạn đăng.")
        else:
            text, count = self.revocation_list()
            try:
                info.update(self.push_file(token, r, text, count), error="", pending=False, at=self.clock(), count=count)
            except (OSError, LicenseError) as error:
                info["error"] = str(error)[:300] or "Không kết nối được GitHub."
        self.store.save_setting("license_rev_publish", info)
        return self.revocation_info()

    def push_file(self, token, r, text, count):
        return self.push_path(token, r, r["file"], text, f"Cập nhật danh sách thu hồi bản quyền ({count} key)")

    def push_path(self, token, r, file, text, message, attempts=6):
        """Ghi một file lên kho. GitHub trả 409/422 khi nhánh vừa đổi (ghi nhiều file liền nhau) → đợi rồi thử lại
        với mã sha mới nhất."""
        last = None
        for attempt in range(attempts):
            try:
                return self._push_once(token, r, file, text, message)
            except _Conflict as conflict:
                last = conflict
                self.sleep(min(1.5 * (attempt + 1), 6))
        raise LicenseError(f"GitHub báo xung đột (mã {last.code}) khi ghi {file}; đã thử lại {attempts} lần. Bấm lại sau ít phút.")

    def _push_once(self, token, r, file, text, message):
        repo, branch = r["repo"], r["branch"]
        explain = {401: "Token GitHub sai hoặc đã hết hạn.",
                   403: f"Token không có quyền ghi (Contents: Read and write) vào kho {repo}.",
                   404: f"Token không truy cập được kho {repo}."}
        code, data = self.github("GET", f"/repos/{repo}/contents/{file}?ref={branch}&t={int(time.time() * 1000)}", token)
        sha = data.get("sha") if code == 200 else None
        if code == 404:
            code, _ = self.github("GET", f"/repos/{repo}/git/ref/heads/{branch}", token)
            if code == 404:  # lần đầu: tạo nhánh riêng cho danh sách thu hồi (không kích hoạt build app)
                code, repo_info = self.github("GET", f"/repos/{repo}", token)
                if code != 200:
                    raise LicenseError(explain.get(code, f"GitHub trả mã {code}."))
                code, ref = self.github("GET", f"/repos/{repo}/git/ref/heads/{repo_info.get('default_branch', 'main')}", token)
                if code != 200:
                    raise LicenseError(explain.get(code, f"GitHub trả mã {code}."))
                code, _ = self.github("POST", f"/repos/{repo}/git/refs", token,
                                      {"ref": f"refs/heads/{branch}", "sha": ref.get("object", {}).get("sha")})
                if code == 422:
                    raise _Conflict(code)  # nhánh vừa được tạo bởi lần ghi khác
                if code != 201:
                    raise LicenseError(explain.get(code, f"Không tạo được nhánh {branch} (mã {code})."))
        elif code != 200:
            raise LicenseError(explain.get(code, f"GitHub trả mã {code}."))
        body = {"message": message, "branch": branch, "content": base64.b64encode((text + "\n").encode()).decode()}
        if sha:
            body["sha"] = sha
        code, _ = self.github("PUT", f"/repos/{repo}/contents/{file}", token, body)
        if code in (409, 422):
            raise _Conflict(code)
        if code not in (200, 201):
            raise LicenseError(explain.get(code, f"GitHub trả mã {code} khi đăng danh sách."))
        return {"ok": True}

    def share_code(self, license_id, token):
        """Máy Super Admin có token GitHub: đăng key đã mã hóa, trả {"code", "error"} (mã giữ nguyên khi cấp lại key).
        Kênh tự cập nhật dùng update_token bí mật 256-bit (v2), KHÔNG dùng license_id công khai."""
        from cryptography.fernet import Fernet
        context = self.issuer_context()
        publisher = self.publisher_token()
        if not context or context["mode"] != "root" or not publisher or not self.revocation_url():
            return {"code": "", "error": "Mã ngắn chỉ tạo trên máy Super Admin đã lưu token GitHub. Gửi key đầy đủ."}
        with self.store.connect() as db:
            row = db.execute("SELECT short_code,update_token FROM licenses WHERE id=?", (license_id,)).fetchone()
            code = (row["short_code"] if row else "") or new_short_code()
            utok = (row["update_token"] if row else "") or new_update_token()
            db.execute("UPDATE licenses SET short_code=?,update_token=? WHERE id=?", (code, utok, license_id))
        path, key = short_secret(code)
        try:
            self.push_path(publisher, self.revocation, path, Fernet(key).encrypt(token.encode()).decode(),
                           "Cập nhật key bản quyền (mã hóa)")
            # kênh tự cập nhật v2: dùng utok bí mật 256-bit nằm trong payload đã ký, tách khỏi license_id công khai
            upath, ukey = update_channel_secret(utok)
            self.push_path(publisher, self.revocation, upath, Fernet(ukey).encrypt(token.encode()).decode(),
                           "Cập nhật key bản quyền v2 (mã hóa)")
        except (OSError, LicenseError) as error:
            return {"code": "", "error": "Chưa đăng được mã ngắn: " + (str(error)[:200] or "không kết nối được GitHub") +
                    ". Gửi key đầy đủ."}
        return {"code": code, "error": ""}

    def remove_short(self, code):
        """Xóa bản key mã hóa trên kho khi xóa tài khoản (không bắt buộc thành công; thu hồi vẫn chặn key)."""
        if code:
            self.remove_file(short_secret(code)[0])

    def remove_file(self, path):
        publisher = self.publisher_token()
        if not path or not publisher or not self.revocation_url():
            return
        r = self.revocation
        try:
            status, data = self.github("GET", f"/repos/{r['repo']}/contents/{path}?ref={r['branch']}", publisher)
            if status == 200 and data.get("sha"):
                self.github("DELETE", f"/repos/{r['repo']}/contents/{path}", publisher,
                            {"message": "Xóa key bản quyền đã xóa", "sha": data["sha"], "branch": r["branch"]})
        except OSError:
            pass

    def revocation_info(self):
        info = self.store.setting("license_rev_publish", {}) or {}
        context = self.issuer_context()
        root = bool(context) and context["mode"] == "root"
        return {"enabled": bool(self.revocation_url()), "can_publish": root, "has_token": root and bool(self.publisher_token()),
                "repo": self.revocation.get("repo"), "branch": self.revocation.get("branch"), "url": self.revocation_url(),
                "published_at": info.get("at"), "count": info.get("count", 0), "pending": bool(info.get("pending")),
                "error": info.get("error") or "", "revoked": len(self.revoked_ids()) if root else None}

    def account(self, license_id):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM licenses WHERE id=?", (license_id,)).fetchone()
        return self.public_account(row)

    def public_account(self, row):
        today = self.today()
        expires = date.fromisoformat(row["expires"])
        days = (expires - today).days
        state = "locked" if row["locked"] else "expired" if days < 0 else "expiring" if days < 7 else "active"
        codes, delegates = split_devices(json.loads(row["devices"]))
        return {"id": row["id"], "name": row["name"], "email": row["email"], "role": row["role"],
                "permissions": json.loads(row["permissions"]), "plan": row["plan"], "start": row["start"],
                "expires": row["expires"], "devices": codes, "quota": row["quota"],
                "can_issue": bool(delegates) and bool(set(json.loads(row["permissions"])) & set(ISSUE_PERMISSIONS)),
                "device_codes": json.loads(row["devices"]),
                "state": state, "days_left": days, "token": row["token"], "short_code": row["short_code"]}

    # ---- bảng theo dõi máy khách online (runner/beacon.py) ------------------------------------------------------
    @property
    def beacon_keys(self):
        from .beacon import BeaconKeys
        return BeaconKeys(self.dir)

    def require_root(self):
        context = self.require_issuer()
        if context["mode"] != "root":
            raise LicenseError("Chỉ máy Super Admin xem được bảng máy khách online.")
        return context

    CUSTOMER_LICENSE_ROLES = ("user", "viewer")  # «khách»: User / Operator và Viewer / Support (không gồm nhân sự)

    def enable_beacon(self, relay=None, skill_role=None, progress=None):
        """Bật theo dõi: tạo khóa + kênh (một lần), cấp lại key cho mọi tài khoản có nhịp tim và đăng lên kênh tự cập
        nhật để máy khách tự nhận (không cần gửi key). Trả về {"count", "published", "error", "changed"}.

        skill_role (vd "skill_content"): trước khi cấp lại, đặt vai trò AI Skill Center này cho MỌI khách (role User /
        Viewer, chưa khóa) — bỏ vai trò AI Skill Center cũ của họ. Nhân sự (Manager, Admin) giữ nguyên.
        progress(done, total): gọi sau mỗi tài khoản đăng xong (chạy nền: mỗi key đăng lên GitHub mất vài giây)."""
        from .beacon import DEFAULT_RELAY
        context = self.require_root()
        if skill_role is not None and skill_role not in SKILL_ROLE_PERMISSIONS:
            raise LicenseError("Vai trò AI Skill Center không hợp lệ.")
        self.beacon_keys.create(relay or DEFAULT_RELAY)
        tokens, changed = [], 0
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if skill_role:
                marks = ",".join("?" * len(self.CUSTOMER_LICENSE_ROLES))
                for row in db.execute(f"SELECT id,name,permissions FROM licenses WHERE locked=0 AND role IN ({marks})",
                                      self.CUSTOMER_LICENSE_ROLES).fetchall():
                    old = json.loads(row["permissions"] or "[]")
                    perms = [p for p in old if p not in SKILL_ROLE_PERMISSIONS] + [skill_role]
                    if perms != old:
                        db.execute("UPDATE licenses SET permissions=?,updated=? WHERE id=?",
                                   (json.dumps(perms), self.clock(), row["id"]))
                        db.execute("INSERT INTO license_events(license_id,at,action,actor,detail) VALUES(?,?,?,?,?)",
                                   (row["id"], self.clock(), "update", self.actor(context),
                                    f"Đặt {PERMISSION_NAMES[skill_role]} cho {row['name']}"))
                        changed += 1
            for row in db.execute("SELECT * FROM licenses WHERE locked=0").fetchall():
                tokens.append((row["id"], self.issue(db, row, context)))
        published, error = 0, ""
        for done, (license_id, token) in enumerate(tokens, 1):
            result = self.share_code(license_id, token)
            if result["code"]:
                published += 1
            else:
                error = result["error"]
            if progress:
                progress(done, len(tokens))
        self.audit("beacon", f"Bật bảng theo dõi máy khách ({len(tokens)} tài khoản)" +
                   (f"; {PERMISSION_NAMES[skill_role]} cho {changed} khách" if skill_role else ""))
        return {"count": len(tokens), "published": published, "error": error, "changed": changed}

    def start_beacon(self, relay=None, skill_role=None):
        """Chạy enable_beacon NỀN (tránh hết giờ chờ khi có nhiều tài khoản); xem tiến độ bằng beacon_job()."""
        self.require_root()
        if skill_role is not None and skill_role not in SKILL_ROLE_PERMISSIONS:
            raise LicenseError("Vai trò AI Skill Center không hợp lệ.")
        with self.usage_lock:
            job = getattr(self, "_beacon_job", None)
            if job and job["running"]:
                return dict(job)
            job = self._beacon_job = {"running": True, "done": 0, "total": 0, "count": 0, "published": 0, "error": "",
                                      "changed": 0, "started": self.clock(), "finished": None}

        def progress(done, total):
            job.update(done=done, total=total)

        def work():
            try:
                job.update(self.enable_beacon(relay, skill_role, progress))
            except Exception as error:  # lỗi không làm sập luồng; báo ra bảng (không kèm token / khóa)
                job["error"] = str(error)[:300] if isinstance(error, LicenseError) else "Lỗi khi đăng lại key."
            finally:
                job.update(running=False, finished=self.clock())
        threading.Thread(target=work, daemon=True, name="license-beacon").start()
        return dict(job)

    def beacon_job(self):
        job = getattr(self, "_beacon_job", None)
        return dict(job) if job else {"running": False}

    def beacon_info(self):
        data = self.beacon_keys.load()
        return {"enabled": bool(data), "relay": data["relay"] if data else ""}

    def clients(self):
        """Danh sách máy khách đã gửi nhịp tim trong 12 giờ gần nhất (máy Super Admin)."""
        from .beacon import collect
        self.require_root()
        data = self.beacon_keys.load()
        if not data:
            return {"enabled": False, "clients": [], "error": ""}
        try:
            rows = collect(self.http, data)
        except OSError as error:
            return {"enabled": True, "clients": [], "error": str(error)[:200] or "Không kết nối được trạm chuyển tin."}
        with self.store.connect() as db:
            names = {r["id"]: r["name"] for r in db.execute("SELECT id,name FROM licenses")}
        for row in rows:
            row["account"] = names.get(row.get("id")) or row.get("name") or "?"
        return {"enabled": True, "clients": rows, "error": ""}

    def beacon_target(self):
        """Máy khách: kênh nhịp tim ghi trong key đang dùng (None nếu key không có / không hợp lệ)."""
        token = self.store.setting("license_token")
        if not token or not self.enforced() or self.issuer_trusted():
            return None, None
        try:
            payload = verify(token, self.trusted)
        except LicenseError:
            return None, None
        beacon = payload.get("beacon")
        if not isinstance(beacon, dict) or not all(isinstance(beacon.get(k), str) for k in ("url", "topic", "pub")):
            return None, payload
        if not beacon["url"].startswith("https://"):
            return None, payload
        return beacon, payload

    def dashboard(self):
        """Dữ liệu trang quản lý (máy Super Admin hoặc máy được cấp quyền quản lý)."""
        context = self.require_issuer()
        with self.store.connect() as db:
            accounts = [self.public_account(r) for r in db.execute("SELECT * FROM licenses ORDER BY created")]
            events = [dict(r) for r in db.execute("""SELECT e.*,l.name FROM license_events e LEFT JOIN licenses l
                                                     ON l.id=e.license_id ORDER BY e.at DESC LIMIT 200""")]
            revenue = [dict(r) for r in db.execute("""SELECT strftime('%Y-%m',at,'unixepoch','localtime') AS month,
                       SUM(amount) AS total, COUNT(*) AS count FROM license_events WHERE amount>0
                       GROUP BY month ORDER BY month DESC LIMIT 24""")]
        stats = {"total": len(accounts), "admins": sum(a["role"] in ("super_admin", "admin") for a in accounts),
                 "expiring": sum(a["state"] == "expiring" for a in accounts),
                 "active": sum(a["state"] in ("active", "expiring") for a in accounts),
                 "revenue": sum(r["total"] for r in revenue)}
        limits = context["limits"]
        scope = {"mode": context["mode"], "roles": [r for r in ROLES if not limits or ROLE_RANK[r] >= ROLE_RANK[limits["role"]]],
                 "permissions": list(PERMISSIONS) if not limits else [p for p in PERMISSIONS if p in limits["permissions"]],
                 "max_expires": limits["expires"] if limits else None,
                 "role": limits["role"] if limits else "super_admin",
                 "can_create": True if not limits else limits["can_create"],
                 "can_renew": True if not limits else limits["can_renew"]}
        return {"beacon": self.beacon_info() if context["mode"] == "root" else None,
                "accounts": accounts, "events": events, "revenue": revenue, "stats": stats, "scope": scope,
                "revocation": self.revocation_info()}
