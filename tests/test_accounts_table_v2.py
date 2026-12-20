import os
import time
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from hanaqt.pages.accounts import AccountsPage, badge_of, reopen_text, recent_text  # noqa: E402


def acc(**kw):
    base = {"id": "a1", "email": "x@example.com", "enabled": True, "budget": 1000, "state": "ready", "health": "LIVE",
            "chat_mode": "auto", "threads": 1, "jobs_today": 0, "jobs_completed": 0, "jobs_assigned": 0, "jobs_failed": 0}
    base.update(kw)
    return base


class BadgeTests(unittest.TestCase):
    def test_badges(self):
        cases = [
            (acc(), "LIVE"),
            (acc(enabled=False), "OFF"),
            (acc(video_blocked=1), "BLOCK"),
            (acc(state="busy"), "BUSY"),
            (acc(state="limited", health="QUOTA_LIMITED"), "LIMIT"),
            (acc(health="LOGIN_REQUIRED", state="attention"), "DIE"),
            (acc(health="EXPIRED"), "DIE"),
            (acc(state="new", health="UNKNOWN"), "NEW"),
            (acc(state="checking", health="CHECKING"), "CHECK"),
        ]
        for a, want in cases:
            self.assertEqual(badge_of(a), want, a)

    def test_reopen_and_recent(self):
        self.assertEqual(reopen_text(acc()), "")
        self.assertIn("còn", reopen_text(acc(limited_until=time.time() + 5400)))
        self.assertEqual(reopen_text(acc(limited_until=time.time() - 5)), "Sắp mở lại")
        self.assertIn("Hết giới hạn", recent_text(acc(last_error="Hết giới hạn ngày", last_checked=time.time())))
        self.assertEqual(recent_text(acc()), "—")


class TableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def make_page(self):
        win = SimpleNamespace(api=SimpleNamespace(origin="http://127.0.0.1:0", ready=False, get=lambda *a, **k: {},
                                                  post=lambda *a, **k: {}),
                              toast=lambda *a, **k: None, refresh=lambda: None, features={})
        return AccountsPage(win)

    def test_rows_show_new_columns_and_keep_selection(self):
        page = self.make_page()
        a1 = acc(id="a1", email="one@example.com", jobs_today=3, jobs_completed=12, jobs_failed=1,
                 state="limited", health="QUOTA_LIMITED", limited_until=time.time() + 3600, last_error="Hết giới hạn ngày")
        a2 = acc(id="a2", email="two@example.com", proxy_label="1.2.3.4:80")
        page.on_state({"accounts": [a1, a2]})
        t = page.table
        self.assertEqual(t.columnCount(), 10)
        self.assertEqual(t.rowCount(), 2)
        self.assertEqual(t.item(0, 2).text(), "one@example.com")
        self.assertEqual(t.item(1, 5).text(), "1.2.3.4:80")
        self.assertIn("còn", t.item(0, 7).text())
        self.assertIn("Hết giới hạn", t.item(0, 8).text())
        from hanaqt.widgets import Pill
        self.assertEqual(t.cellWidget(0, 6).findChild(Pill).text(), "LIMIT")
        page._checks["a2"].setChecked(True)
        self.assertEqual([a["id"] for a in page.selected_accounts()], ["a2"])
        self.assertIn("1", page.sel_label.text())
        # trạng thái đổi -> bảng vẽ lại nhưng vẫn giữ tài khoản đã chọn
        page.on_state({"accounts": [a1, dict(a2, jobs_today=9)]})
        self.assertTrue(page._checks["a2"].isChecked())
        self.assertFalse(page._checks["a1"].isChecked())

    def test_popup_mentions_new_table(self):
        from runner.release_notes import CURRENT_RELEASE
        item = next(i for i in CURRENT_RELEASE["items"] if "bảng tài khoản" in i["title"].lower())
        self.assertTrue(item["steps"])
        self.assertEqual(item["action_page"], "accounts")


if __name__ == "__main__":
    unittest.main()
