"""Behavioral Qt GUI tests for CRITICAL-01 (Skill Center) and Phase 3 GUI remediation."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QVBoxLayout, QWidget
    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class SkillCenterAndGuiBehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_critical01_skills_page_has_working_candidate_and_state_methods(self):
        from hanaqt.pages.skills import SkillsPage
        # Verify the 3 previously missing methods exist and are callable
        for name in ("candidate_view", "_candidate_new", "_skill_state"):
            self.assertTrue(callable(getattr(SkillsPage, name, None)), f"Missing {name}")

        # Exercise candidate_view() end-to-end with a real candidate dict
        win = SimpleNamespace(api=SimpleNamespace(origin="http://127.0.0.1:0", ready=False),
                              toast=lambda *_a, **_k: None, refresh=lambda: None, features={})
        page = SkillsPage(win)
        page.data = {"role": "super_admin", "permissions": ["view", "edit", "test", "approve", "publish"]}
        holder = QWidget()
        lay = QVBoxLayout(holder)
        cnd = {
            "id": "abc123def456",
            "skill_id": "wildlife/prompt-writer",
            "state": "Draft",
            "source": "edit",
            "base_version": "1.0.0",
            "note": "Bản nháp kiểm thử",
            "skill_md": "# Skill\nNội dung bản nháp",
            "diff": "--- a/SKILL.md\n+++ b/SKILL.md\n+dòng mới",
            "tests": [{"kind": "simulated", "ok": True, "result": {"checks": [{"name": "Format", "ok": True, "detail": ""}]}}],
            "changed_since_test": False,
        }
        page.candidate_view(lay, cnd)
        self.assertGreater(lay.count(), 0)
        labels = [w.text() for w in holder.findChildren(QLabel)]
        self.assertTrue(any("abc123def456" in t or "wildlife/prompt-writer" in t for t in labels))

    def test_voice_page_apply_preset_handles_missing_fields_without_crash(self):
        from hanaqt.pages.voice import VA_DEFAULT, VoicePage
        win = SimpleNamespace(api=SimpleNamespace(origin="http://127.0.0.1:0", ready=False),
                              toast=lambda *_a, **_k: None, refresh=lambda: None, features={"ai_voice": True})
        page = VoicePage(win)
        page.presets = [{"id": "p1", "name": "Thiếu dữ liệu"}]  # missing speed, nfe, gap, format
        page.preset.clear()
        page.preset.addItem("Thiếu dữ liệu", "p1")
        page.preset.setCurrentIndex(0)
        page.apply_preset(0)
        self.assertEqual(page.va["speed"], VA_DEFAULT["speed"])
        self.assertEqual(page.va["nfe"], VA_DEFAULT["nfe"])
        self.assertEqual(page.va["gap"], VA_DEFAULT["gap"])
        self.assertEqual(page.va["format"], VA_DEFAULT["format"])

    def test_ref_card_show_compatible_with_qwidget(self):
        from hanaqt.pages.references import RefCard
        page = SimpleNamespace(api=SimpleNamespace(origin="http://127.0.0.1:0"), open_image=lambda _t: None)
        card = RefCard(page)
        card.set_card("Nhân vật A", ("Đã duyệt", "ok"), "Chi tiết", None)
        # Calling QWidget.show() with 0 args must NOT raise TypeError
        card.show()
        card.hide()

    def test_widgets_fill_replaces_cell_widget_with_text_cleanly(self):
        from hanaqt.widgets import fill, table
        t = table(["A", "B"])
        fill(t, [[QLabel("widget"), "row1"]])
        self.assertIsNotNone(t.cellWidget(0, 0))
        fill(t, [["plain text", "row1"]])
        self.assertIsNone(t.cellWidget(0, 0))
        self.assertEqual(t.item(0, 0).text(), "plain text")

    def test_main_window_revoked_features_switch_away_from_voice_and_references(self):
        from hanaqt.app import MainWindow
        fake_api = SimpleNamespace(origin="http://127.0.0.1:0", ready=False,
                                   state=dict, post=lambda *_a, **_k: {}, get=lambda *_a, **_k: {})
        win = MainWindow(fake_api)
        win.timer.stop()
        win.feature_timer.stop()
        try:
            win._got_features({"ai_voice": True, "reference_studio": True})
            win.show_page("voice")
            self.assertIs(win.stack.currentWidget(), win.pages["voice"])
            win._got_features({"ai_voice": False, "reference_studio": True})
            self.assertIs(win.stack.currentWidget(), win.pages["studio"])
            self.assertFalse(win.nav_buttons["voice"].isVisible())
        finally:
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                win.close()
            self.assertFalse(win.timer.isActive())
            self.assertFalse(win.feature_timer.isActive())

    def test_accounts_page_and_dialog_support_per_account_proxy(self):
        from hanaqt.pages.accounts import AccountDialog, AccountsPage
        saved = []
        win = SimpleNamespace(
            api=SimpleNamespace(origin="http://127.0.0.1:0", ready=False, get=lambda *_a, **_k: {}, post=lambda *_a, **_k: {}),
            toast=lambda *_a, **_k: None, refresh=lambda: None, features={})
        page = AccountsPage(win)
        page.proxy_profiles = [{"id": "p1", "name": "SG DC", "endpoint": "http://1.2.3.4:8080", "username": "us•••", "status": "available"}]
        acc = {
            "id": "a" * 32, "email": "nick@example.com", "enabled": True, "budget": 5000,
            "state": "new", "health": "UNKNOWN", "chat_mode": "auto", "threads": 1,
            "proxy_mode": "custom", "proxy_endpoint": "http://9.8.7.6:8080", "proxy_username": "al•••",
            "proxy_label": "9.8.7.6:8080 (al•••)",
        }
        page.on_state({"accounts": [acc]})
        self.assertEqual(page.table.columnCount(), 10)
        self.assertEqual(page.table.item(0, 5).text(), "9.8.7.6:8080 (al•••)")

        page.save = lambda *args, **kwargs: saved.append((args, kwargs))
        dlg = AccountDialog(page, acc)
        try:
            self.assertEqual(dlg.proxy_mode.currentData(), "custom")
            self.assertFalse(dlg.proxy_profile_wrap.isVisible())
            dlg.proxy_mode.setCurrentIndex(dlg.proxy_mode.findData("profile"))
            self.assertFalse(dlg.proxy_custom_wrap.isVisible())
            self.assertEqual(dlg.proxy_profile.currentData(), "p1")
            dlg.save()
        finally:
            dlg.close()
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0][1]["proxy_mode"], "profile")
        self.assertEqual(saved[0][1]["proxy_profile_id"], "p1")


if __name__ == "__main__":
    unittest.main()
