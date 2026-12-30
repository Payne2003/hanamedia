"""Chạy video bằng API: không tự chuyển sang tài khoản Muse, video đã trả tiền luôn lấy lại được từ đúng nơi đã đặt."""
import io
import tempfile
import urllib.error
import time
import unittest
from pathlib import Path
from unittest import mock

from runner import grok_api, kvapi, muse_api
from runner.engine import Engine
from runner.store import Store

KEY = "KEY-1234567890abcdef"


def wait_for(check, seconds=8):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return False


class ApiRunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root / "queue.db")
        self.store.save_setting("output_folder", str(self.root))
        self.store.save_setting("muse_method", "api")
        muse_api.apply_choice(self.store, "grok")
        self.store.enqueue(["Leopard walks."], 1, "a" * 32)

    def engine(self, key=KEY):
        engine = Engine(self.store, self.root / "engine-data")
        engine.muse_key = lambda: key
        self.addCleanup(engine.shutdown)
        return engine

    def job(self):
        with self.store.connect() as db:
            return dict(db.execute("SELECT * FROM jobs").fetchone())

    def sent_job(self, source="grok"):
        job = self.store.claim_api(1)
        self.store.submitting(job["id"])
        self.store.api_started(job["id"], "paid_1", source)
        return job["id"]

    def finished(self, module, asked):
        def download(key, video_id, target, **_kw):
            asked.append((module.__name__, key, video_id))
            Path(target).write_bytes(b"\0" * 2048)
            return Path(target)
        return (mock.patch.object(module, "wait_video", return_value={"status": "done"}),
                mock.patch.object(module, "download_video", download))

    def test_wibi_maintenance_returns_unpaid_video_to_queue(self):
        muse_api.apply_choice(self.store, "wibi")
        engine = self.engine()
        refusal = urllib.error.HTTPError("https://api.wibi.pro/v1/jobs", 503, "busy", {},
                                         io.BytesIO(b'{"error":{"code":"maintenance"}}'))
        with mock.patch("urllib.request.urlopen", side_effect=refusal) as send:
            engine.work_api(self.store.claim_api(1))
        send.assert_called_once()
        job = self.job()
        self.assertEqual((job["status"], job["submitted"], job["source_url"]), ("waiting", 0, ""))
        self.assertIn("maintenance", job["phase"])
        self.assertGreater(engine.api_pause, time.monotonic())

    def test_missing_api_key_never_falls_back_to_muse_accounts(self):
        self.store.add_account("one@tuan89.site", "", 100)
        self.store.set_account(self.store.snapshot()["accounts"][0]["id"], "ready", "")
        engine = self.engine(key="")
        with mock.patch.object(engine, "work") as work, mock.patch.object(engine, "work_reference") as reference:
            engine.start(1, True)
            time.sleep(2.5)
        work.assert_not_called()
        reference.assert_not_called()
        self.assertEqual(self.job()["status"], "waiting")

    def test_paid_video_is_collected_from_the_provider_that_took_the_order(self):
        self.sent_job("grok")
        self.store.recover()
        muse_api.apply_choice(self.store, "kvapi-muse-2")  # đổi nguồn rồi mở lại app, bộ chạy đang tắt, chạy bằng tài khoản
        self.store.save_setting("muse_method", "browser")
        asked = []
        waiting, download = self.finished(grok_api, asked)
        with waiting, download, mock.patch.object(kvapi, "wait_video", side_effect=AssertionError("hỏi nhầm nơi")):
            self.engine()
            self.assertTrue(wait_for(lambda: self.job()["status"] != "running"))
        self.assertEqual(self.job()["status"], "done", self.job()["error"])
        self.assertEqual(asked, [("runner.grok_api", KEY, "paid_1")])

    def test_resume_waits_until_the_key_is_loaded(self):
        self.sent_job()
        engine = self.engine(key="")
        engine.changed.set()
        time.sleep(1.3)
        self.assertEqual(self.job()["status"], "running")
        asked = []
        waiting, download = self.finished(grok_api, asked)
        with waiting, download:
            engine.muse_key = lambda: KEY
            self.assertTrue(wait_for(lambda: self.job()["status"] == "done"), self.job()["error"])

    def test_failed_download_can_be_fetched_again_without_a_new_order(self):
        engine = self.engine()
        lost = muse_api.MuseAPIError("mất mạng", "network")
        with mock.patch.object(grok_api, "create_video", return_value={"id": "paid_1"}) as create, \
                mock.patch.object(grok_api, "wait_video", side_effect=lost):
            engine.work_api(self.store.claim_api(1), str(self.root))
        job = self.job()
        self.assertEqual((job["status"], job["api_source"]), ("error", "grok"))
        self.assertIn("Lấy video đã tạo", job["error"])
        asked = []
        waiting, download = self.finished(grok_api, asked)
        with waiting, download, mock.patch.object(grok_api, "create_video", side_effect=AssertionError("đặt lại")):
            engine.fetch(job["id"])
            self.assertTrue(wait_for(lambda: self.job()["status"] == "done"), self.job()["error"])
        self.assertEqual((create.call_count, asked[0][2]), (1, "paid_1"))

    def test_full_disk_after_payment_tells_the_user_the_video_can_be_fetched(self):
        engine = self.engine()
        with mock.patch.object(grok_api, "create_video", return_value={"id": "paid_1"}), \
                mock.patch.object(grok_api, "wait_video", return_value={}), \
                mock.patch.object(grok_api, "download_video", side_effect=OSError(28, "No space left on device")):
            engine.work_api(self.store.claim_api(1), str(self.root))
        self.assertIn("Lấy video đã tạo", self.job()["error"])


if __name__ == "__main__":
    unittest.main()
