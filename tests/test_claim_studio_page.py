"""Trang Claim Studio (giao diện): dán prompt hoặc lấy từ dự án, thư mục lưu, nút Chạy/Dừng, tiến độ và lỗi."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    HAS_QT = True
except ImportError:
    HAS_QT = False

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "claim_mau.json"
START = "/api/claim-studio/start"
STOP = "/api/claim-studio/stop"


class _FakeWindow:
    def __init__(self, api):
        self.api = api
        self.messages: list[tuple[str, bool]] = []

    def toast(self, message, error=False):
        self.messages.append((message, error))


class _FakeApi:
    def __init__(self):
        self.posts: list[tuple[str, dict]] = []
        self.gets: list[str] = []
        self.state: dict = {"running": False, "rows": []}
        self.start_reply: dict = {"ok": True, "running": True, "total": 2, "folder": ""}
        self.error: Exception | None = None

    def get(self, path):
        self.gets.append(path)
        return self.state

    def post(self, path, body=None, timeout=None):
        self.posts.append((path, body))
        if self.error:
            raise self.error
        return self.start_reply if path == START else {"ok": True}


def _sync_call(fn, done=None, ok_message=None, refresh=True, *, on_error=None, quiet=False):
    """Thay Page.call: chạy ngay trên luồng test."""
    try:
        result = fn()
    except Exception as error:  # noqa: BLE001 - giống Page.call: mọi lỗi đi vào on_error
        if on_error:
            on_error(str(error))
        return
    if done:
        done(result)


def _fake_parse(text):
    blocks = text.split("\n\n") if "\n\n" in text.strip() else text.splitlines()
    return [b.strip() for b in blocks if b.strip()]


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class ClaimStudioPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from hanaqt.settings_store import prefs

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # tùy chọn giao diện ghi vào tệp tạm, không đụng cài đặt thật của người dùng
        settings = QSettings(str(self.root / "prefs.ini"), QSettings.Format.IniFormat)
        for patcher in (
            mock.patch.object(prefs, "_s", settings),
            mock.patch.dict(sys.modules, {"runner.claim_studio.batch": types.SimpleNamespace(parse_prompts=_fake_parse)}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.api = _FakeApi()
        self.window = _FakeWindow(self.api)
        self.page = self.make_page()
        self.save_dir = self.root / "Ảnh của tôi & bạn"
        self.save_dir.mkdir()
        self.project_dir = self.root / "Chuyến đò cuối cùng"
        self.project_dir.mkdir()
        shutil.copy(FIXTURE, self.project_dir / "du_an.json")

    def make_page(self):
        from hanaqt.pages.claim_studio import ClaimStudioPage

        page = ClaimStudioPage(self.window)
        page.call = _sync_call
        self.addCleanup(lambda: page.timer.stop())  # giữ trang sống tới hết test
        return page

    def choose_save_folder(self, page=None):
        with mock.patch("hanaqt.pages.claim_studio.QFileDialog.getExistingDirectory", return_value=str(self.save_dir)):
            (page or self.page).choose_folder()

    def start_paste_run(self, text="một\nhai"):
        self.choose_save_folder()
        self.page.prompt_box.setPlainText(text)
        batch = str(self.save_dir / "Đợt 1")
        self.api.start_reply = {"ok": True, "running": True, "total": 2, "folder": batch}
        self.api.state = {"running": True, "rows": [{"scene": 1, "state": "waiting"}, {"scene": 2, "state": "waiting"}]}
        self.page.toggle_run()
        return batch

    def cell(self, r, c):
        return self.page.table.item(r, c).text()

    def assertErrorToast(self, text):
        self.assertTrue(self.window.messages, "không có thông báo")
        message, error = self.window.messages[-1]
        self.assertTrue(error)
        self.assertIn(text, message)

    # ---- dán prompt ----
    def test_typing_prompts_updates_count_and_table(self):
        self.page.prompt_box.setPlainText("một\nhai\nba")
        self.assertEqual(self.page.count_label.text(), "3 prompt")
        self.assertEqual(self.page.table.rowCount(), 3)
        self.assertEqual([self.cell(1, c) for c in range(4)], ["2", "hai", "Chờ", ""])
        self.assertIn("Xong 0/3", self.page.summary_label.text())

    def test_flow_manager_syncs_profiles_with_claim(self):
        from hanaqt.pages.flow_accounts import FlowAccountsPage
        manager = FlowAccountsPage(self.window)
        manager.loaded({"running": False, "accounts": [
            dict(id=n, state="idle", exists=n == 1, done=0, error=0, review=0) for n in range(1, 11)]})
        self.assertEqual(manager.table.rowCount(), 1)
        with mock.patch("hanaqt.pages.flow_accounts.QInputDialog.getItem", side_effect=lambda *a: (a[3][0], True)), \
                mock.patch("hanaqt.pages.flow_accounts.QInputDialog.getText", return_value=("Studio B", True)):
            manager.add_account()
        self.assertEqual(manager.table.rowCount(), 2)
        manager.table.cellWidget(0, 0).click()
        self.page.on_show()
        self.assertFalse(self.page.accounts[1].isChecked())
        self.assertTrue(self.page.accounts[2].isChecked())
        self.assertIn("Studio B", self.page.profile.itemText(1))
        with mock.patch("hanaqt.pages.flow_accounts.confirm", return_value=True):
            manager.remove(2)
        self.page.on_show()
        self.assertEqual(self.page.profile.findData(2), -1)
        self.assertFalse(self.page.accounts[2].isChecked())

    def test_paste_mode_sends_raw_text_folder_and_options(self):
        self.page.paced.setChecked(False)
        self.assertEqual(self.page.parallel.value(), 4)
        self.page.quality.setCurrentIndex(1)
        self.page.parallel.setValue(7)
        batch = self.start_paste_run("một\n\nhai\ntiếp")
        self.assertEqual(self.api.posts, [(START, {"prompts": "một\n\nhai\ntiếp", "folder": str(self.save_dir),
                                                   "quality": "2k", "parallel": 7})])
        query = parse_qs(urlsplit(self.api.gets[-1]).query)
        self.assertEqual(query, {"folder": [batch]})
        self.assertTrue(self.page._running)
        self.assertIn("Dừng", self.page.run_btn.text())
        self.assertTrue(self.page.prompt_box.isReadOnly())

    def test_missing_prompt_or_folder_is_reported_and_nothing_is_sent(self):
        self.page.toggle_run()
        self.assertErrorToast("prompt")
        self.page.prompt_box.setPlainText("một")
        self.page.toggle_run()
        self.assertErrorToast("thư mục lưu")
        self.choose_save_folder()
        self.save_dir.rmdir()
        self.page.toggle_run()
        self.assertErrorToast("Không tìm thấy")
        self.assertEqual(self.api.posts, [])

    def test_save_folder_is_remembered(self):
        self.choose_save_folder()
        reopened = self.make_page()
        self.assertEqual(reopened.folder_edit.text(), str(self.save_dir))

    def test_start_failure_is_shown_and_can_be_retried(self):
        self.choose_save_folder()
        self.page.prompt_box.setPlainText("một")
        self.api.error = RuntimeError("Claim Studio đang chạy.")
        self.page.toggle_run()
        self.assertErrorToast("đang chạy")
        self.assertIn("đang chạy", self.page.error_note.text.text())
        self.assertFalse(self.page._running)
        self.assertTrue(self.page.run_btn.isEnabled())
        self.assertFalse(self.page.prompt_box.isReadOnly())

    # ---- dự án ----
    def test_project_mode_fills_prompts_and_sends_project(self):
        self.page.open_project(self.project_dir)
        self.assertEqual(self.page.count_label.text(), "2 prompt")
        self.assertEqual(self.page.prompt_box.toPlainText().count("\n\n"), 1)
        self.assertIn("Chuyến đò cuối cùng", self.page.mode_label.text())
        self.assertEqual(self.page.folder_edit.text(), str(self.project_dir / "Ảnh"))
        self.assertEqual(parse_qs(urlsplit(self.api.gets[-1]).query), {"project": [str(self.project_dir)]})
        self.page.toggle_run()
        self.assertEqual(self.api.posts, [(START, {"project": str(self.project_dir), "kind": "image",
                                                   "quality": "1k", "parallel": 1, "paced": True})])

    def test_editing_project_text_switches_back_to_paste_mode(self):
        self.choose_save_folder()
        self.page.open_project(self.project_dir)
        self.assertFalse(self.page.folder_btn.isEnabled())
        self.page.prompt_box.setPlainText("prompt mới")
        self.assertIsNone(self.page.project_path)
        self.assertIn("Chế độ dán prompt", self.page.mode_label.text())
        self.assertEqual(self.page.folder_edit.text(), str(self.save_dir))
        self.assertTrue(self.page.folder_btn.isEnabled())
        self.page.toggle_run()
        self.assertEqual(self.api.posts[-1][1]["prompts"], "prompt mới")
        self.assertNotIn("project", self.api.posts[-1][1])

    def test_folder_without_du_an_json_is_reported(self):
        self.page.open_project(self.save_dir)
        self.assertIsNone(self.page.project_path)
        self.assertErrorToast("du_an.json")

    def test_opening_a_project_does_not_show_an_older_run_error(self):
        self.api.state = {"running": False, "rows": [{"scene": 1, "state": "done"}, {"scene": 2, "state": "waiting"}],
                          "error": "lỗi của đợt khác"}
        self.page.open_project(self.project_dir)
        self.assertEqual(self.cell(0, 2), "Xong")
        self.assertTrue(self.page.error_note.isHidden())

    # ---- tiến độ ----
    def test_progress_summary_and_error_detail(self):
        self.start_paste_run()
        self.api.state = {"running": True, "rows": [{"scene": 1, "state": "done", "detail": ""},
                                                    {"scene": 2, "state": "error", "detail": "Flow từ chối prompt"}]}
        self.page._poll()
        self.assertEqual([self.cell(1, c) for c in range(4)], ["2", "hai", "Lỗi", "Flow từ chối prompt"])
        self.assertEqual(self.page.summary_label.text(), "Xong 1/2 · lỗi 1")

    def test_blocked_run_shows_the_reason_and_resets_the_button(self):
        self.start_paste_run()
        self.api.state = {"running": False, "rows": [], "error": "",
                          "report": {"done": [], "errors": {}, "uncertain": [], "blocked": "Cần đăng nhập Flow", "stopped": True}}
        self.page._poll()
        self.assertFalse(self.page._running)
        self.assertFalse(self.page.timer.isActive())
        self.assertFalse(self.page.error_note.isHidden())
        self.assertIn("Cần đăng nhập Flow", self.page.error_note.text.text())
        self.assertIn("Tạo ảnh hàng loạt", self.page.run_btn.text())

    def test_server_error_is_shown_as_plain_text(self):
        self.start_paste_run()
        self.api.state = {"running": False, "rows": [], "error": "Không mở được <Chrome>", "report": None}
        self.page._poll()
        self.assertIn("&lt;Chrome&gt;", self.page.error_note.text.text())

    def test_finished_run_tells_where_the_images_are(self):
        batch = self.start_paste_run()
        self.api.state = {"running": False, "rows": [{"scene": 1, "state": "done"}, {"scene": 2, "state": "done"}],
                          "report": {"done": [1, 2], "errors": {}, "uncertain": [], "blocked": "", "stopped": False}}
        self.page._poll()
        self.assertIn(batch, self.page.status_label.text())
        self.assertTrue(self.page.error_note.isHidden())
        self.assertEqual(self.page.summary_label.text(), "Xong 2/2 · lỗi 0")

    def test_stop_waits_for_the_run_to_end(self):
        self.start_paste_run()
        self.page.toggle_run()
        self.assertEqual(self.api.posts[-1], (STOP, {}))
        self.assertFalse(self.page.run_btn.isEnabled())
        self.page._poll()
        self.assertEqual(self.page.status_label.text(), "Đang dừng, chờ các ảnh đang tạo dở về nốt…")
        self.api.state = {"running": False, "rows": [], "report": {"stopped": True, "blocked": ""}}
        self.page._poll()
        self.assertTrue(self.page.run_btn.isEnabled())
        self.assertIn("Đã dừng.", self.page.status_label.text())

    # ---- mở trang ----
    def test_opening_the_page_resumes_a_run_in_progress(self):
        self.api.state = {"running": True, "rows": [{"scene": 1, "state": "running", "prompt": "cảnh cũ"}]}
        self.page.on_show()
        self.assertEqual(self.api.gets, ["/api/claim-studio/state"])
        self.assertTrue(self.page._running)
        self.assertTrue(self.page.timer.isActive())
        self.assertIn("Dừng", self.page.run_btn.text())
        self.assertEqual([self.cell(0, c) for c in range(3)], ["1", "cảnh cũ", "Đang tạo"])

    def test_resumed_project_run_shows_its_prompts(self):
        self.api.state = {"running": True, "project": str(self.project_dir), "rows": [{"scene": 1, "state": "running"}]}
        self.page.on_show()
        self.assertIn("Korean", self.cell(0, 1))

    def test_reopening_the_page_keeps_prompts_that_were_not_run(self):
        self.page.prompt_box.setPlainText("một\nhai")
        self.api.state = {"running": False, "rows": [{"scene": 1, "state": "done"}], "error": "lỗi cũ"}
        self.page.on_show()
        self.assertEqual(self.page.table.rowCount(), 2)
        self.assertTrue(self.page.error_note.isHidden())

    def test_late_reply_for_another_view_is_ignored(self):
        pending = []
        self.page.call = lambda fn, done=None, **_kw: pending.append((fn, done))
        self.page._poll()
        self.page.prompt_box.setPlainText("một\nhai")
        self.page.call = _sync_call
        fn, done = pending[0]
        done({"running": False, "rows": [{"scene": 9, "state": "error"}], "error": "lỗi cũ"})
        self.assertEqual(self.cell(0, 1), "một")
        self.assertTrue(self.page.error_note.isHidden())

    def test_parallel_is_limited(self):
        from runner.claim_studio.flow_driver import MAX_FLOW_PARALLEL

        self.assertEqual((self.page.parallel.minimum(), self.page.parallel.maximum()), (1, MAX_FLOW_PARALLEL))
        self.assertEqual([self.page.quality.itemData(i) for i in range(self.page.quality.count())], ["1k", "2k", "4k"])


if __name__ == "__main__":
    unittest.main()
