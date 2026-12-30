"""Bản quyền ký số: Super Admin tạo/gia hạn key, máy khách kích hoạt; khóa chạy video/tải media khi hết hạn, sai máy,
key giả, chỉnh lùi đồng hồ, hết quota; chưa gắn khóa công khai thì không khóa gì."""
import http.client
import json
import os
import shutil
import stat
import tempfile
import threading
import time
import unittest
import unittest.mock
import uuid
from datetime import date
from pathlib import Path

from app import AppServer
from runner.engine import Engine
from runner.license import (LicenseError, LicenseManager, add_months, b64, machine_code, sign, unb64)
from runner.store import Store


class Clock:
    def __init__(self, today):
        self.day = today
        self.offset = 0

    def today(self):
        return self.day

    def advance(self, seconds):
        self.offset += seconds

    def time(self):
        return time.mktime(self.day.timetuple()) + 12 * 3600 + self.offset


class LicenseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        for folder in ("admin", "client"):
            (self.root / folder).mkdir()
        self.clock = Clock(date(2025, 3, 1))
        self.admin_store = Store(self.root / "admin" / "t.db")
        self.admin = LicenseManager(self.admin_store, self.root / "admin", trusted=[], today=self.clock.today,
                                    clock=self.clock.time)
        self.public = self.admin.init_signing_key()
        self.admin.trusted = {k: v for k, v in [(self.kid(), unb64(self.public))]}
        self.client_store = Store(self.root / "client" / "t.db")
        self.client = self.client_manager()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def kid(self):
        from runner.license import key_id
        return key_id(unb64(self.public))

    def client_manager(self, store=None):
        return LicenseManager(store or self.client_store, self.root / "client", trusted=[self.public],
                              today=self.clock.today, clock=self.clock.time)

    def create(self, **extra):
        data = {"name": "Admin Marketing", "email": "admin@hanamedia.ai", "role": "user", "plan": "1y",
                "start": "2025-03-01", "devices": [machine_code()], "quota": 0, "amount": 1_200_000, **extra}
        return self.admin.save_account(data)

    def test_plan_dates_match_the_spec(self):
        start = date(2025, 3, 1)
        self.assertEqual([add_months(start, n) for n in (1, 12, 36)],
                         [date(2025, 3, 31), date(2026, 2, 28), date(2028, 2, 29)])
        self.assertEqual(add_months(date(2025, 2, 15), 12), date(2026, 2, 14))

    def test_not_enforced_without_trusted_key(self):
        open_manager = LicenseManager(self.client_store, self.root / "client", trusted=[])
        status = open_manager.status()
        self.assertEqual(status["state"], "not_enforced")
        self.assertTrue(open_manager.allows("create_jobs") and open_manager.allows("upload_media"))
        with self.assertRaises(LicenseError):
            open_manager.activate("HANA1.x.y")

    def test_signing_key_is_private_and_single(self):
        key = self.root / "admin" / "license" / "signing.key"
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(key.stat().st_mode), 0o600)
        with self.assertRaises(LicenseError):
            self.admin.init_signing_key()
        self.assertTrue(self.admin.issuer_trusted())
        self.assertEqual(self.admin.status()["state"], "owner")

    def test_activation_roles_and_expiry(self):
        self.assertEqual(self.client.status()["state"], "missing")
        self.assertFalse(self.client.allows("create_jobs"))
        account, token = self.create()
        self.assertEqual(account["expires"], "2026-02-28")
        status = self.client.activate(token)
        self.assertEqual((status["state"], status["role"], status["allowed"]), ("active", "user", ["create_jobs", "upload_media"]))
        self.assertEqual(self.client_manager(Store(self.root / "client" / "t.db")).status()["state"], "active")  # restart
        self.clock.day = date(2026, 2, 25)
        self.assertEqual(self.client.status()["state"], "expiring")
        self.clock.day = date(2026, 3, 1)
        status = self.client.status()
        self.assertEqual((status["state"], status["allowed"]), ("expired", []))
        with self.assertRaisesRegex(PermissionError, "hết hạn"):
            self.client.check("create_jobs")
        viewer, viewer_token = self.create(name="Viewer", role="viewer", start="2026-03-01")
        self.client.activate(viewer_token)
        self.assertEqual(self.client.status()["allowed"], [])
        with self.assertRaisesRegex(PermissionError, "không có quyền"):
            self.client.check("upload_media")

    def test_price_list_defaults_and_updates_existing_revenue(self):
        from runner.license import PLAN_PRICES
        self.assertEqual((PLAN_PRICES["1m"], PLAN_PRICES["1y"]), (599_000, 1_599_000))
        def amounts():
            with self.admin_store.connect() as db:
                return [r["amount"] for r in db.execute(
                    "SELECT amount FROM license_events WHERE action IN ('create','renew') ORDER BY id")]
        a, _ = self.create(name="A", plan="1m", amount=100)          # số tiền cũ nhập tay
        b, _ = self.create(name="B", plan="1y", amount=0)
        self.create(name="C", plan="3y", amount=5_000_000)           # gói 3 năm không có giá niêm yết
        self.create(name="D", plan="trial", amount=0)
        self.admin.renew(a["id"], "1y", 7)
        # cập nhật dữ liệu hiện tại: chỉ chạy một lần, đặt lại số tiền gói 1 tháng / 1 năm
        self.admin_store.save_setting(LicenseManager.PRICE_MIGRATION, None)
        self.assertEqual(self.admin.apply_price_list(), 3)
        self.assertEqual(amounts(), [599_000, 1_599_000, 5_000_000, 0, 1_599_000])  # A, B, C, D (dùng thử), gia hạn A
        self.assertEqual(self.admin.apply_price_list(), 0)
        # không nhập số tiền: lấy giá niêm yết; nhập 0: miễn phí; gói 3 năm không giá: 0
        e, _ = self.create(name="E", plan="1m", amount=None)
        self.admin.renew(e["id"], "1y")
        self.admin.renew(e["id"], "1m", 0)
        g, _ = self.create(name="G", plan="3y", amount=None)
        self.assertEqual(amounts()[5:], [599_000, 1_599_000, 0, 0])  # E tạo 1 tháng, gia hạn 1 năm, gia hạn 1 tháng miễn phí, G (3 năm) không giá

    def test_feature_permissions_ai_voice_and_narration(self):
        account, token = self.create()
        self.client.activate(token)
        self.assertFalse(self.client.allows("ai_voice"))  # mặc định không có
        self.assertFalse(self.client.allows("narration"))
        _, token = self.create(name="Khách VIP", permissions=["create_jobs", "upload_media", "ai_voice"])
        self.client.activate(token)
        self.assertTrue(self.client.allows("ai_voice"))
        self.assertFalse(self.client.allows("narration"))
        self.assertFalse(self.client.allows("universal"))  # Universal (hàng loạt) mặc định chỉ chủ máy
        _, token = self.create(name="Khách Universal", permissions=["create_jobs", "upload_media", "universal"])
        self.client.activate(token)
        self.assertTrue(self.client.allows("universal"))
        self.assertFalse(self.client.allows("ai_voice"))
        self.assertFalse(self.client.allows("reference_studio"))  # tạo ảnh: chỉ khách được tick
        _, token = self.create(name="Khách tạo ảnh", permissions=["create_jobs", "upload_media", "reference_studio"])
        self.client.activate(token)
        self.assertTrue(self.client.allows("reference_studio"))
        self.assertFalse(self.client.allows("universal"))
        from runner.license import LicenseError, clean_record
        with self.assertRaises(LicenseError):
            clean_record({"name": "x", "role": "user", "permissions": ["bay-bong"]})

    def test_skill_center_role_is_assigned_per_account_in_the_key(self):
        from runner.license import LicenseError, ROLE_DEFAULTS, SKILL_ROLE_PERMISSIONS, clean_record
        from runner.skillcenter.security import role_for
        # không gán: khách hàng (User) mặc định Chỉ xem
        _, token = self.create(name="Mặc định")
        self.client.activate(token)
        self.assertEqual(role_for(False, self.client.status()), "viewer")
        # key khách cũ gắn Content cũng bị ép về Chỉ xem
        _, token = self.create(name="Khách cũ", permissions=["create_jobs", "upload_media", "skill_content"])
        self.client.activate(token)
        self.assertEqual(role_for(False, self.client.status()), "viewer")
        # key cấp từ bản 1.1.348 trở đi (ô vai trò mặc định Chỉ xem): Super Admin chọn Content cho User → đúng Content
        from runner.skillcenter.security import EXPLICIT_ROLE_SINCE
        new_key = {"state": "active", "role": "user", "allowed": ["create_jobs", "skill_content"], "issued": EXPLICIT_ROLE_SINCE + 60}
        self.assertEqual(role_for(False, new_key), "content")
        self.assertEqual(role_for(False, {**new_key, "allowed": ["create_jobs"]}), "viewer")
        self.assertEqual(role_for(False, {**new_key, "issued": EXPLICIT_ROLE_SINCE - 60}), "viewer")
        # nhân viên (Manager) gắn Content thì vẫn là Content; không gán thì suy Manager → Edit
        _, token = self.create(name="Nhân viên", role="manager", permissions=["create_jobs", "skill_content"])
        self.client.activate(token)
        self.assertEqual(role_for(False, self.client.status()), "content")
        _, token = self.create(name="Trưởng nhóm", role="manager", permissions=["create_jobs"])
        self.client.activate(token)
        self.assertEqual(role_for(False, self.client.status()), "editor")
        self.assertEqual(role_for(False, {"state": "not_enforced"}), "viewer")
        # Super Admin tick «Cài / đăng nhập Claude Code, Codex» cho riêng một khách
        from runner.skillcenter.security import grants_for
        _, token = self.create(name="Khách được cài", permissions=["create_jobs", "engine_login"])
        self.client.activate(token)
        self.assertEqual(role_for(False, self.client.status()), "viewer")
        self.assertEqual(grants_for(False, self.client.status()), ("install_engine",))
        # Super Admin gán vai trò Dev cho một User; hạ một Admin xuống Chỉ xem
        _, token = self.create(name="Dev", permissions=["create_jobs", "upload_media", "skill_dev"])
        self.client.activate(token)
        self.assertEqual(role_for(False, self.client.status()), "dev")
        _, token = self.create(name="Đại lý", role="admin", permissions=["create_jobs", "skill_viewer"])
        self.client.activate(token)
        self.assertEqual(role_for(False, self.client.status()), "viewer")
        # mỗi tài khoản một vai trò; không có quyền nào cấp vai trò Super Admin
        with self.assertRaisesRegex(LicenseError, "một vai trò"):
            clean_record({"name": "x", "role": "user", "permissions": ["skill_dev", "skill_content"]})
        self.assertFalse(set(SKILL_ROLE_PERMISSIONS) & set(ROLE_DEFAULTS["super_admin"]))
        self.assertEqual(role_for(False, {"state": "expired", "role": "user", "allowed": ["skill_dev"]}), "viewer")

    def test_wrong_device_forged_and_foreign_keys_are_rejected(self):
        _, token = self.create(devices=["AAAA-BBBB-CCCC-DDDD"])
        with self.assertRaisesRegex(LicenseError, "không cấp cho máy này"):
            self.client.activate(token)
        _, good = self.create()
        head, body, signature = good.split(".")
        payload = json.loads(unb64(body))
        payload["expires"] = "2099-12-31"
        forged = f"{head}.{b64(json.dumps(payload).encode())}.{signature}"
        with self.assertRaisesRegex(LicenseError, "Chữ ký"):
            self.client.activate(forged)
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        other = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                           serialization.NoEncryption())
        with self.assertRaisesRegex(LicenseError, "không do Reelix"):
            self.client.activate(sign(other, {**payload, "kid": "000000000000"}))
        for broken in ("", "hello", "HANA1.abc", good[:-10] + "AAAAAAAAAA"):
            with self.assertRaises(LicenseError):
                self.client.activate(broken)
        # App đã gắn khóa gốc: máy khách không tạo được khóa Super Admin, và dù tự đặt một file khóa vào thư mục dữ liệu
        # thì khóa đó cũng không được tin cậy nên không thành Super Admin.
        rogue = LicenseManager(self.client_store, self.root / "client", trusted=[self.public])
        with self.assertRaisesRegex(LicenseError, "Chỉ máy Super Admin"):
            rogue.init_signing_key()
        rogue.write_key(rogue.key_file)
        self.assertFalse(rogue.issuer_trusted())
        self.assertEqual((rogue.status()["state"], rogue.status()["issuer"]), ("missing", False))

    def test_clock_rollback_and_not_started(self):
        _, token = self.create(start="2025-04-01")
        self.client.activate(token)
        self.assertEqual(self.client.status()["state"], "not_started")
        self.clock.day = date(2025, 5, 1)
        self.assertEqual(self.client.status()["state"], "active")
        self.clock.day = date(2025, 4, 20)
        self.assertEqual(self.client.status()["state"], "clock")

    def test_quota(self):
        _, token = self.create(quota=3)
        self.client.activate(token)
        license_id = self.client.reserve_jobs(2)
        with self.assertRaisesRegex(PermissionError, "Hết quota video: đã dùng 2/3"):
            self.client.reserve_jobs(2)
        self.client.refund_jobs(license_id, 1)
        self.client.reserve_jobs(2)
        self.assertEqual(self.client.status()["used"], 3)

    def test_two_day_trial_then_buy(self):
        trial, token = self.create(name="Khách thử", plan="trial", start="2025-03-01", amount=0)
        self.assertEqual((trial["plan"], trial["expires"]), ("trial", "2025-03-02"))  # dùng được ngày 01 và 02
        self.client.activate(token)
        self.clock.day = date(2025, 3, 2)
        self.assertIn(self.client.status()["state"], ("active", "expiring"))
        self.clock.day = date(2025, 3, 3)
        self.assertEqual(self.client.status()["state"], "expired")
        bought, token = self.admin.renew(trial["id"], "1m", 300_000)
        self.assertEqual(bought["expires"], "2025-04-02")  # mua sau khi hết thử: tính từ hôm nay
        self.client.activate(token)
        self.assertEqual(self.client.status()["state"], "active")

    def test_renew_lock_and_dashboard(self):
        account, _ = self.create()
        self.clock.day = date(2025, 12, 1)
        renewed, token = self.admin.renew(account["id"], "1y", 1_000_000)
        self.assertEqual(renewed["expires"], "2027-02-28")  # cộng tiếp từ ngày hết hạn cũ
        self.clock.day = date(2027, 6, 1)
        late, _ = self.admin.renew(account["id"], "1m")
        self.assertEqual(late["expires"], "2027-06-30")  # đã hết hạn: tính từ hôm nay
        self.assertEqual(self.admin.set_locked(account["id"], True)[0]["state"], "locked")
        self.create(name="Reseller", role="admin", plan="3y", amount=5_000_000)
        dashboard = self.admin.dashboard()
        self.assertEqual((dashboard["stats"]["total"], dashboard["stats"]["admins"]), (2, 1))
        self.assertEqual(dashboard["stats"]["revenue"], 1_200_000 + 1_000_000 + 599_000 + 5_000_000)  # gia hạn 1 tháng không nhập số tiền = 599.000đ
        self.assertEqual([e["action"] for e in dashboard["events"][:3]], ["create", "lock", "renew"])
        self.client.activate(token)
        self.assertEqual(self.client.status()["expires"], "2027-02-28")
        edited, token = self.admin.save_account({**self.admin.account(account["id"]), "plan": "3y", "start": "2027-01-01",
                                                 "expires": "2029-12-31"})
        self.assertEqual((edited["plan"], edited["start"], edited["expires"]), ("3y", "2027-01-01", "2029-12-31"))
        with self.assertRaisesRegex(LicenseError, "sau ngày bắt đầu"):
            self.admin.save_account({**edited, "expires": "2026-12-31"})
        manual, _ = self.create(name="Hạn tùy chọn", expires="2025-04-15")
        self.assertEqual(manual["expires"], "2025-04-15")
        with self.assertRaises(LicenseError):
            self.admin.save_account({"name": "", "role": "user", "plan": "1y"})
        with self.assertRaises(LicenseError):
            self.admin.save_account({"name": "x", "role": "god", "plan": "1y"})
        with self.assertRaises(LicenseError):
            self.admin.save_account({"name": "x", "role": "user", "plan": "1y", "devices": "not-a-code"})
        with self.assertRaises(LicenseError):
            self.client.save_account({"name": "x", "role": "user", "plan": "1y"})  # máy khách không có khóa ký


REVOCATION = {"repo": "Owner/app", "branch": "license-revocations", "file": "revoked.txt"}
TOKEN = "github_pat_" + "A1" * 20


class FakeGitHub:
    """Giả lập GitHub: API ghi file (cần token) và raw.githubusercontent.com để máy khách đọc."""

    def __init__(self):
        self.files, self.branches, self.offline, self.calls = {}, {"main"}, False, []

    def __call__(self, method, url, headers=None, body=None, timeout=15):
        self.calls.append((method, url, dict(headers or {})))
        if self.offline:
            raise OSError("mất mạng")
        if url.startswith("https://ntfy.sh/"):  # trạm chuyển tin nhịp tim (ntfy): POST lưu tin, GET …/json trả NDJSON
            topic = url[len("https://ntfy.sh/"):].split("/")[0].split("?")[0]
            self.__dict__.setdefault("relay", {})
            if method == "POST":
                self.relay.setdefault(topic, []).append(body.decode())
                return 200, b"{}"
            lines = [json.dumps({"event": "open"})] + [json.dumps({"event": "message", "time": int(time.time()), "message": m})
                                                       for m in self.relay.get(topic, [])]
            return 200, "\n".join(lines).encode()
        if url.startswith("https://raw.githubusercontent.com/Owner/app/"):
            branch, _, name = url.split("?")[0][len("https://raw.githubusercontent.com/Owner/app/"):].partition("/")
            text = self.files.get((branch, name))
            return (200, text.encode()) if text is not None else (404, b"404: Not Found")
        if (headers or {}).get("Authorization") != f"Bearer {TOKEN}":
            return 401, b'{"message":"Bad credentials"}'
        path = url[len("https://api.github.com"):]
        if path == "/repos/Owner/app":
            return 200, b'{"default_branch":"main"}'
        if path.startswith("/repos/Owner/app/git/ref/heads/"):
            name = path.rsplit("/", 1)[1]
            return (200, b'{"object":{"sha":"abc"}}') if name in self.branches else (404, b"{}")
        if path == "/repos/Owner/app/git/refs" and method == "POST":
            self.branches.add(json.loads(body)["ref"].rsplit("/", 1)[1])
            return 201, b"{}"
        if path.startswith("/repos/Owner/app/contents/"):
            import base64
            name = path.split("?")[0][len("/repos/Owner/app/contents/"):]
            if method == "DELETE":
                self.files.pop((json.loads(body)["branch"], name), None)
                return 200, b"{}"
            if method == "GET":
                branch = path.split("ref=")[1].split("&")[0]
                if branch not in self.branches:
                    return 404, b'{"message":"No commit found for the ref"}'
                return (200, b'{"sha":"s1"}') if (branch, name) in self.files else (404, b"{}")
            data = json.loads(body)
            if getattr(self, "conflicts", 0):  # GitHub: nhánh vừa đổi do lần ghi trước → 409, ghi lại là được
                self.conflicts -= 1
                return 409, b'{"message":"is at abc but expected def"}'
            if data["branch"] not in self.branches or (((data["branch"], name) in self.files) != bool(data.get("sha"))):
                return 409, b"{}"
            self.files[(data["branch"], name)] = base64.b64decode(data["content"]).decode()
            return 201, b"{}"
        return 404, b"{}"


class RevocationTests(unittest.TestCase):
    """Khóa / xóa trên máy Super Admin thì máy khách ngừng dùng được (danh sách thu hồi ký số trên GitHub)."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.clock = Clock(date(2026, 1, 1))
        self.github = FakeGitHub()
        folder = self.root / "root"
        folder.mkdir()
        self.public = LicenseManager(Store(folder / "t.db"), folder, trusted=[]).init_signing_key()
        self.root_m, self.agent, self.customer = (self.manager(n) for n in ("root", "agent", "customer"))
        for m in (self.root_m, self.agent, self.customer):
            m.sleep = lambda seconds: None

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def manager(self, name, trusted=None):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        return LicenseManager(Store(folder / "t.db"), folder, trusted=trusted or [self.public], today=self.clock.today,
                              clock=self.clock.time, revocation=REVOCATION, http=self.github)

    def give(self, issuer, who, role="user", **extra):
        account, token = issuer.save_account({"name": "Khách " + role, "role": role, "plan": "1y",
                                              "start": "2026-01-01", "devices": [who.request_code()], **extra})
        return account, who.activate(token)

    def test_lock_unlock_and_delete_reach_the_customer(self):
        self.assertEqual(self.root_m.set_publisher_token(TOKEN)["has_token"], True)
        self.assertIn("license-revocations", self.github.branches)  # nhánh riêng được tạo ở lần đăng đầu tiên
        account, status = self.give(self.root_m, self.customer)
        self.assertEqual(status["state"], "active")
        _, info = self.root_m.set_locked(account["id"], True)
        self.assertEqual((info["error"], info["count"], info["pending"]), ("", 1, False))
        self.assertNotIn(TOKEN, json.dumps(self.root_m.dashboard()))  # token không bao giờ ra giao diện
        self.assertTrue(self.customer.check_revocations()["ok"])
        status = self.customer.status()
        self.assertEqual((status["state"], status["allowed"]), ("revoked", []))
        self.root_m.set_locked(account["id"], False)
        self.customer.check_revocations()
        self.assertEqual(self.customer.status()["state"], "active")
        self.root_m.delete_account(account["id"])
        self.assertEqual(self.root_m.dashboard()["accounts"], [])
        self.customer.check_revocations()
        self.assertEqual(self.customer.status()["state"], "revoked")
        with self.assertRaises(LicenseError):
            self.root_m.delete_account(account["id"])

    def test_short_activation_code(self):
        from runner.license import normalize_short
        no_token = self.root_m.save_account({"name": "A", "role": "user", "plan": "1y", "start": "2026-01-01",
                                             "devices": [self.customer.request_code()]})
        self.assertIn("token GitHub", self.root_m.share_code(no_token[0]["id"], no_token[1])["error"])
        self.root_m.set_publisher_token(TOKEN)
        account, token = self.root_m.save_account({"name": "Anh Tuyên", "role": "user", "plan": "1m", "start": "2026-01-01",
                                                   "devices": [self.customer.request_code()]})
        short = self.root_m.share_code(account["id"], token)
        self.assertEqual(short["error"], "")
        self.assertRegex(short["code"], r"^HANA-[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}$")
        stored = next(text for (branch, name), text in self.github.files.items() if name.startswith("keys/"))
        self.assertNotIn("Tuy", stored)  # trên kho công khai chỉ có bản mã hóa, không lộ tên khách hay key
        self.assertNotIn(token[:20], stored)
        # Khách gõ thường, có khoảng trắng, nhầm O/0 vẫn được.
        typed = " " + short["code"].lower().replace("0", "o") + " "
        self.assertEqual(normalize_short(typed), short["code"])
        self.assertEqual(self.customer.activate(typed)["state"], "active")
        self.assertEqual(self.customer.store.setting("license_token"), token)
        # Gia hạn: mã giữ nguyên, nội dung trên kho là key mới.
        _, renewed = self.root_m.renew(account["id"], "1y")
        self.assertEqual(self.root_m.share_code(account["id"], renewed)["code"], short["code"])
        self.assertEqual(next(a for a in self.root_m.dashboard()["accounts"] if a["id"] == account["id"])["short_code"],
                         short["code"])
        with self.assertRaisesRegex(LicenseError, "Không tìm thấy mã"):
            self.customer.activate("HANA-0000-0000-0000-0000")
        self.root_m.delete_account(account["id"])
        self.assertFalse(any(name.startswith("keys/") for _, name in self.github.files))
        with self.assertRaises(LicenseError):
            self.customer.activate(short["code"])

    def test_renew_and_role_change_reach_the_customer_automatically(self):
        self.root_m.set_publisher_token(TOKEN)
        account, status = self.give(self.root_m, self.customer)  # khách kích hoạt bằng key đầy đủ
        self.assertEqual((status["role"], status["expires"]), ("user", "2026-12-31"))
        old = self.customer.store.setting("license_token")
        # Super Admin gia hạn + đổi role trên máy mình (app gọi share_code sau mỗi lần cấp key)
        self.clock.advance(60)
        acc, token = self.root_m.renew(account["id"], "1y")
        self.root_m.share_code(acc["id"], token)
        self.clock.advance(60)
        acc, token = self.root_m.save_account({"id": account["id"], "name": "Khách user", "role": "manager", "plan": "1y",
                                               "devices": [self.customer.request_code()],
                                               "permissions": ["create_jobs", "upload_media", "view_revenue"]})
        self.root_m.share_code(acc["id"], token)
        result = self.customer.check_revocations()
        self.assertIn("role Manager", result["updated"])
        self.assertIn("hạn mới 31/12/2027", result["updated"])
        status = self.customer.status()
        self.assertEqual((status["state"], status["role"], status["expires"]), ("active", "manager", "2027-12-31"))
        self.assertNotEqual(self.customer.store.setting("license_token"), old)
        self.assertIsNone(self.customer.check_update())  # đã là key mới nhất: không đổi nữa
        # CRITICAL-02: kênh cập nhật dùng keys/v2-<hash(update_token)>, không bao giờ dùng keys/u-<hash(license_id)>
        self.assertFalse(any(name.startswith("keys/u-") for _, name in self.github.files))
        stored = [text for (branch, name), text in self.github.files.items() if name.startswith("keys/v2-")]
        self.assertEqual(len(stored), 1)
        self.assertNotIn("Khách", stored[0])  # trên kho chỉ có bản mã hóa
        # Key của tài khoản khác không bao giờ thay key của khách này
        other = self.manager("other")
        self.give(self.root_m, other)
        self.assertIsNone(other.check_update())
        self.root_m.delete_account(account["id"])
        self.assertFalse(any(name.startswith("keys/v2-") for _, name in self.github.files))

    def test_online_clients_board(self):
        from runner import beacon
        self.root_m.set_publisher_token(TOKEN)
        account, _ = self.give(self.root_m, self.customer)
        self.assertEqual(self.customer.beacon_target()[0], None)  # key cũ chưa có kênh nhịp tim
        self.assertEqual(self.root_m.clients(), {"enabled": False, "clients": [], "error": ""})
        self.clock.advance(60)
        result = self.root_m.enable_beacon()
        self.assertEqual((result["count"], result["published"], result["error"]), (1, 1, ""))
        self.assertTrue(self.root_m.dashboard()["beacon"]["enabled"])
        self.customer.check_revocations()  # máy khách tự nhận key mới có kênh nhịp tim
        target, payload = self.customer.beacon_target()
        self.assertEqual(target["topic"], self.root_m.beacon_keys.load()["topic"])
        self.assertTrue(beacon.send(self.github, target, beacon.heartbeat(payload, "AAAA-BBBB-CCCC-DDDD", "1.1.200",
                                                                          {"running": 2, "waiting": 5}, "active")))
        sent = self.github.relay[target["topic"]][0]
        self.assertTrue(sent.startswith("HB1.") and "Khách" not in sent and account["id"] not in sent)  # chỉ có bản mã hóa
        self.github.relay[target["topic"]].append("tin rác của người khác")
        board = self.root_m.clients()
        self.assertEqual(board["error"], "")
        [row] = board["clients"]
        self.assertEqual((row["account"], row["machine"], row["ver"], row["running"], row["state"]),
                         ("Khách user", "AAAA-BBBB-CCCC-DDDD", "1.1.200", 2, "active"))
        self.assertTrue(row["online"])
        with self.assertRaises(LicenseError):
            self.customer.clients()  # máy khách không xem được bảng
        self.assertNotIn("private", json.dumps(self.root_m.dashboard()))  # khóa riêng không ra giao diện

    def test_republish_can_set_content_role_for_every_customer_in_background(self):
        import time as _t
        self.root_m.set_publisher_token(TOKEN)
        cust, _ = self.give(self.root_m, self.customer)  # khách role User
        staff, _ = self.root_m.save_account({"name": "Nhân sự", "role": "manager", "plan": "1y", "start": "2026-01-01",
                                             "permissions": ["create_jobs", "skill_editor"]})
        viewer, _ = self.root_m.save_account({"name": "Xem", "role": "viewer", "plan": "1y", "start": "2026-01-01",
                                              "permissions": ["skill_dev"]})
        with self.assertRaises(LicenseError):
            self.root_m.start_beacon(skill_role="super_admin")
        with self.assertRaises(LicenseError):
            self.customer.start_beacon(skill_role="skill_content")  # chỉ máy Super Admin
        self.clock.advance(60)
        job = self.root_m.start_beacon(skill_role="skill_content")
        self.assertTrue(job["running"])
        deadline = _t.time() + 30
        while self.root_m.beacon_job()["running"] and _t.time() < deadline:
            _t.sleep(.05)
        job = self.root_m.beacon_job()
        self.assertFalse(job["running"])
        self.assertEqual((job["count"], job["published"], job["changed"], job["done"], job["error"]), (3, 3, 2, 3, ""))
        perms = {a["id"]: a["permissions"] for a in self.root_m.dashboard()["accounts"]}
        self.assertIn("skill_content", perms[cust["id"]])
        self.assertEqual([p for p in perms[viewer["id"]] if p.startswith("skill_")], ["skill_content"])
        self.assertIn("skill_editor", perms[staff["id"]])  # nhân sự giữ nguyên
        self.assertNotIn("skill_content", perms[staff["id"]])
        self.customer.check_revocations()  # máy khách tự nhận key mới có vai trò Content
        self.assertIn("skill_content", self.customer.status()["permissions"])

    def test_github_conflict_409_is_retried(self):
        self.root_m.sleep = lambda seconds: None
        self.root_m.set_publisher_token(TOKEN)
        account, token = self.root_m.save_account({"name": "A", "role": "user", "plan": "1y", "start": "2026-01-01",
                                                   "devices": [self.customer.request_code()]})
        self.github.conflicts = 3
        self.assertEqual(self.root_m.share_code(account["id"], token)["error"], "")
        self.github.conflicts = 50
        self.assertIn("xung đột", self.root_m.share_code(account["id"], token)["error"])

    def test_renewing_a_locked_account_unrevokes_it(self):
        self.root_m.set_publisher_token(TOKEN)
        account, _ = self.give(self.root_m, self.customer)
        self.root_m.set_locked(account["id"], True)
        _, token = self.root_m.renew(account["id"], "1m")
        self.customer.activate(token)
        self.assertEqual(self.customer.status()["state"], "active")

    def test_without_token_change_is_pending(self):
        account, _ = self.give(self.root_m, self.customer)
        _, info = self.root_m.set_locked(account["id"], True)
        self.assertTrue(info["pending"])
        self.assertIn("token GitHub", info["error"])
        self.customer.check_revocations()
        self.assertEqual(self.customer.status()["state"], "active")  # chưa đăng thì khách chưa bị chặn
        with self.assertRaisesRegex(LicenseError, "github_pat_"):
            self.root_m.set_publisher_token("mật khẩu")
        info = self.root_m.set_publisher_token(TOKEN)
        self.assertEqual((info["pending"], info["error"]), (False, ""))
        self.customer.check_revocations()
        self.assertEqual(self.customer.status()["state"], "revoked")

    def test_offline_grace_then_recovers(self):
        account, status = self.give(self.root_m, self.customer)
        self.assertEqual(status["state"], "active")  # chưa có danh sách (404): coi như chưa thu hồi gì
        self.github.offline = True
        self.clock.day = date(2026, 1, 3)
        self.assertFalse(self.customer.check_revocations()["ok"])
        self.assertEqual(self.customer.status()["state"], "active")  # còn trong 3 ngày
        self.clock.day = date(2026, 1, 5)
        self.assertEqual(self.customer.status()["state"], "offline")
        self.assertTrue(self.customer.needs_check())
        self.github.offline = False
        self.customer.check_revocations()
        self.assertEqual(self.customer.status()["state"], "active")

    def test_critical02_public_license_id_cannot_decrypt_update_channel_and_lock_scrubs(self):
        from cryptography.fernet import Fernet, InvalidToken
        from runner.license import legacy_update_secret
        self.root_m.set_publisher_token(TOKEN)
        account, _ = self.give(self.root_m, self.customer)
        token = self.customer.store.setting("license_token")
        self.root_m.share_code(account["id"], token)
        # Không bao giờ xuất file keys/u-* suy từ license_id công khai
        self.assertFalse(any(name.startswith("keys/u-") for _, name in self.github.files))
        v2_files = [(name, text) for (_, name), text in self.github.files.items() if name.startswith("keys/v2-")]
        self.assertEqual(len(v2_files), 1)
        # Kẻ tấn công chỉ biết license_id công khai không thể giải mã blob keys/v2-*
        _, legacy_key = legacy_update_secret(account["id"])
        with self.assertRaises(InvalidToken):
            Fernet(legacy_key).decrypt(v2_files[0][1].strip().encode())
        # Xoay vòng update_token xóa kênh cũ và phát hành kênh mới
        _acc, _new_tok, rotated_short = self.root_m.rotate_update_token(account["id"])
        self.assertEqual(rotated_short["error"], "")
        v2_after = [name for (_, name) in self.github.files if name.startswith("keys/v2-")]
        self.assertEqual(len(v2_after), 1)
        self.assertNotEqual(v2_after[0], v2_files[0][0])
        # Khóa tài khoản phải xóa toàn bộ file keys/* của tài khoản đó
        self.root_m.set_locked(account["id"], True)
        self.assertFalse(any(name.startswith("keys/") for _, name in self.github.files))

    def test_high08_empty_or_invalid_expires_rejected(self):
        from runner.license import verify
        # Token không có expires hoặc expires rỗng phải bị từ chối ở cả verify() lẫn license_status()
        raw_root = self.root_m.issuer_context()["raw"]
        kid = self.customer_kid()
        bad_empty = sign(raw_root, {"kid": kid, "id": "bad-empty-exp", "role": "user", "expires": ""})
        bad_missing = sign(raw_root, {"kid": kid, "id": "bad-no-exp", "role": "user"})
        for bad in (bad_empty, bad_missing):
            with self.assertRaises(LicenseError):
                verify(bad, {kid: unb64(self.public)})
            self.customer.store.save_setting("license_token", bad)
            self.assertEqual(self.customer.status()["state"], "invalid")

    def test_high10_beacon_invalid_tag_and_oversized_messages_do_not_crash_collection(self):
        from runner import beacon
        self.root_m.set_publisher_token(TOKEN)
        self.give(self.root_m, self.customer)
        self.clock.advance(60)
        self.root_m.enable_beacon()
        self.customer.check_revocations()
        target, payload = self.customer.beacon_target()
        self.assertIsNotNone(target)
        # Gửi 1 nhịp tim hợp lệ
        self.assertTrue(beacon.send(self.github, target, beacon.heartbeat(payload, "AAAA-BBBB-CCCC-DDDD", "1.1.200",
                                                                          {"running": 1, "waiting": 0}, "active")))
        # Chèn bản tin giả mạo đúng prefix HB1 nhưng sai ciphertext/tag (gây InvalidTag) + bản tin quá kích thước
        valid_msg = self.github.relay[target["topic"]][0]
        prefix, blob = valid_msg.split(".", 1)
        flipped = ("A" if blob[-1] != "A" else "B")
        tampered = f"{prefix}.{blob[:-1]}{flipped}"
        self.github.relay[target["topic"]].append(tampered)
        self.github.relay[target["topic"]].append("HB1." + ("A" * 5000))
        board = self.root_m.clients()
        self.assertEqual(board["error"], "")
        self.assertEqual(len(board["clients"]), 1)
        self.assertEqual(board["clients"][0]["machine"], "AAAA-BBBB-CCCC-DDDD")

    def test_high11_reactivating_offline_does_not_reset_grace_window(self):
        account, status = self.give(self.root_m, self.customer)
        token = self.customer.store.setting("license_token")
        self.assertEqual(status["state"], "active")
        self.github.offline = True
        # Sau 4 ngày offline -> bị chặn offline
        self.clock.day = date(2026, 1, 5)
        self.assertEqual(self.customer.status()["state"], "offline")
        # Kích hoạt lại chính key đó khi vẫn offline -> KHÔNG được reset grace 3 ngày!
        reactivated = self.customer.activate(token)
        self.assertEqual(reactivated["state"], "offline")
        self.assertEqual(self.customer.status()["state"], "offline")
        # Có mạng trở lại -> kiểm tra thu hồi thành công -> mở lại active
        self.github.offline = False
        self.customer.check_revocations()
        self.assertEqual(self.customer.status()["state"], "active")

    def test_med_b10_machine_code_fallback_without_os_uname(self):
        from runner import license as lic
        old_cache = lic._MACHINE
        lic._MACHINE = None
        try:
            with unittest.mock.patch.object(lic, "os", wraps=lic.os) as mock_os, \
                 unittest.mock.patch.object(lic.Path, "read_text", side_effect=OSError("no machine-id")):
                mock_os.name = "posix"
                mock_os.environ = {}
                code = lic.machine_code()
                self.assertRegex(code, r"^[0-9A-F]{4}(-[0-9A-F]{4}){3}$")
        finally:
            lic._MACHINE = old_cache

    def test_forged_old_or_deleted_lists_are_rejected(self):
        self.root_m.set_publisher_token(TOKEN)
        account, _ = self.give(self.root_m, self.customer)
        self.root_m.set_locked(account["id"], True)
        self.customer.check_revocations()
        signed = self.github.files[("license-revocations", "revoked.txt")]
        from runner.license import REV_PREFIX
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        other = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                           serialization.NoEncryption())
        self.github.files[("license-revocations", "revoked.txt")] = sign(other, {"kid": self.customer_kid(), "seq": 10**15,
                                                                               "ids": []}, REV_PREFIX)
        self.assertIn("không hợp lệ", self.customer.check_revocations()["error"])
        self.assertEqual(self.customer.status()["state"], "revoked")
        self.root_m.set_locked(account["id"], False)
        self.github.files[("license-revocations", "revoked.txt")] = signed  # phát lại bản cũ (vẫn đang thu hồi)
        self.root_m.publish()
        newer = self.github.files[("license-revocations", "revoked.txt")]
        self.customer.check_revocations()
        self.assertEqual(self.customer.status()["state"], "active")
        self.github.files[("license-revocations", "revoked.txt")] = signed
        self.assertIn("cũ hơn", self.customer.check_revocations()["error"])
        self.assertEqual(self.customer.status()["state"], "active")
        del self.github.files[("license-revocations", "revoked.txt")]  # đã từng có danh sách: 404 là lỗi
        self.assertFalse(self.customer.check_revocations()["ok"])
        self.github.files[("license-revocations", "revoked.txt")] = newer

    def customer_kid(self):
        from runner.license import key_id
        return key_id(unb64(self.public))

    def test_revoking_an_agent_stops_its_customers(self):
        self.root_m.set_publisher_token(TOKEN)
        agent_account, status = self.give(self.root_m, self.agent, role="admin")
        self.assertEqual(status["issuer_mode"], "delegate")
        customer_account, status = self.give(self.agent, self.customer)
        self.assertEqual(status["state"], "active")
        _, info = self.agent.set_locked(customer_account["id"], True)
        self.assertTrue(info["local"])  # đại lý khóa: chỉ trên máy đại lý
        with self.assertRaises(LicenseError):
            self.agent.publish()
        self.agent.delete_account(customer_account["id"])
        self.root_m.set_locked(agent_account["id"], True)
        for machine in (self.agent, self.customer):
            machine.check_revocations()
            self.assertEqual(machine.status()["state"], "revoked")
        self.assertFalse(self.agent.status()["issuer"])

    def test_owner_machine_never_checks(self):
        self.assertFalse(self.root_m.needs_check())
        self.assertFalse(self.customer.needs_check())  # chưa kích hoạt key
        self.give(self.root_m, self.customer)
        self.assertFalse(self.customer.needs_check())  # vừa kiểm tra lúc kích hoạt
        self.clock.day = date(2026, 1, 2)
        self.assertTrue(self.customer.needs_check())


class DelegationTests(unittest.TestCase):
    """Super Admin cấp role quản lý cho máy khác; máy đó cấp key cho khách của mình trong giới hạn được giao."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.clock = Clock(date(2026, 1, 1))
        managers = {}
        root_dir = self.root / "root"
        root_dir.mkdir()
        root = LicenseManager(Store(root_dir / "t.db"), root_dir, trusted=[], today=self.clock.today, clock=self.clock.time)
        self.public = root.init_signing_key()
        for name in ("root", "agent", "customer", "third"):
            folder = self.root / name
            folder.mkdir(exist_ok=True)
            managers[name] = LicenseManager(Store(folder / "t.db"), folder, trusted=[self.public],
                                            today=self.clock.today, clock=self.clock.time)
        self.root_m, self.agent, self.customer, self.third = (managers[n] for n in ("root", "agent", "customer", "third"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def grant_agent(self, role="admin", plan="1y", permissions=None):
        data = {"name": "Đại lý A", "role": role, "plan": plan, "start": "2026-01-01",
                "devices": [self.agent.request_code()]}
        if permissions is not None:
            data["permissions"] = permissions
        _, token = self.root_m.save_account(data)
        return self.agent.activate(token)

    def test_device_key_is_created_once_under_concurrency(self):
        from concurrent.futures import ThreadPoolExecutor
        folder = self.root / "fresh"
        folder.mkdir()
        fresh = LicenseManager(Store(folder / "t.db"), folder, trusted=[self.public])
        with ThreadPoolExecutor(16) as pool:
            codes = set(pool.map(lambda _: fresh.request_code(), range(64)))
        self.assertEqual(len(codes), 1)
        self.assertEqual(sorted(p.name for p in (folder / "license").iterdir()), ["device.key"])

    def test_request_code_and_root_owner(self):
        code = self.customer.request_code()
        self.assertRegex(code, r"^[0-9A-F]{4}(-[0-9A-F]{4}){3}\.[A-Za-z0-9_-]{43}$")
        self.assertEqual(code, self.customer.request_code())  # ổn định qua các lần gọi
        status = self.root_m.status()
        self.assertEqual((status["state"], status["issuer_mode"]), ("owner", "root"))
        self.assertEqual(self.customer.status()["issuer"], False)

    def test_agent_becomes_its_role_and_issues_keys_within_limits(self):
        status = self.grant_agent()
        self.assertEqual((status["state"], status["role"], status["issuer"], status["issuer_mode"]),
                         ("active", "admin", True, "delegate"))
        scope = self.agent.dashboard()["scope"]
        self.assertEqual(scope["roles"], ["admin", "manager", "user", "viewer"])
        self.assertEqual(scope["max_expires"], "2026-12-31")
        _, token = self.agent.save_account({"name": "Khách B", "role": "user", "plan": "1m", "start": "2026-01-01",
                                            "devices": [self.customer.request_code()]})
        status = self.customer.activate(token)  # máy khách chỉ tin khóa gốc, vẫn chấp nhận vì có chuỗi ủy quyền
        self.assertEqual((status["state"], status["role"], status["issued_by"], status["issuer"]),
                         ("active", "user", "Đại lý A", False))
        with self.assertRaisesRegex(LicenseError, "role từ Admin"):
            self.agent.save_account({"name": "X", "role": "super_admin", "plan": "1m", "start": "2026-02-01"})
        with self.assertRaisesRegex(LicenseError, "Hạn tối đa"):
            self.agent.save_account({"name": "X", "role": "user", "plan": "3y", "start": "2026-02-01"})
        with self.assertRaisesRegex(LicenseError, "những quyền"):
            self.agent.save_account({"name": "X", "role": "user", "plan": "1m", "start": "2026-02-01",
                                     "permissions": ["view_audit"]})

    def test_agent_without_renew_cannot_extend_by_editing(self):
        self.grant_agent(permissions=["create_users", "create_jobs"])
        account, _ = self.agent.save_account({"name": "Khách", "role": "user", "plan": "1m", "start": "2026-01-01",
                                              "permissions": ["create_jobs"]})
        with self.assertRaisesRegex(LicenseError, "gia hạn"):
            self.agent.save_account({**account, "expires": "2026-06-30"})
        shorter, _ = self.agent.save_account({**account, "expires": "2026-01-20"})
        self.assertEqual(shorter["expires"], "2026-01-20")

    def test_super_admin_role_can_be_granted_and_grant_on(self):
        self.grant_agent(role="super_admin", plan="3y")
        self.assertIn("super_admin", self.agent.dashboard()["scope"]["roles"])
        _, token = self.agent.save_account({"name": "Super 2", "role": "super_admin", "plan": "1y",
                                            "start": "2026-01-01", "devices": [self.customer.request_code()]})
        self.assertEqual(self.customer.activate(token)["issuer_mode"], "delegate")
        _, grandchild = self.customer.save_account({"name": "Khách C", "role": "viewer", "plan": "1m",
                                                    "start": "2026-01-01"})
        self.assertEqual(self.third.activate(grandchild)["role"], "viewer")  # chuỗi 2 tầng về khóa gốc

    def test_roles_without_issue_rights_or_without_device_key_cannot_issue(self):
        self.grant_agent(role="user")
        self.assertFalse(self.agent.status()["issuer"])
        with self.assertRaises(LicenseError):
            self.agent.dashboard()
        _, token = self.root_m.save_account({"name": "Admin không mã", "role": "admin", "plan": "1y",
                                             "start": "2026-01-01", "devices": [machine_code()]})
        self.agent.activate(token)
        self.assertFalse(self.agent.status()["issuer"])  # không có khóa của máy trong key: chỉ dùng tool

    def test_forged_delegation_is_rejected(self):
        self.grant_agent(role="manager")
        own = self.agent.device_key()
        parent = self.agent.store.setting("license_token")
        from runner.license import key_id, public_from_private
        base = {"v": 1, "kid": key_id(public_from_private(own)), "id": "x", "name": "Giả", "plan": "1m",
                "start": "2026-01-01", "expires": "2026-02-01", "devices": [], "chain": parent}
        for bad in ({"role": "admin", "permissions": ["create_jobs"]},           # role cao hơn người cấp
                    {"role": "user", "permissions": ["manage_roles"]},          # quyền vượt phạm vi
                    {"role": "user", "permissions": [], "expires": "2099-01-01"}):  # hạn vượt
            with self.subTest(bad=bad), self.assertRaises(LicenseError):
                self.customer.activate(sign(own, {**base, **bad}))
        stranger = self.customer.device_key()  # ký bằng khóa không có trong key của người cấp
        with self.assertRaises(LicenseError):
            self.customer.activate(sign(stranger, {**base, "kid": key_id(public_from_private(stranger)),
                                                   "role": "user", "permissions": []}))
        self.assertEqual(self.customer.activate(sign(own, {**base, "role": "user", "permissions": ["create_jobs"]}))["state"],
                         "active")

    def test_default_trust_only_applies_to_packaged_app(self):
        from unittest import mock
        from runner import license as licensing
        folder = self.root / "default"
        folder.mkdir()
        self.assertFalse(LicenseManager(Store(folder / "t.db"), folder).enforced())  # chạy từ mã nguồn / test
        with mock.patch.object(licensing, "frozen", return_value=True):
            self.assertTrue(LicenseManager(Store(folder / "t.db"), folder).enforced())  # bản .exe


class LicenseHTTPTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        issuer_store = Store(self.root / "admin.db")
        self.issuer = LicenseManager(issuer_store, self.root / "issuer", trusted=[])
        public = self.issuer.init_signing_key()
        self.store = Store(self.root / "t.db")
        self.store.add_account("a@tuan89.site", "", 100)
        engine = type("E", (), {"snapshot": lambda e: {}, "changed": threading.Event()})()
        self.server = AppServer(0, self.store, engine)
        self.server.license = LicenseManager(self.store, self.root, trusted=[public])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.root, ignore_errors=True)

    def call(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        connection.request(method, path, json.dumps(body) if body is not None else None,
                           {"Origin": self.server.origin, "X-Runner-Key": self.server.secret,
                            "Content-Type": "application/json"})
        response = connection.getresponse()
        result = (response.status, json.loads(response.read() or b"{}"))
        connection.close()
        return result

    def jobs(self, n=1):
        return self.call("POST", "/api/jobs", {"prompts": [f"Cảnh {i}" for i in range(n)], "cost": 1,
                                               "batch": str(uuid.uuid4())})

    def test_gate_activate_quota_and_viewer(self):
        status, body = self.jobs()
        self.assertEqual((status, body.get("license")), (403, True))
        self.assertIn("Chưa kích hoạt", body["error"])
        self.assertEqual(self.call("POST", "/api/media/upload", None)[0], 403)
        self.assertEqual(self.call("GET", "/api/state")[1]["license"]["state"], "missing")
        self.assertNotIn("dashboard", self.call("GET", "/api/license")[1])  # máy khách không có sổ bản quyền
        _, token = self.issuer.save_account({"name": "Khách A", "role": "user", "plan": "1m", "quota": 2,
                                              "start": date.today().isoformat()})
        self.assertEqual(self.call("POST", "/api/license/activate", {"key": "HANA1.bad.key"})[0], 400)
        status, body = self.call("POST", "/api/license/activate", {"key": token})
        self.assertEqual((status, body["status"]["state"]), (200, "active"))
        self.assertEqual(self.jobs(2)[0], 200)
        status, body = self.jobs(1)
        self.assertEqual(status, 403)
        self.assertIn("quota", body["error"])
        self.assertEqual(len(self.store.snapshot()["jobs"]), 2)
        _, viewer = self.issuer.save_account({"name": "Xem", "role": "viewer", "plan": "1y",
                                              "start": date.today().isoformat()})
        self.call("POST", "/api/license/activate", {"key": viewer})
        self.assertEqual(self.call("PATCH", "/api/media/item/" + "a" * 32, {"display_name": "x"})[0], 403)
        self.assertEqual(self.call("GET", "/api/state")[0], 200)  # vẫn xem được dữ liệu
        self.assertEqual(self.call("POST", "/api/settings/theme", {"theme": "light"})[0], 200)  # cài đặt luôn được phép

    def test_issuer_endpoints(self):
        self.server.license = self.issuer
        status, body = self.call("POST", "/api/license/accounts", {"name": "Manager", "role": "manager", "plan": "3y",
                                                                   "amount": 3_000_000})
        self.assertEqual(status, 200)
        self.assertTrue(body["key"].startswith("HANA1."))
        account = body["account"]
        self.assertEqual(account["permissions"], ["create_users", "renew", "view_revenue", "create_jobs", "upload_media"])
        status, body = self.call("POST", "/api/license/renew", {"id": account["id"], "plan": "1m", "amount": 100_000})
        self.assertEqual(status, 200)
        dashboard = self.call("GET", "/api/license")[1]["dashboard"]
        self.assertEqual((dashboard["stats"]["total"], dashboard["stats"]["revenue"]), (1, 3_100_000))
        self.assertEqual(self.call("POST", "/api/license/renew", {"id": account["id"], "plan": "5y"})[0], 400)
        self.assertEqual(self.call("POST", "/api/license/init-signing", {"confirm": True})[0], 400)
        status, body = self.call("POST", "/api/license/lock", {"id": account["id"], "locked": True})
        self.assertEqual((status, body["account"]["state"]), (200, "locked"))
        self.assertIn("revocation", body)
        self.assertEqual(self.call("POST", "/api/license/delete", {"id": account["id"]})[0], 400)  # thiếu xác nhận
        self.assertEqual(self.call("POST", "/api/license/delete", {"id": account["id"], "confirm": True})[0], 200)
        self.assertEqual(self.call("GET", "/api/license")[1]["dashboard"]["accounts"], [])
        self.assertEqual(self.call("POST", "/api/license/check", {})[0], 200)


class EngineGateTests(unittest.TestCase):
    def test_engine_does_not_claim_without_license(self):
        root = Path(tempfile.mkdtemp())
        store = Store(root / "t.db")
        store.add_account("a@tuan89.site", "", 100)
        store.enqueue(["Cảnh"], 1, uuid.uuid4().hex)
        engine = Engine(store, root)
        try:
            engine.license_ok = lambda: False
            engine.enabled = True
            engine.changed.set()
            time.sleep(1.5)
            self.assertEqual(store.snapshot()["totals"]["running"], 0)
        finally:
            engine.shutdown()
            engine.close_browsers()
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
