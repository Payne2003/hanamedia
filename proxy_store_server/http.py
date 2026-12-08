"""API JSON /v1/* của máy chủ bán proxy. Chạy sau reverse proxy HTTPS (Caddy/nginx); tự nó chỉ nghe HTTP nội bộ.

Định danh: Authorization: Bearer <token phiên>. Token khách lấy qua POST /v1/auth/license (key bản quyền đã ký);
token seller qua POST /v1/auth/seller (token quản trị — server chỉ giữ SHA-256). Mọi quyền kiểm ở đây, không tin client.
"""
import json
import re
import threading
import time
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .auth import AuthError, admin_ok, license_identity
from .gateway import GatewayError
from .service import Conflict, StoreError

MAX_BODY = 256 * 1024


class RateLimit:
    def __init__(self, per_minute=120, clock=time.monotonic):
        self.per_minute, self.clock, self.hits, self.lock = per_minute, clock, {}, threading.Lock()

    def allow(self, key):
        now = self.clock()
        with self.lock:
            hits = [t for t in self.hits.get(key, []) if now - t < 60]
            if len(hits) >= self.per_minute:
                self.hits[key] = hits
                return False
            hits.append(now)
            self.hits[key] = hits
            if len(self.hits) > 10000:
                self.hits = {k: v for k, v in self.hits.items() if v and now - v[-1] < 60}
            return True


class StoreApp:
    """Gói cấu hình cho handler: service, tokens, khóa license tin cậy, SHA-256 token seller, môi trường."""
    def __init__(self, service, tokens, trusted_keys, admin_sha256, sandbox=True, rate=None,
                 trusted_proxies=("127.0.0.1", "::1"), revoked_ids=None):
        self.service, self.tokens, self.trusted_keys, self.admin_sha256 = service, tokens, trusted_keys, admin_sha256
        self.sandbox = sandbox
        self.rate = rate or RateLimit()
        self.auth_rate = RateLimit(per_minute=10)
        self.trusted_proxies = self._parse_trusted_proxies(trusted_proxies)
        self.revoked_ids = revoked_ids

    @staticmethod
    def _parse_trusted_proxies(entries):
        import ipaddress
        nets = []
        for raw in entries or ():
            text = str(raw or "").strip()
            if not text:
                continue
            try:
                nets.append(ipaddress.ip_network(text, strict=False))
            except ValueError:
                continue
        return tuple(nets)

    def is_trusted_proxy(self, ip_text):
        import ipaddress
        try:
            addr = ipaddress.ip_address(str(ip_text or "").strip())
        except ValueError:
            return False
        return any(addr in net for net in self.trusted_proxies)

    def current_revoked(self):
        if callable(self.revoked_ids):
            try:
                return set(self.revoked_ids())
            except Exception:
                return set()
        return set(self.revoked_ids or ())

    def payment_methods(self):
        """Danh sách phương thức thanh toán rõ ràng: tách biệt Sandbox / Production, khả dụng / chưa cấu hình / tạm khóa."""
        live = bool(getattr(self.service.gateway, "live", False))
        methods = []
        if self.sandbox and not live:
            methods.append({"id": "sandbox", "name": "Cổng SANDBOX (minh họa, không trừ tiền thật)",
                            "mode": "sandbox", "status": "available", "enabled": True})
        if live:
            methods.append({"id": str(getattr(self.service.gateway, "name", "live")),
                            "name": f"Cổng thanh toán {getattr(self.service.gateway, 'name', 'Production')}",
                            "mode": "production", "status": "available", "enabled": True})
        methods.append({"id": "bank", "name": "Chuyển khoản ngân hàng",
                        "mode": "production", "status": "unconfigured", "enabled": False})
        methods.append({"id": "wallet", "name": "Ví điện tử (MoMo / VNPay)",
                        "mode": "production", "status": "unconfigured", "enabled": False})
        return methods

    def server(self, host="127.0.0.1", port=8790):
        app = self

        class Handler(StoreHandler):
            store = app
        return ThreadingHTTPServer((host, port), Handler)


class StoreHandler(BaseHTTPRequestHandler):
    store = None
    server_version = "HanaProxyStore/1"
    sys_version = ""

    def log_message(self, fmt, *args):  # không ghi URL truy vấn / header (có thể chứa token)
        pass

    # ---- tiện ích ----
    def _client(self):
        """Nhận diện IP thật của client: CHỈ tin X-Forwarded-For / X-Real-IP khi kết nối đến từ reverse proxy tin cậy
        (ví dụ Caddy trên 127.0.0.1). Duyệt X-Forwarded-For từ phải sang trái để chống client giả mạo header."""
        import ipaddress
        peer = str(self.client_address[0] or "")
        if not self.store.is_trusted_proxy(peer):
            return peer
        xff = self.headers.get("X-Forwarded-For") or ""
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            for candidate in reversed(parts):
                try:
                    addr = ipaddress.ip_address(candidate)
                except ValueError:
                    continue
                if not self.store.is_trusted_proxy(str(addr)):
                    return str(addr)
        real_ip = (self.headers.get("X-Real-IP") or "").strip()
        if real_ip:
            try:
                return str(ipaddress.ip_address(real_ip))
            except ValueError:
                pass
        return peer

    def _send(self, code, data, content_type="application/json; charset=utf-8"):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, code, message, **extra):
        self._send(code, {"ok": False, "error": message, **extra})

    def _raw_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > MAX_BODY:
            raise StoreError("Yêu cầu quá lớn.")
        return self.rfile.read(length) if length else b""

    def _json(self):
        raw = self._raw_body()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            raise StoreError("Dữ liệu không phải JSON.") from None
        if not isinstance(data, dict):
            raise StoreError("Dữ liệu phải là object JSON.")
        return data

    def _identity(self, scope):
        header = self.headers.get("Authorization") or ""
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        data = self.store.tokens.verify(token)
        if data.get("scope") != scope:
            raise AuthError("Không đủ quyền.")
        if scope == "customer":
            sub = str(data.get("sub") or "")
            lic_id = sub[4:] if sub.startswith("lic:") else sub
            if lic_id and lic_id in self.store.current_revoked():
                raise AuthError("Key bản quyền đã bị thu hồi.")
        return data

    # ---- định tuyến ----
    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method):
        url = urlsplit(self.path)
        path, query = url.path.rstrip("/") or "/", parse_qs(url.query)
        if not self.store.rate.allow(self._client()):
            return self._error(429, "Quá nhiều yêu cầu. Thử lại sau ít phút.")
        try:
            return self._route(method, path, query)
        except AuthError as error:
            return self._error(401 if "đăng nhập" in str(error).lower() or "phiên" in str(error).lower() else 403, str(error))
        except GatewayError as error:
            return self._error(400, str(error))
        except Conflict as error:
            return self._error(409, str(error), **error.extra)
        except StoreError as error:
            return self._error(error.code, str(error))
        except Exception:  # không lộ stack / dữ liệu
            return self._error(500, "Lỗi máy chủ cửa hàng.")

    def _route(self, method, path, query):
        svc = self.store.service
        if method == "GET" and path == "/v1/health":
            return self._send(200, {"ok": True, "sandbox": self.store.sandbox, "live_payments": bool(svc.gateway.live),
                                    "payment_methods": self.store.payment_methods()})
        if method == "GET" and path == "/v1/catalog":
            return self._send(200, {"ok": True, "products": svc.catalog(), "sandbox": self.store.sandbox,
                                    "live_payments": bool(svc.gateway.live),
                                    "payment_methods": self.store.payment_methods()})
        if method == "POST" and path == "/v1/auth/license":
            if not self.store.auth_rate.allow("lic:" + self._client()):
                return self._error(429, "Thử đăng nhập quá nhiều lần.")
            body = self._json()
            license_id, name = license_identity(str(body.get("license") or ""), self.store.trusted_keys,
                                                revoked_ids=self.store.current_revoked)
            customer = "lic:" + license_id
            svc.ensure_customer(customer, name)
            return self._send(200, {"ok": True, "token": self.store.tokens.issue(customer, "customer", name),
                                    "customer": {"id": customer, "name": name}, "expires_in": self.store.tokens.ttl})
        if method == "POST" and path == "/v1/auth/seller":
            if not self.store.auth_rate.allow("seller:" + self._client()):
                return self._error(429, "Thử đăng nhập quá nhiều lần.")
            body = self._json()
            if not admin_ok(body.get("admin_token"), self.store.admin_sha256):
                raise AuthError("Token quản trị không đúng.")
            return self._send(200, {"ok": True, "token": self.store.tokens.issue("seller", "seller", "Chủ cửa hàng"),
                                    "expires_in": self.store.tokens.ttl})
        if method == "POST" and path == "/v1/payments/webhook":
            result = svc.webhook(self._raw_body(), {k: v for k, v in self.headers.items()})
            return self._send(200, {"ok": True, **result})
        if path.startswith("/sandbox/"):
            return self._sandbox(method, path)
        if path.startswith("/v1/me/"):
            return self._customer(method, path)
        if path.startswith("/v1/admin/"):
            return self._admin(method, path, query)
        return self._error(404, "Không có API này.")

    def _customer(self, method, path):
        me = self._identity("customer")["sub"]
        svc = self.store.service
        if method == "GET" and path == "/v1/me/orders":
            return self._send(200, {"ok": True, "orders": svc.orders(me)})
        if method == "GET" and path == "/v1/me/entitlements":
            return self._send(200, {"ok": True, "entitlements": svc.entitlements(me)})
        if method == "POST" and path == "/v1/me/orders":
            body = self._json()
            total = body.get("expected_total_vnd")
            order = svc.create_order(me, body.get("items"), body.get("idempotency_key"),
                                     total if type(total) is int else None, body.get("renew_of") or None)
            return self._send(200, {"ok": True, "order": order})
        match = re.fullmatch(r"/v1/me/orders/([A-Z0-9-]{4,40})(/pay|/cancel)?", path)
        if match:
            if method == "GET" and not match.group(2):
                return self._send(200, {"ok": True, "order": svc.order(me, match.group(1))})
            if method == "POST" and match.group(2) == "/pay":
                return self._send(200, {"ok": True, "order": svc.payment_session(me, match.group(1))})
            if method == "POST" and match.group(2) == "/cancel":
                return self._send(200, {"ok": True, "order": svc.cancel(me, match.group(1))})
        match = re.fullmatch(r"/v1/me/entitlements/([A-Z0-9-]{4,40})/credentials", path)
        if match and method == "POST":  # POST: không để thông tin đăng nhập nằm trong URL / cache
            return self._send(200, {"ok": True, "credentials": svc.credentials(me, match.group(1))})
        return self._error(404, "Không có API này.")

    def _admin(self, method, path, query):
        self._identity("seller")
        actor, svc = "seller", self.store.service
        if method == "GET" and path == "/v1/admin/report":
            return self._send(200, {"ok": True, "report": svc.report()})
        if method == "GET" and path == "/v1/admin/orders":
            return self._send(200, {"ok": True, "orders": svc.admin_orders((query.get("status") or [""])[0],
                                                                           (query.get("q") or [""])[0])})
        if method == "GET" and path == "/v1/admin/stock":
            return self._send(200, {"ok": True, "stock": svc.stock((query.get("sku") or [""])[0] or None)})
        if method == "GET" and path == "/v1/admin/audit":
            return self._send(200, {"ok": True, "audit": svc.audit_log()})
        if method == "POST" and path == "/v1/admin/products":
            return self._send(200, {"ok": True, "sku": svc.save_product(actor, self._json())})
        if method == "POST" and path == "/v1/admin/stock/import":
            body = self._json()
            return self._send(200, {"ok": True, **svc.import_stock(actor, str(body.get("sku") or ""), body.get("lines"))})
        if method == "POST" and path == "/v1/admin/stock/status":
            body = self._json()
            svc.set_stock_status(actor, str(body.get("id") or ""), body.get("status"))
            return self._send(200, {"ok": True})
        match = re.fullmatch(r"/v1/admin/orders/([A-Z0-9-]{4,40})/(retry|refund)", path)
        if match and method == "POST":
            if match.group(2) == "retry":
                return self._send(200, {"ok": True, **svc.retry_fulfillment(actor, match.group(1))})
            svc.request_refund(actor, match.group(1), self._json().get("reason"))
            return self._send(200, {"ok": True})
        return self._error(404, "Không có API này.")

    def _sandbox(self, method, path):
        """Trang thanh toán GIẢ LẬP. Chỉ có khi HANA_STORE_ENV=sandbox; tạo webhook ký bằng khóa sandbox."""
        gateway = self.store.service.gateway
        if not self.store.sandbox or gateway.live:
            return self._error(404, "Không có API này.")
        match = re.fullmatch(r"/sandbox/pay/(SBX-[0-9A-F]{16})(/confirm|/fail)?", path)
        if not match:
            return self._error(404, "Không có API này.")
        reference = match.group(1)
        with self.store.service.database.connect() as db:
            pay = db.execute("SELECT amount_vnd,currency,order_id,status FROM payments WHERE reference=?", (reference,)).fetchone()
        if not pay:
            return self._error(404, "Không có phiên thanh toán này.")
        if method == "GET" and not match.group(2):
            page = (f"<!doctype html><meta charset=utf-8><title>SANDBOX</title><body style='font-family:sans-serif;max-width:480px;"
                    f"margin:40px auto'><h2>MÔI TRƯỜNG MINH HỌA — không có giao dịch thật</h2><p>Đơn {escape(pay['order_id'])}: "
                    f"{pay['amount_vnd']:,} {escape(pay['currency'])}</p><form method=post action='/sandbox/pay/{reference}/confirm'>"
                    f"<button>Giả lập thanh toán thành công</button></form><form method=post action='/sandbox/pay/{reference}/fail'>"
                    f"<button>Giả lập thất bại</button></form></body>")
            return self._send(200, page.encode(), "text/html; charset=utf-8")
        if method == "POST" and match.group(2):
            kind = "payment.succeeded" if match.group(2) == "/confirm" else "payment.failed"
            body, headers = gateway.event(reference, pay["amount_vnd"], pay["currency"], kind)
            result = self.store.service.webhook(body, headers)
            return self._send(200, {"ok": True, "sandbox": True, **result})
        return self._error(404, "Không có API này.")
