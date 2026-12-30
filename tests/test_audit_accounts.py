"""Rà soát tài khoản / proxy / Chạy theo lượt / cài đặt: mỗi test giữ một lỗi người dùng từng gặp."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from hanaqt.api import ApiClient, ApiError  # noqa: E402
from runner.store import Store  # noqa: E402


class ServerCase(unittest.TestCase):
    def setUp(self):
        from app import AppServer
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = Store(Path(self.tmp.name) / "hana.db")
        self.store.save_setting("claude_folder", str(Path(self.tmp.name) / "HanaMedia"))  # không đụng ~/HanaMedia thật
        engine = SimpleNamespace(snapshot=lambda: {}, changed=threading.Event(), lock=threading.RLock())
        self.server = AppServer(0, self.store, engine)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.api = ApiClient(self.server.origin, timeout=20)
        self.api._key = self.server.secret

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()


class AccountUpdateTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.store.add_account("nick@example.com", "", 1000)
        self.id = self.store.snapshot()["accounts"][0]["id"]

    def set_mode(self, mode):
        with self.store.connect() as db:
            db.execute("UPDATE accounts SET state='ready',proxy_mode=? WHERE id=?", (mode, self.id))

    def body(self, mode, budget):
        return {"id": self.id, "enabled": True, "budget": budget, "threads": 2, "chat_mode": "auto",
                "proxy_mode": mode, "proxy_profile_id": "", "proxy_raw": ""}

    def test_account_waiting_for_its_turn_can_still_be_saved(self):
        for budget, mode in ((111, "standby"), (222, "briefing")):
            self.set_mode(mode)
            self.api.post("/api/accounts/update", self.body(mode, budget))
            account = self.store.account(self.id)
            self.assertEqual((account["budget"], account["threads"], account["proxy_mode"]), (budget, 2, mode))

    def test_turn_modes_cannot_be_chosen_by_hand(self):
        self.set_mode("default")
        with self.assertRaises(ApiError) as caught:
            self.api.post("/api/accounts/update", self.body("standby", 5))
        self.assertIn("Chạy theo lượt", str(caught.exception))
        self.assertEqual(self.store.account(self.id)["proxy_mode"], "default")


class EarlyErrorTests(ServerCase):
    def test_oversized_upload_shows_the_real_reason(self):
        for _ in range(3):
            with self.assertRaises(ApiError) as caught:
                self.api.call("POST", "/api/image-upload", raw=b"x" * 12_000_000)
            self.assertEqual(caught.exception.status, 400)
            self.assertIn("10 MB", str(caught.exception))


class RotationProxyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = Store(Path(self.tmp.name) / "hana.db")
        for i in range(4):
            self.store.add_account(f"nick{i}@example.com", "", 1000)
        with self.store.connect() as db:
            self.ids = [r[0] for r in db.execute("SELECT id FROM accounts ORDER BY rowid")]
            db.execute("UPDATE accounts SET state='ready'")

    def tearDown(self):
        self.tmp.cleanup()

    def held(self):
        with self.store.connect() as db:
            return [r[0] for r in db.execute("SELECT proxy_profile_id FROM accounts WHERE proxy_mode!='standby'")]

    def test_proxy_of_account_in_training_is_not_given_away(self):
        self.store.setup_rotation(True, 2, ["p1", "p2"], "A long script about one lion.")
        self.assertEqual(sorted(self.held()), ["p1", "p2"])
        self.store.mark_limited(self.ids[1], 9_999_999_999, "Hết hạn mức")  # p2 trống, p1 còn trong tay tài khoản đang học
        self.assertEqual(sorted(self.held()), ["p1", "p2"])

    def test_manual_turn_takes_the_proxy_of_account_in_training(self):
        self.store.setup_rotation(True, 2, ["p1", "p2"], "A long script about one lion.")
        self.store.rotation_promote(self.ids[3], self.ids[1])
        self.assertEqual(sorted(self.held()), ["p1", "p2"])


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from hanaqt.pages import accounts
        self.mod = accounts
        window = SimpleNamespace(api=SimpleNamespace(origin="http://127.0.0.1:0", ready=False, get=lambda *a, **k: {},
                                                     post=lambda *a, **k: {}),
                                 toast=lambda *a, **k: None, refresh=lambda: None, features={})
        self.page = accounts.AccountsPage(window)
        self.sent = []
        self.page.post = lambda path, body=None, done=None, **kw: self.sent.append((path, body, done))
        patcher = mock.patch.object(accounts, "run_async", lambda *a, **k: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def account(self, **kw):
        return {"id": "a1", "email": "x@example.com", "enabled": True, "budget": 10, "state": "ready", "threads": 1,
                "chat_mode": "auto", **kw}

    def test_proxy_window_stops_polling_when_closed_by_button_or_esc(self):
        for close in ("accept", "reject"):
            dialog = self.mod.BulkProxyDialog(self.page)
            dialog.show()
            self.assertTrue(dialog._poll.isActive())
            getattr(dialog, close)()
            self.assertFalse(dialog._poll.isActive(), close)

    def test_back_to_default_also_reaches_accounts_with_own_proxy(self):
        dialog = self.mod.BulkProxyDialog(self.page)
        self.addCleanup(dialog.close)
        with mock.patch.object(self.mod, "confirm", return_value=True):
            dialog.assign_bulk("default")
            dialog.assign_bulk("profile")
        self.assertEqual([b for _p, b, _d in self.sent], [{"mode": "default", "only_default": False},
                                                          {"mode": "profile", "only_default": True}])

    def test_saving_keeps_the_account_proxy_when_the_cached_list_was_old(self):
        self.page.proxy_profiles = [{"id": "p1", "name": "one", "endpoint": "http://1.1.1.1:1"}]
        dialog = self.mod.AccountDialog(self.page, self.account(proxy_mode="profile", proxy_profile_id="p2"))
        dialog._populate_profiles([{"id": "p1", "name": "one", "endpoint": "http://1.1.1.1:1"},
                                   {"id": "p2", "name": "two", "endpoint": "http://2.2.2.2:2"}], "p2")
        self.assertEqual(dialog.proxy_profile.currentData(), "p2")

    def test_refreshed_list_keeps_the_proxy_the_user_just_picked(self):
        items = [{"id": p, "name": p, "endpoint": f"http://{p}:1"} for p in ("p1", "p2", "p3")]
        self.page.proxy_profiles = items
        dialog = self.mod.AccountDialog(self.page, self.account(proxy_mode="profile", proxy_profile_id="p2"))
        dialog.proxy_profile.setCurrentIndex(2)
        dialog.proxy_profile.activated.emit(2)
        dialog._populate_profiles(items, "p2")
        self.assertEqual(dialog.proxy_profile.currentData(), "p3")

    def test_rotation_saved_before_the_brief_arrives_keeps_the_brief(self):
        dialog = self.mod.RotationDialog(self.page, {"on": True, "slots": 3}, [])
        dialog.save()
        self.assertNotIn("brief", self.sent[-1][1])

    def test_rotation_brief_is_sent_once_loaded_and_can_be_cleared(self):
        dialog = self.mod.RotationDialog(self.page, {"on": True, "slots": 3}, [])
        self.sent[0][2]({"text": "old script"})
        dialog.save()
        self.assertEqual(self.sent[-1][1]["brief"], "old script")
        dialog.brief.clear()
        dialog.save()
        self.assertEqual(self.sent[-1][1]["brief"], "")

    def test_late_brief_does_not_overwrite_what_the_user_typed(self):
        dialog = self.mod.RotationDialog(self.page, {"on": True, "slots": 3}, [])
        dialog.brief.setPlainText("my new script")
        self.sent[0][2]({"text": "old script"})
        dialog.save()
        self.assertEqual(self.sent[-1][1]["brief"], "my new script")

    def test_failed_key_test_still_reloads_the_saved_key_status(self):
        from hanaqt.pages.settings import SettingsPage
        seen = []
        page = SimpleNamespace(mapi_key=SimpleNamespace(text=lambda: "new-key"),
                               _pname=lambda: "Muse", toast=lambda *a, **k: seen.append("toast"),
                               load_mapi=lambda: seen.append("reload"), post=lambda *a, **kw: kw["on_error"]("sai khóa"))
        page.call = lambda *a, **kw: kw["on_error"]("sai khóa")
        SettingsPage.test_mapi(page)
        self.assertEqual(seen, ["toast", "reload"])


if __name__ == "__main__":
    unittest.main()
