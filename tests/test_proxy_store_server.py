"""Máy chủ bán proxy (SANDBOX): giữ kho nguyên tử, chống trùng đơn, webhook có chữ ký, phân quyền khách / seller.
Không có giao dịch thật: cổng là MockGateway; mọi proxy trong test là địa chỉ nội bộ giả."""
import hashlib
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from proxy_store_server.auth import AuthError, Tokens
from proxy_store_server.db import Database
from proxy_store_server.gateway import GatewayError, MockGateway
from proxy_store_server.http import StoreApp
from proxy_store_server.service import Conflict, NotFound, StoreError, StoreService
from runner.license import key_id, sign

PRODUCT = {"sku": "SG-DC-30", "name": "Singapore DC", "country": "SG", "country_name": "Singapore", "protocol": "http",
           "kind": "datacenter", "duration_days": 30, "price_vnd": 120000}


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        self.clock = Clock()
        self.gateway = MockGateway("sandbox-secret-0123456789")
        self.svc = StoreService(Database(Path(self.temp.name) / "s.db"), self.gateway, Fernet(Fernet.generate_key()),
                                clock=self.clock)
        self.svc.save_product("seller", PRODUCT)

    def stock(self, n, sku="SG-DC-30"):
        lines = "\n".join(f"10.1.0.{i}:3128:user{i}:pass{i}" for i in range(1, n + 1))
        return self.svc.import_stock("seller", sku, lines)

    def order(self, customer="lic:A", qty=1, key=None):
        return self.svc.create_order(customer, [{"sku": "SG-DC-30", "quantity": qty}], key or os.urandom(8).hex())

    def pay(self, order, amount=None, currency="VND", event_id=None):
        order = self.svc.payment_session(order["customer"], order["id"])
        ref = order["payment"]["reference"]
        body, headers = self.gateway.event(ref, order["total_vnd"] if amount is None else amount, currency, event_id=event_id)
        return self.svc.webhook(body, headers)["outcome"]

    def test_import_validates_dedupes_and_hides_secrets(self):
        result = self.svc.import_stock("seller", "SG-DC-30", "10.0.0.1:80:u:p\n10.0.0.1:80:u:other\nbad line\nsocks5://h:1")
        self.assertEqual((result["added"], result["duplicates"], len(result["errors"])), (1, 1, 2))
        dump = json.dumps(self.svc.stock()) + json.dumps(self.svc.report()) + json.dumps(self.svc.audit_log())
        self.assertNotIn('"p"', dump)
        with self.svc.database.connect() as db:
            secret = db.execute("SELECT secret_enc FROM stock_items").fetchone()[0]
        self.assertNotIn("password", secret)  # mã hóa Fernet, không phải JSON rõ
        self.assertEqual(json.loads(self.svc.cipher.decrypt(secret.encode())), {"username": "u", "password": "p"})

    def test_catalog_price_and_stock_come_from_server(self):
        self.stock(3)
        [product] = self.svc.catalog()
        self.assertEqual((product["price_vnd"], product["stock"], product["kind_name"]), (120000, 3, "Datacenter"))
        with self.assertRaises(Conflict):  # client gửi giá cũ
            self.svc.create_order("lic:A", [{"sku": "SG-DC-30", "quantity": 1}], "key-00000001", expected_total=1000)

    def test_idempotent_order_creation(self):
        self.stock(3)
        first = self.order(key="same-key-123")
        again = self.order(key="same-key-123")
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(self.svc.catalog()[0]["stock"], 2)

    def test_concurrent_orders_never_oversell(self):
        self.stock(5)
        results, errors = [], []

        def buy(i):
            try:
                results.append(self.order(customer=f"lic:{i}", qty=1))
            except Conflict:
                errors.append(i)
        threads = [threading.Thread(target=buy, args=(i,)) for i in range(20)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((len(results), len(errors)), (5, 15))
        with self.svc.database.connect() as db:
            reserved = db.execute("SELECT count(DISTINCT id), count(DISTINCT reserved_order) FROM stock_items "
                                  "WHERE status='reserved'").fetchone()
        self.assertEqual(tuple(reserved), (5, 5))

    def test_paid_order_is_delivered_and_only_owner_gets_credentials(self):
        self.stock(1)
        order = self.order()
        self.assertEqual(self.pay(order), "delivered")
        self.assertEqual(self.svc.order("lic:A", order["id"])["status"], "DELIVERED")
        [ent] = self.svc.entitlements("lic:A")
        self.assertEqual((ent["endpoint"], ent["status"]), ("http://10.1.0.1:3128", "active"))
        self.assertEqual(self.svc.credentials("lic:A", ent["id"])["password"], "pass1")
        with self.assertRaises(NotFound):
            self.svc.credentials("lic:B", ent["id"])
        with self.assertRaises(NotFound):
            self.svc.order("lic:B", order["id"])
        self.assertEqual(self.svc.report()["revenue_vnd"], 120000)

    def test_webhook_rejects_bad_signature_and_wrong_merchant(self):
        self.stock(1)
        order = self.svc.payment_session("lic:A", self.order()["id"])
        body, headers = self.gateway.event(order["payment"]["reference"], 120000)
        with self.assertRaises(GatewayError):
            self.svc.webhook(body, {"X-Sandbox-Signature": "0" * 64})
        with self.assertRaises(GatewayError):
            self.svc.webhook(body.replace(b"120000", b"120001"), headers)
        forged = MockGateway("another-secret-0000000")
        body, headers = forged.event(order["payment"]["reference"], 120000, merchant="HANA-SANDBOX")
        with self.assertRaises(GatewayError):
            self.svc.webhook(body, headers)
        body, headers = self.gateway.event(order["payment"]["reference"], 120000, merchant="OTHER")
        with self.assertRaises(GatewayError):
            self.svc.webhook(body, headers)
        self.assertEqual(self.svc.order("lic:A", order["id"])["status"], "PAYMENT_PENDING")
        self.assertEqual(self.svc.report()["revenue_vnd"], 0)

    def test_duplicate_webhook_is_ignored(self):
        self.stock(2)
        order = self.order()
        self.assertEqual(self.pay(order, event_id="evt_1"), "delivered")
        ref = self.svc.order("lic:A", order["id"])["payment"]["reference"]
        body, headers = self.gateway.event(ref, 120000, event_id="evt_1")
        self.assertEqual(self.svc.webhook(body, headers)["outcome"], "duplicate")
        body, headers = self.gateway.event(ref, 120000, event_id="evt_2")  # sự kiện khác cùng đơn: không cấp thêm
        self.assertEqual(self.svc.webhook(body, headers)["outcome"], "already_paid")
        self.assertEqual(len(self.svc.entitlements("lic:A")), 1)

    def test_wrong_amount_or_currency_goes_to_review(self):
        self.stock(2)
        order = self.order()
        self.assertEqual(self.pay(order, amount=1000), "amount_mismatch")
        self.assertEqual(self.svc.order("lic:A", order["id"])["status"], "PAYMENT_REVIEW")
        other = self.order()
        self.assertEqual(self.pay(other, currency="USD"), "amount_mismatch")
        self.assertEqual(self.svc.entitlements("lic:A"), [])
        self.assertEqual(self.svc.report()["revenue_vnd"], 0)

    def test_reservation_expires_and_late_payment_without_stock_needs_review(self):
        self.stock(1)
        order = self.svc.payment_session("lic:A", self.order()["id"])
        self.clock.now += 16 * 60
        self.assertEqual(self.svc.order("lic:A", order["id"])["status"], "EXPIRED")
        self.order(customer="lic:B")  # người khác giữ IP duy nhất
        body, headers = self.gateway.event(order["payment"]["reference"], 120000)
        self.assertEqual(self.svc.webhook(body, headers)["outcome"], "late_payment_review")
        self.assertEqual(self.svc.order("lic:A", order["id"])["status"], "PAYMENT_REVIEW")
        self.assertEqual(self.svc.entitlements("lic:A"), [])

    def test_out_of_order_refund_before_payment_is_ignored(self):
        self.stock(1)
        order = self.svc.payment_session("lic:A", self.order()["id"])
        ref = order["payment"]["reference"]
        body, headers = self.gateway.event(ref, 120000, kind="refund.succeeded")
        self.assertEqual(self.svc.webhook(body, headers)["outcome"], "ignored_refund")
        self.assertEqual(self.pay(order), "delivered")
        self.svc.request_refund("seller", order["id"], "Khách đổi ý")
        body, headers = self.gateway.event(ref, 120000, kind="refund.succeeded")
        self.assertEqual(self.svc.webhook(body, headers)["outcome"], "refunded")
        self.assertEqual(self.svc.entitlements("lic:A")[0]["status"], "revoked")
        self.assertEqual(self.svc.report()["revenue_vnd"], 0)

    def test_cancel_releases_stock_and_paid_order_cannot_be_cancelled(self):
        self.stock(1)
        order = self.order()
        self.svc.cancel("lic:A", order["id"])
        self.assertEqual(self.svc.catalog()[0]["stock"], 1)
        paid = self.order()
        self.pay(paid)
        with self.assertRaises(StoreError):
            self.svc.cancel("lic:A", paid["id"])

    def test_renewal_extends_same_proxy(self):
        self.stock(1)
        order = self.order()
        self.pay(order)
        [ent] = self.svc.entitlements("lic:A")
        renewal = self.svc.create_order("lic:A", None, "renew-key-0001", renew_of=ent["id"])
        self.assertEqual(self.pay(renewal), "delivered")
        [after] = self.svc.entitlements("lic:A")
        self.assertEqual(after["expires"] - ent["expires"], 30 * 86400)
        with self.assertRaises(NotFound):
            self.svc.create_order("lic:B", None, "renew-key-0002", renew_of=ent["id"])

    def test_sold_stock_cannot_be_disabled(self):
        self.stock(1)
        self.pay(self.order())
        [item] = self.svc.stock()
        with self.assertRaises(StoreError):
            self.svc.set_stock_status("seller", item["id"], "disabled")


class ServerFixture(unittest.TestCase):
    """Phân quyền qua HTTP: khách cần key bản quyền thật (đã ký); seller cần token quản trị; webhook cần chữ ký."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        self.root_key = Ed25519PrivateKey.generate()
        self.private_raw = self.root_key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                       serialization.NoEncryption())
        public = self.root_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.kid = key_id(public)
        self.gateway = MockGateway("sandbox-secret-0123456789")
        svc = StoreService(Database(Path(self.temp.name) / "s.db"), self.gateway, Fernet(Fernet.generate_key()))
        svc.save_product("seller", PRODUCT)
        svc.import_stock("seller", "SG-DC-30", "10.2.0.1:3128:u1:p1\n10.2.0.2:3128:u2:p2")
        self.admin_token = "admin-token-for-tests-only-0001"
        app = StoreApp(svc, Tokens("t" * 40), {self.kid: public}, hashlib.sha256(self.admin_token.encode()).hexdigest())
        self.server = app.server("127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def call(self, method, path, body=None, token=None, raw=None, headers=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        request = urllib.request.Request(self.base + path, data=data, method=method,
                                         headers={"Content-Type": "application/json", **(headers or {}),
                                                  **({"Authorization": "Bearer " + token} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def license(self, lid, expires="2099-01-01"):
        return sign(self.private_raw, {"kid": self.kid, "id": lid, "name": "Khách " + lid, "role": "user",
                                       "permissions": ["create_jobs"], "expires": expires})

    def login(self, lid):
        status, data = self.call("POST", "/v1/auth/license", {"license": self.license(lid)})
        self.assertEqual(status, 200, data)
        return data["token"]



class HttpTests(ServerFixture):
    def test_customer_auth_requires_signed_unexpired_license(self):
        self.assertEqual(self.call("POST", "/v1/auth/license", {"license": "HANA1.fake.fake"})[0], 403)
        self.assertEqual(self.call("POST", "/v1/auth/license", {"license": self.license("X", "2000-01-01")})[0], 403)
        forged = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                            serialization.NoEncryption())
        token = sign(forged, {"kid": self.kid, "id": "Y", "expires": "2099-01-01"})
        self.assertEqual(self.call("POST", "/v1/auth/license", {"license": token})[0], 403)
        self.assertEqual(self.call("GET", "/v1/me/orders")[0], 401)

    def test_customer_cannot_use_admin_or_see_other_orders(self):
        a, b = self.login("A"), self.login("B")
        self.assertEqual(self.call("GET", "/v1/admin/report", token=a)[0], 403)
        self.assertEqual(self.call("POST", "/v1/auth/seller", {"admin_token": "guess"})[0], 403)
        status, data = self.call("POST", "/v1/me/orders", {"items": [{"sku": "SG-DC-30", "quantity": 1}],
                                                           "idempotency_key": "http-key-0001"}, token=a)
        self.assertEqual(status, 200, data)
        oid = data["order"]["id"]
        self.assertEqual(self.call("GET", f"/v1/me/orders/{oid}", token=b)[0], 404)
        self.assertEqual(self.call("POST", f"/v1/me/orders/{oid}/pay", token=b)[0], 404)
        # tự gửi "paid" lên không có tác dụng: chỉ webhook ký đúng mới đổi trạng thái
        self.assertEqual(self.call("POST", "/v1/payments/webhook", {"type": "payment.succeeded"})[0], 400)
        self.assertEqual(self.call("GET", f"/v1/me/orders/{oid}", token=a)[1]["order"]["status"], "CREATED")

    def test_sandbox_checkout_flow_and_seller_report(self):
        a = self.login("A")
        _, data = self.call("POST", "/v1/me/orders", {"items": [{"sku": "SG-DC-30", "quantity": 1}],
                                                      "idempotency_key": "http-key-0002", "expected_total_vnd": 120000}, token=a)
        _, data = self.call("POST", f"/v1/me/orders/{data['order']['id']}/pay", token=a)
        url = data["order"]["payment"]["checkout_url"]
        status, result = self.call("POST", url + "/confirm", raw=b"")
        self.assertEqual((status, result["outcome"], result["sandbox"]), (200, "delivered", True))
        _, ents = self.call("GET", "/v1/me/entitlements", token=a)
        [ent] = ents["entitlements"]
        _, cred = self.call("POST", f"/v1/me/entitlements/{ent['id']}/credentials", token=a)
        self.assertEqual(cred["credentials"]["username"], "u1")
        _, seller = self.call("POST", "/v1/auth/seller", {"admin_token": self.admin_token})
        status, report = self.call("GET", "/v1/admin/report", token=seller["token"])
        self.assertEqual((status, report["report"]["revenue_vnd"], report["report"]["sandbox"]), (200, 120000, True))
        self.assertNotIn("p1", json.dumps(report))
        self.assertEqual(self.call("GET", "/v1/me/orders", token=seller["token"])[0], 403)


class ClientTests(ServerFixture):
    """App (ProxyStoreClient) ↔ máy chủ thật trên loopback: đăng nhập bằng key, mua, thanh toán SANDBOX, đồng bộ proxy."""
    def test_purchase_flow_syncs_into_my_proxies_without_leaking_secrets(self):
        from runner.ai_api import KeyVault
        from runner.proxy_profiles import ProxyProfiles
        from runner.proxy_store_client import ProxyStoreClient, StoreClientError, check_url
        from runner.store import Store
        root = Path(self.temp.name)
        store, vault = Store(root / "studio.sqlite3"), KeyVault(root / "data")
        profiles = ProxyProfiles(store, vault, checker=lambda *a: {"ok": True})
        key = self.license("C")
        client = ProxyStoreClient(store, vault, profiles, lambda: key)
        with self.assertRaises(StoreClientError):
            check_url("http://shop.example.com")
        client.configure(self.base)
        self.assertEqual(client.catalog()["products"][0]["price_vnd"], 120000)
        state = client.login()
        self.assertTrue(state["logged_in"])
        self.assertNotIn("hps1", json.dumps(state) + json.dumps(store.setting("proxy_store_url")))
        order = client.pay(client.create_order([{"sku": "SG-DC-30", "quantity": 1}], 120000)["id"])
        self.assertEqual(order["status"], "PAYMENT_PENDING")
        self.assertEqual(client.sync(), {"synced": 0})  # chưa trả tiền → chưa có proxy
        self.call("POST", order["payment"]["checkout_url"] + "/confirm", raw=b"")
        self.assertEqual(client.order(order["id"])["status"], "DELIVERED")
        self.assertEqual(client.sync(), {"synced": 1})
        [item] = profiles.public()["items"]
        self.assertEqual((item["source"], item["endpoint"], item["status"]), ("store", "http://10.2.0.1:3128", "available"))
        self.assertNotIn("p1", json.dumps(profiles.public()))
        self.assertEqual(vault.private_record("_proxy_profiles")[item["id"]]["password"], "p1")
        with self.assertRaises(StoreClientError) as caught:  # khách không có token seller
            client.admin("GET", "report")
        self.assertEqual(caught.exception.status, 401)
        with self.assertRaises(StoreClientError):
            client.seller_login("wrong-admin-token-xxxx")
        self.assertTrue(client.seller_login(self.admin_token)["seller"])
        self.assertEqual(client.admin("GET", "report")["report"]["revenue_vnd"], 120000)


class ConfigTests(unittest.TestCase):
    def test_live_mode_is_blocked_without_real_gateway(self):
        from proxy_store_server.__main__ import config_from_env
        env = {"HANA_STORE_TOKEN_SECRET": "x" * 40, "HANA_STORE_ADMIN_TOKEN_SHA256": "0" * 64,
               "HANA_STORE_LICENSE_KEYS": "k=AAAA", "HANA_STORE_SECRET_KEY": Fernet.generate_key().decode(),
               "HANA_STORE_ENV": "live"}
        with self.assertRaises(SystemExit) as caught:
            config_from_env(env)
        self.assertIn("BLOCKED", str(caught.exception))

    def test_tokens_reject_tampering(self):
        tokens = Tokens("s" * 40)
        token = tokens.issue("lic:A", "customer")
        head, body, mac = token.split(".")
        with self.assertRaises(AuthError):
            tokens.verify(f"{head}.{body}x.{mac}")
        with self.assertRaises(AuthError):
            Tokens("o" * 40).verify(token)


if __name__ == "__main__":
    unittest.main()
