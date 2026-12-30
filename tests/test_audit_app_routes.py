"""Các đường API của Image Studio, Lịch sử và Chạy theo lượt."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import app as app_mod
from runner.engine import Engine
from runner.store import Store
from tests.test_audit_studio import png


class Routes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        patcher = mock.patch.object(app_mod, "DATA", root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = Store(root / "studio.sqlite3")
        self.store.save_setting("claude_folder", str(root / "HanaMedia"))
        self.engine = Engine(self.store, root)
        self.srv = app_mod.AppServer(0, self.store, self.engine)
        self.srv.license.check = lambda *_a, **_k: True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.close)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.srv.automation.shutdown()
        self.engine.shutdown()

    def call(self, path, body=None):
        request = urllib.request.Request(self.srv.origin + path, method="GET" if body is None else "POST",
                                         data=None if body is None else json.dumps(body).encode(),
                                         headers={"Origin": self.srv.origin, "X-Runner-Key": self.srv.secret,
                                                  "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_create_image_runs_the_job_but_not_old_leftovers(self):
        auto, ran, done = self.srv.automation, [], threading.Event()

        def execute(job_id, **_kw):
            ran.append(job_id)
            auto.state_machine.transition(job_id, "FAILED", error_code="X", detail="test")
            done.set()
        old = auto.enqueue_job(prompt="việc cũ", kind="image", provider="google_flow")["job_id"]
        with mock.patch.object(auto, "execute_job", execute):
            code, res = self.call("/api/image-studio/generate", {"prompt": "Neon city", "provider": "google_flow", "start": True})
            self.assertEqual(code, 200, res)
            self.assertTrue(done.wait(5), "không có gì chạy tác vụ")
        self.assertEqual(ran, [res["job_id"]])
        self.assertEqual(auto.get_job(old)["state"], "PAUSED")
        self.assertEqual(self.call(f"/api/automation/job/{res['job_id']}")[1]["job"]["error_detail"], "test")

    def test_finished_image_appears_in_the_library(self):
        path = Path(self.store.path).parent / "image_aj_1.png"
        path.write_bytes(png(64, 64))
        self.srv.automation._record_scene_output({"kind": "image", "job_id": "aj_1"}, str(path), "")
        images = self.store.library_images()
        self.assertEqual(len(images), 1)
        entry = self.call("/api/history?kind=images")[1]["items"][0]
        self.assertTrue(Path(entry["path"]).is_file())

    def test_send_to_video_counts_quota_and_wakes_the_runner(self):
        self.engine.changed.clear()
        with mock.patch.object(self.srv.license, "reserve_jobs", return_value=None) as reserve, \
                mock.patch.object(self.engine.changed, "set") as wake:
            self.assertEqual(self.call("/api/image-studio/send-to-video", {"prompt": "x", "engine": "muse"})[0], 200)
        reserve.assert_called_once_with(1)
        wake.assert_called()
        with mock.patch.object(self.srv.license, "reserve_jobs", side_effect=PermissionError("Hết quota video")):
            code, res = self.call("/api/image-studio/send-to-video", {"prompt": "y", "engine": "muse"})
        self.assertEqual((code, res["license"]), (403, True))

    def test_veo_says_the_reference_image_was_not_sent(self):
        res = self.call("/api/image-studio/send-to-video", {"prompt": "x", "engine": "veo", "reference_token": "a" * 32})[1]
        self.assertTrue(res["reference_skipped"])

    def test_turning_rotation_off_releases_accounts_still_learning(self):
        self.store.add_account("one@tuan89.site", "", 100)
        with self.store.connect() as db:
            db.execute("UPDATE accounts SET proxy_mode='briefing',proxy_profile_id='p1'")
        self.assertEqual(self.store.accounts_using_proxy_profile("p1"), ["one@tuan89.site"])
        self.store.setup_rotation(False)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT proxy_mode FROM accounts").fetchone()[0], "profile")

    def test_changing_the_api_source_clears_the_old_pause(self):
        self.engine.api_pause, self.engine.api_note = 9e9, "khóa sai"
        self.assertEqual(self.call("/api/muse-api", {"choice": "grok"})[0], 200)
        self.assertEqual((self.engine.api_pause, self.engine.api_note), (0.0, ""))


if __name__ == "__main__":
    unittest.main()
