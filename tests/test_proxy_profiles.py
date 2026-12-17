"""Proxy của tôi (cục bộ): lưu, che mật khẩu, chuyển cấu hình cũ, áp dụng theo ngữ nghĩa mở lại app, kiểm tra nền.
Không gửi traffic thật: bộ kiểm tra là hàm giả, trừ test HTTP check dùng proxy + điểm kiểm tra cục bộ."""
import json
import tempfile
import unittest
from pathlib import Path

from runner.ai_api import KeyVault
from runner.proxy_profiles import ProxyError, ProxyProfiles, mask, parse_proxy
from runner.store import Store


class ProxyProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.store = Store(root / "studio.sqlite3")
        self.vault = KeyVault(root / "data")
        self.calls = []

        def checker(endpoint, username, password):
            self.calls.append((endpoint, username, password))
            return {"ok": True, "ms": 120, "status": 204, "error": ""}
        self.profiles = ProxyProfiles(self.store, self.vault, clock=lambda: 1_800_000_000, checker=checker)

    def test_parse_follows_old_rules(self):
        self.assertEqual(parse_proxy("1.2.3.4:8080:user:pass"), ("http://1.2.3.4:8080", "user", "pass"))
        self.assertEqual(parse_proxy("socks5://p.example:1080"), ("socks5://p.example:1080", "", ""))
        for bad in ("", "http://u:p@h:1", "1.2.3.4:8080:user", "ftp://h:21", "1.2.3.4:8080:us er:p"):
            with self.subTest(bad=bad), self.assertRaises(ProxyError):
                parse_proxy(bad)
        self.assertEqual(mask("customer01"), "cu••••••••")

    def test_passwords_never_reach_public_list_or_settings(self):
        pid = self.profiles.save({"name": "VN #1", "proxy": "10.0.0.1:3128:alice:s3cret-pass"})
        listing = self.profiles.public()
        text = json.dumps(listing) + json.dumps(self.store.setting("proxy_profiles"))
        self.assertNotIn("s3cret-pass", text)
        self.assertNotIn("alice", text)
        [item] = listing["items"]
        self.assertEqual((item["id"], item["auth"], item["status"], item["source"]), (pid, True, "available", "manual"))
        with self.assertRaises(ProxyError):  # trùng
            self.profiles.save({"proxy": "10.0.0.1:3128:alice:other"})

    def test_apply_writes_shared_config_and_waits_for_restart(self):
        pid = self.profiles.save({"proxy": "10.0.0.1:3128:alice:pw"})
        self.assertTrue(self.profiles.apply(pid)["restart"])
        self.assertEqual(self.store.setting("muse_proxy"), "http://10.0.0.1:3128")
        self.assertEqual(self.vault.muse_proxy(), {"endpoint": "http://10.0.0.1:3128", "username": "alice", "password": "pw"})
        revision = self.store.setting("muse_proxy_revision")
        listing = self.profiles.public(active_endpoint="", active_revision="")
        self.assertEqual((listing["items"][0]["status"], listing["pending"]), ("pending", True))
        # sau khi mở lại app, engine nạp đúng proxy này → đang dùng
        listing = self.profiles.public(active_endpoint="http://10.0.0.1:3128", active_revision=revision)
        self.assertEqual((listing["items"][0]["status"], listing["pending"]), ("active", False))
        with self.assertRaises(ProxyError):  # không xóa proxy đang chọn
            self.profiles.delete(pid)
        self.profiles.use_system()
        self.assertEqual(self.store.setting("muse_proxy"), "")
        self.assertEqual(self.vault.muse_proxy(), {})
        self.profiles.delete(pid)
        self.assertEqual(self.profiles.public()["items"], [])
        self.assertEqual(self.vault.private_record("_proxy_profiles"), {})

    def test_old_settings_proxy_is_migrated_once_without_changing_connection(self):
        self.vault.save_muse_proxy({"endpoint": "http://9.9.9.9:80", "username": "bob", "password": "pw"})
        self.store.save_setting("muse_proxy", "http://9.9.9.9:80")
        self.store.save_setting("muse_proxy_revision", "r1")
        first = self.profiles.public("http://9.9.9.9:80", "r1")
        second = self.profiles.public("http://9.9.9.9:80", "r1")
        self.assertEqual(len(second["items"]), 1)
        self.assertEqual(first["items"][0]["id"], second["items"][0]["id"])
        self.assertEqual((second["items"][0]["source"], second["items"][0]["status"]), ("migrated", "active"))
        self.assertEqual(self.store.setting("muse_proxy_revision"), "r1")  # không đổi cấu hình đang dùng

    def test_check_runs_in_background_and_records_result(self):
        pid = self.profiles.save({"proxy": "10.0.0.1:3128:alice:pw"})
        self.profiles.check(pid, wait=True)
        self.assertEqual(self.calls, [("http://10.0.0.1:3128", "alice", "pw")])
        check = self.profiles.public()["items"][0]["check"]
        self.assertEqual((check["state"], check["ms"]), ("ok", 120))

    def test_purchased_proxy_is_read_only_and_expires(self):
        pid = self.profiles.add_purchased("ent-1", "http://5.5.5.5:8000", "u1", "p1", "Singapore #01", 1_799_000_000, "SG")
        with self.assertRaises(ProxyError):
            self.profiles.save({"id": pid, "proxy": "1.1.1.1:80:x:y"})
        self.assertEqual(self.profiles.public()["items"][0]["status"], "expired")
        with self.assertRaises(ProxyError):
            self.profiles.apply(pid)
        again = self.profiles.add_purchased("ent-1", "http://5.5.5.5:8000", "u1", "p1", "Singapore #01", 1_900_000_000, "SG")
        self.assertEqual(again, pid)  # cùng entitlement: cập nhật, không thêm dòng
        self.assertEqual(self.profiles.public()["items"][0]["status"], "available")

    def test_bulk_import_check_all_delete_failed_and_pool_pick(self):
        self.assertEqual(parse_proxy("1.2.3.4:8080"), ("http://1.2.3.4:8080", "", ""))
        res = self.profiles.import_bulk(
            "# comment line\n"
            "VN #1 | 10.0.0.1:8080:u1:secret1\n"
            "10.0.0.2:8080\n"
            "10.0.0.1:8080:u1:secret1\n"  # duplicate
            "bad-proxy-line\n"
            "socks5://10.0.0.3:1080\n",
            prefix="Pool",
        )
        self.assertEqual(res["added_count"], 3)
        self.assertEqual(res["duplicates"], 1)
        self.assertEqual(res["error_count"], 1)
        self.assertNotIn("secret1", json.dumps(self.profiles.public()))

        # Fake checker: 10.0.0.1 OK (180ms), 10.0.0.2 failed, socks5 untested
        def fake_chk(endpoint, user, pw):
            if "10.0.0.1" in endpoint:
                return {"ok": True, "ms": 180, "status": 204, "error": ""}
            if "10.0.0.2" in endpoint:
                return {"ok": False, "ms": None, "status": None, "error": "timeout"}
            return {"ok": None, "ms": None, "status": None, "error": "untested"}

        self.profiles.checker = fake_chk
        chk_res = self.profiles.check_all(wait=True)
        self.assertEqual(chk_res["queued"], 3)

        # pick_pool_proxy prefers OK proxy first, then untested when OK is excluded/used
        p1 = self.profiles.pick_pool_proxy()
        self.assertEqual(p1["endpoint"], "http://10.0.0.1:8080")
        p2 = self.profiles.pick_pool_proxy(prefer_unused_by=[p1["id"]])
        self.assertEqual(p2["endpoint"], "http://10.0.0.1:8080")  # tier 0 (ok) still preferred over tier 1 (untested)
        p3 = self.profiles.pick_pool_proxy(exclude_ids=[p1["id"]])
        self.assertEqual(p3["endpoint"], "socks5://10.0.0.3:1080")

        # delete_failed removes only failed 10.0.0.2
        del_res = self.profiles.delete_failed()
        self.assertEqual(del_res, {"deleted": 1, "skipped": 0})
        remaining = {i["endpoint"] for i in self.profiles.public()["items"]}
        self.assertEqual(remaining, {"http://10.0.0.1:8080", "socks5://10.0.0.3:1080"})


class HttpCheckTests(unittest.TestCase):
    def test_socks_is_reported_untested_not_live(self):
        from runner.proxy_profiles import http_check
        result = http_check("socks5://127.0.0.1:1", "", "")
        self.assertIsNone(result["ok"])
        self.assertIn("Chưa kiểm tra", result["error"])

    def test_failure_message_never_contains_password(self):
        from runner.proxy_profiles import http_check
        result = http_check("http://127.0.0.1:9", "user-xyz", "pw-secret-123", url="https://example.invalid/", timeout=2)
        self.assertFalse(result["ok"])
        self.assertNotIn("pw-secret-123", result["error"])
        self.assertNotIn("user-xyz", result["error"])


if __name__ == "__main__":
    unittest.main()
