"""Comprehensive regression, security, RBAC, concurrency, and DB integrity test suite for Phases 1-7."""
import http.client
import io
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _png_bytes(width=160, height=160):
    """Generate a valid minimal PNG image (meets >=128px Reference Studio requirement)."""
    import struct
    import zlib
    raw = b"".join(b"\x00" + b"\x80\x40\x20" * width for _ in range(height))
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class Critical03LauncherTests(unittest.TestCase):
    def test_windows_scripts_and_requirements_match_pyside6_architecture(self):
        req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("PySide6", req)
        self.assertIn("certifi", req)
        run_cmd = (ROOT / "CHAY_WINDOWS.cmd").read_text(encoding="utf-8")
        self.assertIn("desktop.py", run_cmd)
        self.assertNotIn("app.py", run_cmd)
        install_cmd = (ROOT / "CAI_DAT_WINDOWS.cmd").read_text(encoding="utf-8")
        self.assertIn("requirements.txt", install_cmd)
        self.assertIn("PySide6", install_cmd)
        app_src = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("webbrowser.open(server.origin)", app_src)


class Critical04MediaProtectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hana-c04-"))
        from runner.store import Store
        self.store = Store(self.tmp / "studio.sqlite3")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_scene_ref_and_reference_task_media_cannot_be_deleted_destructively(self):
        png = _png_bytes()
        item, _ = self.store.media.add_image(png, "scene_master.png")
        token = item["id"]
        proj_id = self.store.characters.create_project("Wildlife Test")
        self.store.characters.add_scenes(proj_id, [{"ordinal": 1, "code": "S01", "prompt": "Lion running"}])
        scene = self.store.characters.project(proj_id)["scenes"][0]
        self.store.references.add_scene_ref(scene["id"], token, origin="flow", prompt="Lion keyframe")

        with self.store.connect() as db:
            usage = self.store.media.usage(db, [token])[token]
        self.assertTrue(usage["scenes"])
        self.assertEqual(len(usage["scenes"]), 1)

        # Unconfirmed delete must raise MediaInUse and keep file on disk
        from runner.media import MediaInUse
        with self.assertRaises(MediaInUse):
            self.store.media.delete([token], confirmed=False)
        self.assertIsNotNone(self.store.image_file(token))

        # Confirmed delete must soft-hide (NOT delete file) while scene_refs still references it
        res = self.store.media.delete([token], confirmed=True)
        self.assertGreaterEqual(res["hidden"], 1)
        self.assertIsNotNone(self.store.image_file(token))

        # purge_hidden must NOT delete file while still referenced
        self.assertEqual(self.store.media.purge_hidden(), 0)
        self.assertIsNotNone(self.store.image_file(token))

        # restore() brings hidden media back into library
        restored = self.store.media.restore([token])
        self.assertGreaterEqual(restored["restored"], 1)
        self.assertEqual(len(self.store.media.list()["items"]), 1)

        # integrity_check passes cleanly
        report = self.store.media.integrity_check()
        self.assertTrue(report["ok"])


class High05RBACTests(unittest.TestCase):
    def test_centralized_authz_rules_for_claude_and_admin_endpoints(self):
        from runner import authz

        def make_lic(enforced=True, state="active", perms=(), owner=False, issuer=False):
            class FakeLic:
                def status(self):
                    return {"enforced": enforced, "state": state, "permissions": list(perms), "issuer": issuer}
                def issuer_context(self):
                    return {"mode": "root" if owner else "delegate"} if (owner or issuer) else None
                def allows(self, perm):
                    return owner or perm in perms
                def check(self, perm):
                    if not self.allows(perm):
                        raise PermissionError(f"Thiếu quyền {perm}")
            return FakeLic()

        # Viewer without permissions cannot call /api/claude/install, login, send, or open-chat
        viewer = make_lic(perms=("view_jobs",))
        for path in ("/api/claude/install", "/api/claude/login", "/api/claude/send", "/api/claude/open-chat"):
            with self.assertRaises(PermissionError, msg=f"{path} should be blocked for viewer"):
                authz.authorize(viewer, "POST", path)

        # User with create_jobs CAN send/open-chat, CANNOT install engine or access owner-only license endpoints
        user = make_lic(perms=("create_jobs",))
        authz.authorize(user, "POST", "/api/claude/send")
        authz.authorize(user, "POST", "/api/claude/open-chat")
        for path in ("/api/claude/install", "/api/claude/login", "/api/license/rotate", "/api/license/publish", "/api/voice/create"):
            with self.assertRaises(PermissionError, msg=f"{path} should be blocked for basic user"):
                authz.authorize(user, "POST", path)

        # Super Admin (owner) can access owner-only endpoints
        owner = make_lic(state="owner", owner=True, issuer=True)
        authz.authorize(owner, "POST", "/api/claude/install", is_owner=True)
        authz.authorize(owner, "POST", "/api/license/rotate", is_owner=True)
        authz.authorize(owner, "POST", "/api/voice/create", is_owner=True)


class High06To09ProxyStoreSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hana-ps-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_high06_trusted_proxy_client_ip_prevents_xff_spoofing(self):
        from proxy_store_server.http import StoreApp, StoreHandler

        app = StoreApp(None, None, [], "", trusted_proxies=("127.0.0.1", "::1"))

        def make_handler(peer, headers):
            h = StoreHandler.__new__(StoreHandler)
            h.store = app
            h.client_address = (peer, 54321)
            h.headers = headers
            return h

        # Direct untrusted peer attempting to spoof X-Forwarded-For must be ignored
        h1 = make_handler("203.0.113.55", {"X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(h1._client(), "203.0.113.55")
        # Trusted Caddy on loopback forwarding client chain: pick rightmost untrusted IP
        h2 = make_handler("127.0.0.1", {"X-Forwarded-For": "9.9.9.9, 198.51.100.22"})
        self.assertEqual(h2._client(), "198.51.100.22")

    def test_high07_atomic_fulfillment_rollback_and_idempotent_retry(self):
        from cryptography.fernet import Fernet
        from proxy_store_server.db import Database
        from proxy_store_server.gateway import MockGateway
        from proxy_store_server.service import StoreService

        db = Database(self.tmp / "store.sqlite3")
        gw = MockGateway("test-sandbox-secret-0123456789")
        svc = StoreService(db, gw, Fernet(Fernet.generate_key()))
        svc.save_product("admin", {"sku": "US-1M", "name": "US 1M", "country": "US", "country_name": "US",
                                   "protocol": "http", "kind": "datacenter", "duration_days": 30, "price_vnd": 50000})
        svc.import_stock("admin", "US-1M", "1.1.1.1:8080:u:p:with:colon\n2.2.2.2:8080:u2:p2")
        svc.ensure_customer("cust1", "Alice")
        # Duplicate SKU in same order must aggregate quantity cleanly
        order = svc.create_order("cust1", [{"sku": "US-1M", "quantity": 1}, {"sku": "US-1M", "quantity": 1}], "idem-12345678")
        self.assertEqual(order["total_vnd"], 100000)
        order = svc.payment_session("cust1", order["id"])
        # Simulate one stock item disappearing/disabled before fulfillment -> atomic rollback to paid_pending_fulfillment with 0 entitlements
        with db.connect() as conn:
            conn.execute("UPDATE stock_items SET status='disabled' WHERE endpoint='http://2.2.2.2:8080'")
        body, headers = gw.event(order["payment"]["reference"], 100000, "VND", event_id="evt-1")
        svc.webhook(body, headers)
        self.assertEqual(svc.order("cust1", order["id"])["status"], "FULFILLMENT_FAILED")
        self.assertEqual(len(svc.entitlements("cust1")), 0)
        # Re-stock and retry fulfillment -> succeeds atomically with exactly 2 entitlements, idempotent on second retry
        svc.import_stock("admin", "US-1M", "3.3.3.3:8080:u3:p3")
        svc.retry_fulfillment("admin", order["id"])
        self.assertEqual(svc.order("cust1", order["id"])["status"], "DELIVERED")
        self.assertEqual(len(svc.entitlements("cust1")), 2)
        # Second retry must refuse re-delivery and duplicate webhook must be idempotent (still 2 entitlements)
        from proxy_store_server.service import StoreError
        with self.assertRaises(StoreError):
            svc.retry_fulfillment("admin", order["id"])
        svc.webhook(body, headers)
        self.assertEqual(svc.order("cust1", order["id"])["status"], "DELIVERED")
        self.assertEqual(len(svc.entitlements("cust1")), 2)


class High12To16SecurityAndResilienceTests(unittest.TestCase):
    def test_high12_updater_rejects_missing_sha256(self):
        from runner.updater import Updater
        tmp = Path(tempfile.mkdtemp(prefix="hana-upd-"))
        try:
            upd = Updater(tmp)
            upd.asset = {
                "name": "HanaMedia-Setup-1.2.0.exe",
                "browser_download_url": "https://github.com/Payne2003/hanamedia/releases/download/v1.2.0/x.exe",
                "size": 100,
                "digest": "",
            }
            with self.assertRaises(ValueError):
                upd.download()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_high13_net_rewinds_seekable_stream_before_retry(self):
        from runner import net
        attempts = []
        body = io.BytesIO(b"hello-world")

        class FakeResp:
            def __init__(self, data):
                self._data = data
            def read(self):
                return self._data
            def __enter__(self):
                return self
            def __exit__(self, *a):
                pass

        def fake_urlopen(req, timeout=20, handlers=(), proxies=None, cancel=None):
            pos = req.data.tell()
            data = req.data.read()
            attempts.append((pos, data))
            if len(attempts) == 1:
                raise http.client.RemoteDisconnected("drop")
            return FakeResp(data)

        req = mock.MagicMock()
        req.data = body
        req.get_method.return_value = "PUT"
        with mock.patch.object(net, "urlopen", side_effect=fake_urlopen):
            with net.urlopen_retry(req, timeout=5, retries=2, sleep=lambda _s: None) as resp:
                self.assertEqual(resp.read(), b"hello-world")
        self.assertEqual(attempts, [(0, b"hello-world"), (0, b"hello-world")])

    def test_high14_proxy_redaction_and_colons_in_password(self):
        from runner.proxy_profiles import parse_proxy, redact_proxy_text
        addr, user, password = parse_proxy("1.2.3.4:8080:alice:p@ss:with:colons")
        self.assertEqual(addr, "http://1.2.3.4:8080")
        self.assertEqual(user, "alice")
        self.assertEqual(password, "p@ss:with:colons")
        redacted = redact_proxy_text("failed 1.2.3.4:8080:alice:secret123 and http://bob:pw99@5.6.7.8:3128")
        self.assertNotIn("secret123", redacted)
        self.assertNotIn("pw99", redacted)

    def test_high15_no_embedded_support_key_file(self):
        from runner.support_chat import built_key
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HANAMEDIA_SUPPORT_KEY", None)
            self.assertEqual(built_key(), "")
        self.assertFalse((ROOT / "runner" / "support_key.py").exists())

    def test_high16_engine_does_not_cache_browser_on_failed_login(self):
        from runner import engine as engine_mod
        from runner.store import Store
        tmp = Path(tempfile.mkdtemp(prefix="hana-eng-"))
        try:
            store = Store(tmp / "studio.sqlite3")
            store.add_account("fail@example.com", "", 10)
            account = store.snapshot()["accounts"][0]
            acc_id = account["id"]
            closed = []

            class BadBrowser:
                def __init__(self, *a, **kw):
                    self.driver = object()
                    self.router = None
                def login(self, _account):
                    raise RuntimeError("login failed")
                def close(self):
                    closed.append(True)

            eng = engine_mod.Engine(store, tmp)
            with mock.patch.object(engine_mod, "MuseBrowser", BadBrowser), \
                 mock.patch.object(eng, "attach_router", return_value=False):
                with self.assertRaises(RuntimeError):
                    eng.root_session({"id": "j1"}, account, False, tmp)
            self.assertNotIn(acc_id, eng.browsers)
            self.assertEqual(len(closed), 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Phase3And7BackendRegressionTests(unittest.TestCase):
    def test_med_b05_store_enqueue_mismatched_batch_count_raises_value_error(self):
        from runner.store import Store
        tmp = Path(tempfile.mkdtemp(prefix="hana-b05-"))
        try:
            store = Store(tmp / "studio.sqlite3")
            batch = uuid.uuid4().hex
            store.enqueue(["Prompt one"], 1, batch)
            with self.assertRaises(ValueError):
                store.enqueue(["Prompt one", "Prompt two"], 1, batch)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_med_b07_scene_review_cancel_does_not_poison_cache(self):
        from runner import scene_review
        tmp = Path(tempfile.mkdtemp(prefix="hana-b07-"))
        try:
            pack = tmp / "vid_pack"
            pack.mkdir()
            vid = tmp / "vid.mp4"
            vid.write_bytes(b"fake")
            stop = threading.Event()
            stop.set()
            req = {"id": "r1", "scene": 1, "from": 0.0, "to": 2.0, "frames": 4, "crop": None, "notes": []}
            res = scene_review.run_request(pack, vid, req, {1: (0.0, 2.0)}, [0.2, 0.6, 1.0, 1.4], stop=stop)
            self.assertEqual(res["status"], "cancelled")
            key = scene_review.cache_key(req, vid)
            self.assertFalse((pack / "review" / key / "index.json").exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_med_b09_openai_fallback_preserves_attachments(self):
        from runner import openai_api
        tmp = Path(tempfile.mkdtemp(prefix="hana-b09-"))
        try:
            img = tmp / "ref.png"
            img.write_bytes(_png_bytes(16, 16))
            sess = openai_api.OpenAIAPISession("sk-test", "gpt-4.1-mini")
            attached_to_delegate = []

            class FakeGemini:
                def __init__(self):
                    self.history = []
                    self.pending = []
                def attach_images(self, files, status, stop, email=""):
                    attached_to_delegate.extend(files)
                def ask(self, text, status, stop, email="", timeout=1200, label=""):
                    return "gemini-ok"
                def close(self):
                    pass

            sess.fallback = FakeGemini
            sess.attach_images([img], lambda _s: None, threading.Event())
            with mock.patch.object(sess, "generate", side_effect=openai_api.HTTPFailure(429, "insufficient_quota")):
                ans = sess.ask("Describe image", lambda _s: None, threading.Event())
            self.assertEqual(ans, "gemini-ok")
            self.assertEqual(attached_to_delegate, [img])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_med_b12_workflow_failed_and_cancelled_propagate_to_blocked(self):
        from runner.skillcenter.workflow import WorkflowBoard
        tmp = Path(tempfile.mkdtemp(prefix="hana-b12w-"))
        try:
            board = WorkflowBoard(lambda: tmp)
            a = board.add_item("proj", "analysis", "Analyze")
            b = board.add_item("proj", "prompt", "Write prompt", depends=[a["id"]])
            c = board.add_item("proj", "qc", "QC", depends=[b["id"]])
            board.transition(a["id"], "Running", "u")
            board.transition(a["id"], "Failed", "u", "boom")
            self.assertEqual(board.item(b["id"])["state"], "Blocked")
            self.assertEqual(board.item(c["id"])["state"], "Blocked")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_med_b12_installer_blocks_zip_slip_and_oversized_stream(self):
        from runner.skillcenter import installer
        tmp = Path(tempfile.mkdtemp(prefix="hana-b12z-"))
        try:
            bad_zip = tmp / "slip.zip"
            with zipfile.ZipFile(bad_zip, "w") as z:
                z.writestr("../escape.txt", "pwned")
            with self.assertRaises(installer.InstallError):
                installer.safe_extract(bad_zip, tmp / "out1")

            bomb_zip = tmp / "bomb.zip"
            with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr("big.txt", b"A" * 200_000)
            with mock.patch.object(installer, "MAX_TOTAL", 50_000), self.assertRaises(installer.InstallError):
                installer.safe_extract(bomb_zip, tmp / "out2")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_phase7_db_schema_versioning_and_downgrade_guard(self):
        from runner.store import Store
        tmp = Path(tempfile.mkdtemp(prefix="hana-db-"))
        try:
            db_path = tmp / "studio.sqlite3"
            store = Store(db_path)
            check = store.integrity(full=True)
            self.assertTrue(check["ok"])
            self.assertEqual(check["schema_versions"]["studio"], 3)
            # Downgrade guard rejects opening a newer schema version
            conn = sqlite3.connect(db_path)
            try:
                conn.execute("UPDATE schema_versions SET version=999 WHERE component='studio'")
                conn.commit()
            finally:
                conn.close()
            with self.assertRaises(RuntimeError):
                Store(db_path)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
