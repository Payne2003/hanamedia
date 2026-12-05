"""Cầu nối app ↔ máy chủ bán proxy (proxy_store_server). Chạy trong app.py (chỉ loopback); giao diện Qt gọi /api/proxy-store/*.

* Địa chỉ cửa hàng: setting "proxy_store_url" — bắt buộc https:// (trừ http://127.0.0.1 / localhost để thử nghiệm).
* Token phiên khách / seller: KeyVault "_proxy_store" — không bao giờ trả về giao diện, không vào log.
* Giá, tồn kho, trạng thái đơn: lấy từ server; app không tự tính hay tự đánh dấu "đã trả tiền".
* Proxy đã mua được đồng bộ vào "Proxy của tôi" (ProxyProfiles.add_purchased; mật khẩu vào KeyVault).
"""
import json
import secrets
import time
from urllib.parse import quote, urlsplit

SETTING = "proxy_store_url"
SECRETS = "_proxy_store"


class StoreClientError(Exception):
    def __init__(self, message, status=400, extra=None):
        super().__init__(message)
        self.status, self.extra = status, extra or {}


def check_url(url):
    url = str(url or "").strip().rstrip("/")
    if not url:
        return ""
    parts = urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise StoreClientError("Địa chỉ cửa hàng phải là https:// (chỉ cho http với 127.0.0.1 khi thử nghiệm).")
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise StoreClientError("Địa chỉ cửa hàng không hợp lệ.")
    return url


class ProxyStoreClient:
    def __init__(self, store, vault, profiles, license_token, http=None, clock=time.time):
        from .license import http_request
        self.store, self.vault, self.profiles = store, vault, profiles
        self.license_token = license_token  # hàm trả key bản quyền đang dùng trên máy (hoặc None)
        self.http, self.clock = http or http_request, clock

    # ---- cấu hình ----
    def url(self):
        return self.store.setting(SETTING) or ""

    def configure(self, url):
        url = check_url(url)
        if url != self.url():
            self.store.save_setting(SETTING, url)
            self.vault.save_private_record(SECRETS, {})  # đổi cửa hàng: bỏ phiên cũ
        return self.public()

    def _secrets(self):
        return self.vault.private_record(SECRETS) or {}

    def _save(self, **values):
        data = {**self._secrets(), **values}
        self.vault.save_private_record(SECRETS, {k: v for k, v in data.items() if v})

    def public(self):
        s = self._secrets()
        now = self.clock()
        return {"configured": bool(self.url()), "url": self.url(), "customer": s.get("customer_name") or "",
                "logged_in": bool(s.get("customer") and s.get("customer_exp", 0) > now),
                "seller": bool(s.get("seller") and s.get("seller_exp", 0) > now),
                "has_license": bool(self.license_token())}

    # ---- HTTP ----
    def _request(self, method, path, body=None, role=None):
        base = self.url()
        if not base:
            raise StoreClientError("Chưa cấu hình địa chỉ cửa hàng proxy.", 409)
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if role:
            token = self._secrets().get(role)
            if not token:
                raise StoreClientError("Cần đăng nhập cửa hàng." if role == "customer" else "Cần đăng nhập quản trị bán hàng.", 401)
            headers["Authorization"] = "Bearer " + token
        try:
            status, raw = self.http(method, base + path, headers, json.dumps(body).encode() if body is not None else None)
        except OSError:
            raise StoreClientError("Không kết nối được máy chủ cửa hàng. Kiểm tra mạng / địa chỉ.", 502) from None
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            raise StoreClientError("Máy chủ cửa hàng trả dữ liệu không hợp lệ.", 502) from None
        if status == 401 and role:
            self._save(**{role: "", role + "_exp": 0})
        if status >= 400 or not isinstance(data, dict) or data.get("ok") is False:
            message = str(data.get("error") or "Máy chủ cửa hàng báo lỗi.") if isinstance(data, dict) else "Lỗi cửa hàng."
            extra = {k: v for k, v in data.items() if k in ("total_vnd", "available")} if isinstance(data, dict) else {}
            raise StoreClientError(message[:300], status if status >= 400 else 502, extra)
        return data

    # ---- khách ----
    def health(self):
        return self._request("GET", "/v1/health")

    def catalog(self):
        data = self._request("GET", "/v1/catalog")
        return {"products": data.get("products") or [], "sandbox": bool(data.get("sandbox"))}

    def login(self):
        token = self.license_token()
        if not token:
            raise StoreClientError("Máy này chưa kích hoạt key bản quyền: cửa hàng dùng key để nhận diện khách.", 403)
        data = self._request("POST", "/v1/auth/license", {"license": token})
        self._save(customer=data["token"], customer_exp=self.clock() + int(data.get("expires_in") or 0) - 60,
                   customer_name=(data.get("customer") or {}).get("name") or "")
        return self.public()

    def _customer(self, method, path, body=None):
        if not self.public()["logged_in"]:
            self.login()
        return self._request(method, path, body, "customer")

    def orders(self):
        return self._customer("GET", "/v1/me/orders").get("orders") or []

    def create_order(self, items, expected_total=None, idempotency_key=None, renew_of=None):
        body = {"items": items, "idempotency_key": idempotency_key or secrets.token_hex(12)}
        if type(expected_total) is int:
            body["expected_total_vnd"] = expected_total
        if renew_of:
            body["renew_of"] = renew_of
        return self._customer("POST", "/v1/me/orders", body)["order"]

    def pay(self, order_id):
        return self._customer("POST", f"/v1/me/orders/{quote(order_id)}/pay", {})["order"]

    def cancel(self, order_id):
        return self._customer("POST", f"/v1/me/orders/{quote(order_id)}/cancel", {})["order"]

    def order(self, order_id):
        return self._customer("GET", f"/v1/me/orders/{quote(order_id)}")["order"]

    def entitlements(self):
        return self._customer("GET", "/v1/me/entitlements").get("entitlements") or []

    def sync(self):
        """Proxy đã mua → "Proxy của tôi". Chỉ lấy thông tin đăng nhập của proxy còn hiệu lực."""
        added = 0
        for ent in self.entitlements():
            if ent.get("status") != "active":
                self.profiles.mark_purchased(ent["id"], ent.get("expires"), ent.get("status"))
                continue
            cred = self._customer("POST", f"/v1/me/entitlements/{quote(ent['id'])}/credentials", {})["credentials"]
            self.profiles.add_purchased(ent["id"], cred["endpoint"], cred.get("username") or "", cred.get("password") or "",
                                        ent.get("name") or ent.get("sku") or "Proxy", float(cred.get("expires") or 0),
                                        ent.get("country") or "", ent.get("sku") or "")
            added += 1
        return {"synced": added}

    # ---- seller ----
    def seller_login(self, admin_token):
        admin_token = str(admin_token or "").strip()
        if len(admin_token) < 16:
            raise StoreClientError("Token quản trị không hợp lệ.")
        data = self._request("POST", "/v1/auth/seller", {"admin_token": admin_token})
        self._save(seller=data["token"], seller_exp=self.clock() + int(data.get("expires_in") or 0) - 60)
        return self.public()

    def seller_logout(self):
        self._save(seller="", seller_exp=0)
        return self.public()

    def admin(self, method, path, body=None):
        return self._request(method, "/v1/admin/" + path, body, "seller")
