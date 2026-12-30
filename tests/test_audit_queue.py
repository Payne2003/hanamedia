"""Hàng đợi và màn Studio: các lỗi tìm thấy khi rà soát từng tính năng."""
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from runner.store import Store

try:
    import PySide6  # noqa: F401
    HAS_QT = True
except ImportError:
    HAS_QT = False


class QueueStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "studio.sqlite3")
        for mail in ("one@tuan89.site", "two@tuan89.site"):
            self.store.add_account(mail, "", 1000)
        self.accounts = [a["id"] for a in self.store.snapshot()["accounts"]]
        for account in self.accounts:
            self.store.set_account(account, "ready", "")

    def add(self, account=None):
        self.store.enqueue(["A red boat on a lake"], 1, str(uuid.uuid4()), options={"account_id": account})
        return self.store.snapshot()["jobs"][0]["id"]

    def set(self, job_id, **fields):
        with self.store.connect() as db:
            db.execute(f"UPDATE jobs SET {','.join(k + '=?' for k in fields)} WHERE id=?", (*fields.values(), job_id))

    def test_job_being_redownloaded_cannot_be_deleted_edited_or_rerun(self):
        job_id = self.add()
        self.set(job_id, status="downloading", submitted=1)
        for action in (lambda: self.store.delete_jobs([job_id]), lambda: self.store.rerun(job_id, True),
                       lambda: self.store.update_job(job_id, "Another prompt")):
            with self.assertRaisesRegex(ValueError, "tải"):
                action()
        self.assertEqual(self.store.get_job(job_id)["status"], "downloading")

    def test_retry_and_rerun_keep_the_account_the_user_picked(self):
        picked = self.accounts[1]
        job_id = self.add(picked)
        self.set(job_id, status="error", submitted=0)
        self.store.retry(job_id)
        self.assertEqual(self.store.get_job(job_id)["assigned_account_id"], picked)
        self.set(job_id, status="done", submitted=1)
        self.store.rerun(job_id, True)
        self.assertEqual(self.store.get_job(job_id)["assigned_account_id"], picked)

    def test_redownload_crash_does_not_leave_job_stuck(self):
        from runner.muse_video_network import MuseVideoNetworkRunner
        job_id = self.add()
        self.set(job_id, status="download_failed", submitted=1, network_mode=1, download_url="https://muse.ai/v.mp4")
        runner = MuseVideoNetworkRunner(self.store, None, Path(self.tmp.name))
        self.addCleanup(runner.shutdown)
        import threading
        with mock.patch.object(runner, "_download_video_for_job", side_effect=RuntimeError("boom")):
            runner.redownload_job(job_id)
            for thread in threading.enumerate():
                if thread.name.startswith("muse-net-redl"):
                    thread.join(10)
        job = self.store.get_job(job_id)
        self.assertEqual(job["status"], "download_failed")
        self.assertIn("Tải lại", job["error"])


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class StudioScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def run_now(self, state):
        from hanaqt.pages.studio import StudioPage
        page = mock.MagicMock()
        page.busy, page.provider, page.state, page.prompt_images, page.fixed = False, "muse", state, {}, []
        page.pending_batch = None
        page.prompts.toPlainText.return_value = "A red boat"
        page.separator.currentData.return_value = "line"
        page.mode_tabs.current.return_value = "text"
        page.cost.value.return_value = 1
        page.video_options.return_value = {"aspect": "16:9", "duration": 8, "characters": []}
        with mock.patch("hanaqt.pages.studio.prefs"):
            StudioPage.add_jobs(page, True)
        return page

    def test_api_mode_runs_without_any_muse_account(self):
        folder = {"output_folder": "D:/video"}
        page = self.run_now({"muse_method": "api", "accounts": [], "engine": folder})
        page._submit.assert_called_once()
        page = self.run_now({"muse_method": "browser", "accounts": [], "engine": folder})
        page._submit.assert_not_called()
        page = self.run_now({"muse_method": "api", "accounts": [], "engine": {}})
        page._submit.assert_not_called()

    def studio(self):
        from hanaqt.pages.studio import PromptStudio
        page = mock.MagicMock()
        page.provider, page.state = "muse", {"accounts": [], "engine": {"enabled": False}}
        page._jobs.return_value = []
        return page, PromptStudio(page)

    def test_unsaved_edit_is_not_silently_ignored_when_running_a_scene(self):
        page, studio = self.studio()
        studio.load({"id": "b" * 32, "prompt": "Old", "status": "error", "submitted": 0, "images": [], "cost": 1, "ordinal": 0})
        studio.prompt.setPlainText("New")
        studio.primary_action()
        page.post.assert_not_called()
        self.assertIn("chưa lưu", page.toast.call_args.args[0])
        studio.prompt.setPlainText("Old")
        studio.primary_action()
        self.assertEqual(page.post.call_args.args[0], "/api/retry")

    def test_fetch_button_only_when_there_is_a_video_to_fetch(self):
        from hanaqt.pages.studio import StudioPage

        def entries(source):
            page, menu = mock.MagicMock(provider="muse"), mock.MagicMock()
            StudioPage.fill_menu(page, menu, {"id": "1" * 32, "status": "error", "submitted": 1, "source_url": source})
            return [c.args[0] for c in menu.addAction.call_args_list if c.args]
        self.assertIn("Lấy video đã tạo", entries("muse-api:paid_1"))
        self.assertIn("Lấy video đã tạo", entries("https://muse.ai/c/1"))
        self.assertNotIn("Lấy video đã tạo", entries("muse-api:"))
        self.assertNotIn("Lấy video đã tạo", entries(""))

    def test_late_image_of_previous_scene_is_not_drawn_on_the_open_scene(self):
        calls = []
        with mock.patch("hanaqt.pages.studio.load_pixmap", side_effect=lambda _api, path, cb, *a: calls.append((path, cb))):
            _page, studio = self.studio()
            studio.preview = SimpleNamespace(set=lambda *a, **k: None, set_pixmap=mock.Mock())
            base = {"status": "waiting", "cost": 1, "ordinal": 0, "prompt": "x"}
            studio.load({**base, "id": "1" * 32, "images": ["a" * 32]})
            first = calls[0][1]
            studio.load({**base, "id": "2" * 32, "images": ["b" * 32]})
            first("old")
        studio.preview.set_pixmap.assert_not_called()


if __name__ == "__main__":
    unittest.main()
