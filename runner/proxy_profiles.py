"""Proxy của tôi: danh sách proxy cục bộ (tự nhập, đã mua ở Proxy Store, chuyển từ cấu hình cũ) + kiểm tra + áp dụng.

Ngữ nghĩa: proxy chung cho Chrome Muse ghi ở 3 khóa `muse_proxy` (Store), `_muse_proxy` (KeyVault) và
`muse_proxy_revision` (áp dụng cho các tài khoản để chế độ "Mặc định"). Ngoài ra mỗi tài khoản Muse có thể chọn
một proxy riêng từ danh sách này hoặc nhập proxy riêng trong mục Tài khoản Muse. Không tự xoay IP.

Bí mật: mật khẩu proxy nằm trong KeyVault (`_proxy_profiles`, đã mã hóa). Danh sách công khai chỉ có endpoint + tên đăng
nhập đã che; mật khẩu không bao giờ đi ra JSON, log hay tham số Chrome.
"""
import os
import re
import ssl
import threading
import time
import uuid
import urllib.error
import urllib.request
from urllib.parse import quote, urlsplit

from .muse import validate_proxy

SECRETS = "_proxy_profiles"
SETTING = "proxy_profiles"
SOURCES = {"manual": "Tự nhập", "store": "Đã mua", "migrated": "Cấu hình cũ"}
# Điểm kiểm tra cố định (HTTPS, xác minh TLS). Chủ máy đổi được bằng biến môi trường, không đổi được qua API.
DEFAULT_CHECK_URL = "https://www.gstatic.com/generate_204"
CHECK_TIMEOUT = 15
EXPIRING_DAYS = 5


class ProxyError(ValueError):
    pass


def check_url():
    url = os.environ.get("HANAMEDIA_PROXY_CHECK_URL", "").strip() or DEFAULT_CHECK_URL
    if urlsplit(url).scheme != "https":
        return DEFAULT_CHECK_URL
    return url


def redact_proxy_text(text, username="", password=""):
    """Che thông tin đăng nhập proxy trong thông báo lỗi / nhật ký (cả scheme://user:pass@host và IP:port:user:pass)."""
    out = str(text or "")
    out = re.sub(r"(https?|socks5)://([^:@/\s]+):([^@/\s]+)@", r"\1://***:***@", out, flags=re.I)
    out = re.sub(r"\b((?:\d{1,3}\.){3}\d{1,3}:\d{2,5}):([^:\s]+):(\S+)", r"\1:***:***", out)
    if password:
        out = out.replace(password, "•••")
    if username:
        out = out.replace(username, mask(username))
    return out


def parse_proxy(raw):
    """Nhận thống nhất định dạng proxy của app (đồng bộ frontend / backend / Chrome bridge):
    - 'IP:port:user:pass' (HTTP có xác thực; mật khẩu có thể chứa ':')
    - 'http://host:port' / 'https://host:port' / 'socks5://host:port' (không nhúng user:pass vào URL)
    Trả (endpoint_không_mật_khẩu, username, password)."""
    if not isinstance(raw, str):
        raise ProxyError("Địa chỉ proxy không hợp lệ.")
    raw = raw.strip()
    if not raw:
        raise ProxyError("Nhập proxy dạng IP:port:user:pass hoặc http://host:port.")
    if "://" not in raw:
        parts = raw.split(":", 3)
        if len(parts) == 4:
            host, port, username, password = parts
            try:
                endpoint = validate_proxy(f"http://{host}:{port}")
            except ValueError as error:
                raise ProxyError(str(error)) from None
            if not username or not password or any(ord(c) < 33 or ord(c) > 126 for c in username + password):
                raise ProxyError("Tên đăng nhập hoặc mật khẩu proxy không hợp lệ.")
            return endpoint, username, password
        raise ProxyError("Địa chỉ proxy không hợp lệ. Dùng dạng IP:port:user:pass hoặc http://host:port.")
    try:
        return validate_proxy(raw), "", ""
    except ValueError as error:
        raise ProxyError(str(error)) from None


def mask(username):
    if not username:
        return ""
    return username[:2] + "•" * max(3, min(8, len(username) - 2))


def apply_shared(store, vault, endpoint, username="", password=""):
    """Ghi proxy Muse dùng chung (giống POST /api/settings/muse-proxy). endpoint rỗng = dùng kết nối hệ thống."""
    record = {"endpoint": endpoint, "username": username, "password": password} if endpoint and username else None
    if record and urlsplit(endpoint).scheme != "http":
        raise ProxyError("Proxy có tên đăng nhập cần dùng HTTP.")
    vault.save_muse_proxy(record)
    store.save_setting("muse_proxy", endpoint or "")
    store.save_setting("muse_proxy_revision", uuid.uuid4().hex)


def http_check(endpoint, username, password, url=None, timeout=CHECK_TIMEOUT):
    """Gửi 1 yêu cầu HTTPS (xác minh TLS) tới điểm kiểm tra cố định QUA proxy. Trả {"ok", "ms", "status", "error"}.
    Chỉ HTTP proxy kiểm được (urllib không hỗ trợ proxy SOCKS5 / HTTPS)."""
    parsed = urlsplit(endpoint)
    if parsed.scheme != "http":
        return {"ok": None, "ms": None, "status": None,
                "error": f"Chưa kiểm tra được proxy {parsed.scheme.upper()} trong app (chỉ kiểm tra HTTP)."}
    auth = f"{quote(username, safe='')}:{quote(password, safe='')}@" if username else ""
    proxy_url = f"http://{auth}{parsed.hostname}:{parsed.port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"https": proxy_url, "http": proxy_url}),
                                         urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    started = time.monotonic()
    try:
        with opener.open(urllib.request.Request(url or check_url(), method="GET",
                                                headers={"User-Agent": "HanaMedia-proxy-check"}), timeout=timeout) as response:
            status = response.status
        return {"ok": 200 <= status < 400, "ms": round((time.monotonic() - started) * 1000), "status": status, "error": ""}
    except urllib.error.HTTPError as error:
        message = "Proxy yêu cầu đăng nhập / sai mật khẩu (407)." if error.code == 407 else f"Điểm kiểm tra trả mã {error.code}."
        return {"ok": False, "ms": None, "status": error.code, "error": message}
    except (urllib.error.URLError, OSError, ValueError) as error:
        reason = getattr(error, "reason", error)
        text = redact_proxy_text(reason, username, password)
        return {"ok": False, "ms": None, "status": None, "error": ("Không kết nối được qua proxy: " + text)[:200]}


class ProxyProfiles:
    def __init__(self, store, vault, clock=time.time, checker=http_check):
        self.store, self.vault, self.clock, self.checker = store, vault, clock, checker
        self.lock = threading.RLock()
        self.checking = set()

    # ---- lưu trữ ----
    def _meta(self):
        items = self.store.setting(SETTING, []) or []
        return [dict(i) for i in items if isinstance(i, dict) and i.get("id")]

    def _save_meta(self, items):
        self.store.save_setting(SETTING, items)

    def _secrets(self):
        return dict(self.vault.private_record(SECRETS) or {})

    def migrate(self):
        """Proxy đã cấu hình ở Cài đặt (bản cũ) vào danh sách một lần, không đổi kết nối đang dùng, không tạo trùng."""
        with self.lock:
            endpoint = self.store.setting("muse_proxy", "") or ""
            if not endpoint:
                return None
            record = self.vault.muse_proxy() or {}
            username = record.get("username", "") if record.get("endpoint") == endpoint else ""
            items, secrets = self._meta(), self._secrets()
            for item in items:
                if self._matches(item, secrets, endpoint, username):
                    return item["id"]
            pid = uuid.uuid4().hex[:12]
            items.append({"id": pid, "name": "Proxy đang dùng (từ Cài đặt)", "endpoint": endpoint, "source": "migrated",
                          "username_present": bool(username), "created": self.clock(), "expires": None, "check": None})
            if username:
                secrets[pid] ={"username": username, "password": record.get("password", "")}
                self.vault.save_private_record(SECRETS, secrets)
            self._save_meta(items)
            return pid

    # ---- công khai ----
    def configured(self):
        endpoint = self.store.setting("muse_proxy", "") or ""
        record = self.vault.muse_proxy() or {}
        return endpoint, (record.get("username", "") if record.get("endpoint") == endpoint else "")

    def _matches(self, item, secrets, endpoint, username):
        return item["endpoint"] == endpoint and secrets.get(item["id"], {}).get("username", "") == username

    def public(self, active_endpoint="", active_revision=""):
        """Danh sách cho giao diện (không có mật khẩu). active_*: proxy engine đang thật sự dùng (nạp lúc mở app)."""
        self.migrate()
        with self.lock:
            items, secrets = self._meta(), self._secrets()
            conf_endpoint, conf_user = self.configured()
            pending = bool(conf_endpoint or active_endpoint) and (
                self.store.setting("muse_proxy_revision", "") != active_revision or conf_endpoint != active_endpoint)
            now = self.clock()
            out = []
            for item in items:
                username = secrets.get(item["id"], {}).get("username", "")
                selected = bool(conf_endpoint) and self._matches(item, secrets, conf_endpoint, conf_user)
                expires = item.get("expires")
                if expires and expires < now:
                    status = "expired"
                elif selected and not pending:
                    status = "active"
                elif selected:
                    status = "pending"
                elif expires and expires - now < EXPIRING_DAYS * 86400:
                    status = "expiring"
                else:
                    status = "available"
                check = item.get("check") or None
                if item["id"] in self.checking:
                    check = {**(check or {}), "state": "checking"}
                out.append({"id": item["id"], "name": item.get("name") or item["endpoint"], "endpoint": item["endpoint"],
                            "scheme": urlsplit(item["endpoint"]).scheme.upper(), "source": item.get("source", "manual"),
                            "source_name": SOURCES.get(item.get("source"), "Tự nhập"), "auth": bool(username),
                            "username": mask(username), "created": item.get("created"), "expires": expires,
                            "country": item.get("country") or "", "plan": item.get("plan") or "",
                            "entitlement": item.get("entitlement") or "", "selected": selected, "status": status,
                            "check": check})
            return {"items": out, "configured": conf_endpoint, "pending": pending, "active": active_endpoint,
                    "check_url": check_url()}

    # ---- thay đổi ----
    def save(self, data):
        data = data if isinstance(data, dict) else {}
        name = re.sub(r"\s+", " ", str(data.get("name") or "")).strip()[:60]
        raw = data.get("proxy")
        with self.lock:
            items, secrets = self._meta(), self._secrets()
            pid = str(data.get("id") or "")
            current = next((i for i in items if i["id"] == pid), None) if pid else None
            if pid and not current:
                raise ProxyError("Không tìm thấy proxy.")
            if current and current.get("source") == "store" and raw:
                raise ProxyError("Proxy đã mua do cửa hàng bàn giao: chỉ đổi được tên.")
            if raw or not current:
                endpoint, username, password = parse_proxy(raw)
                for other in items:
                    if other["id"] != pid and self._matches(other, secrets, endpoint, username):
                        raise ProxyError("Proxy này đã có trong danh sách.")
            if current is None:
                pid = uuid.uuid4().hex[:12]
                current = {"id": pid, "source": "manual", "created": self.clock(), "expires": None, "check": None}
                items.append(current)
            if raw:
                current.update(endpoint=endpoint, username_present=bool(username), check=None)
                if username:
                    secrets[pid] = {"username": username, "password": password}
                else:
                    secrets.pop(pid, None)
                self.vault.save_private_record(SECRETS, secrets)
            current["name"] = name or current.get("name") or current["endpoint"]
            self._save_meta(items)
            return pid

    def add_purchased(self, entitlement, endpoint, username, password, name, expires, country="", plan=""):
        """Proxy cửa hàng đã bàn giao (sau khi máy chủ bán hàng xác nhận thanh toán). Cùng entitlement thì cập nhật."""
        endpoint = validate_proxy(endpoint)
        with self.lock:
            items, secrets = self._meta(), self._secrets()
            current = next((i for i in items if i.get("entitlement") == entitlement), None)
            if current is None:
                current = {"id": uuid.uuid4().hex[:12], "source": "store", "created": self.clock(), "check": None,
                           "entitlement": entitlement}
                items.append(current)
            current.update(endpoint=endpoint, username_present=bool(username), name=str(name)[:60], expires=expires,
                           country=str(country)[:40], plan=str(plan)[:80])
            if username:
                secrets[current["id"]] = {"username": username, "password": password}
            else:
                secrets.pop(current["id"], None)
            self.vault.save_private_record(SECRETS, secrets)
            self._save_meta(items)
            return current["id"]

    def mark_purchased(self, entitlement, expires=None, status="expired"):
        """Cửa hàng báo proxy đã hết hạn / bị thu hồi: giữ dòng (để gia hạn) nhưng bỏ mật khẩu đã lưu."""
        with self.lock:
            items, secrets = self._meta(), self._secrets()
            current = next((i for i in items if i.get("entitlement") == entitlement), None)
            if current is None:
                return None
            if expires:
                current["expires"] = min(float(expires), self.clock()) if status == "revoked" else float(expires)
            current["revoked"] = status == "revoked"
            if secrets.pop(current["id"], None) is not None:
                self.vault.save_private_record(SECRETS, secrets)
            self._save_meta(items)
            return current["id"]

    def resolve_profile(self, pid):
        """Trả về thông tin proxy (gồm username/password từ KeyVault) cho một profile ID dùng nội bộ ở Engine."""
        with self.lock:
            item = next((i for i in self._meta() if i["id"] == pid), None)
            if not item:
                return None
            secret = self._secrets().get(pid, {})
            expired = bool(item.get("expires") and float(item["expires"]) < self.clock())
            revoked = bool(item.get("revoked"))
            return {
                "id": item["id"],
                "name": item.get("name") or item["endpoint"],
                "endpoint": item["endpoint"],
                "username": secret.get("username", ""),
                "password": secret.get("password", ""),
                "expired": expired,
                "revoked": revoked,
            }

    def delete(self, pid):
        with self.lock:
            items, secrets = self._meta(), self._secrets()
            item = next((i for i in items if i["id"] == pid), None)
            if not item:
                raise ProxyError("Không tìm thấy proxy.")
            endpoint, username = self.configured()
            if endpoint and self._matches(item, secrets, endpoint, username):
                raise ProxyError("Proxy đang được chọn cho Muse. Chọn proxy khác hoặc «Dùng kết nối hệ thống» trước khi xóa.")
            # Chặn xóa nếu đang được gắn riêng cho một hoặc nhiều tài khoản Muse
            if hasattr(self.store, "accounts_using_proxy_profile"):
                in_use = self.store.accounts_using_proxy_profile(pid)
                if in_use:
                    names = ", ".join(in_use[:3]) + (f" (+{len(in_use) - 3})" if len(in_use) > 3 else "")
                    raise ProxyError(f"Proxy đang được gắn cho tài khoản Muse ({names}). Đổi proxy của tài khoản trước khi xóa.")
            self._save_meta([i for i in items if i["id"] != pid])
            if secrets.pop(pid, None) is not None:
                self.vault.save_private_record(SECRETS, secrets)

    def apply(self, pid, busy=False):
        """Chọn proxy này cho Muse. Ghi cấu hình chờ; engine áp dụng khi đóng / mở lại app."""
        with self.lock:
            item = next((i for i in self._meta() if i["id"] == pid), None)
            if not item:
                raise ProxyError("Không tìm thấy proxy.")
            if item.get("expires") and item["expires"] < self.clock():
                raise ProxyError("Proxy đã hết hạn. Gia hạn trước khi áp dụng.")
            secret = self._secrets().get(pid, {})
            apply_shared(self.store, self.vault, item["endpoint"], secret.get("username", ""), secret.get("password", ""))
        return {"restart": True, "busy": bool(busy)}

    def use_system(self):
        with self.lock:
            apply_shared(self.store, self.vault, "")
        return {"restart": True}

    def check(self, pid, wait=False):
        """Kiểm tra nền (không chặn giao diện). wait=True: chạy luôn (test)."""
        with self.lock:
            item = next((i for i in self._meta() if i["id"] == pid), None)
            if not item:
                raise ProxyError("Không tìm thấy proxy.")
            if pid in self.checking:
                return {"state": "checking"}
            self.checking.add(pid)
            secret = self._secrets().get(pid, {})

        def work():
            try:
                result = self.checker(item["endpoint"], secret.get("username", ""), secret.get("password", ""))
            except Exception:  # không để lỗi lạ làm sập luồng; không đưa chi tiết (có thể chứa thông tin xác thực)
                result = {"ok": False, "ms": None, "status": None, "error": "Lỗi khi kiểm tra proxy."}
            result = {"state": "ok" if result.get("ok") else ("untested" if result.get("ok") is None else "failed"),
                      "at": self.clock(), "ms": result.get("ms"), "error": str(result.get("error") or "")[:200]}
            with self.lock:
                items = self._meta()
                for i in items:
                    if i["id"] == pid:
                        i["check"] = result
                self._save_meta(items)
                self.checking.discard(pid)
        if wait:
            work()
        else:
            threading.Thread(target=work, daemon=True, name="proxy-check").start()
        return {"state": "checking"}
