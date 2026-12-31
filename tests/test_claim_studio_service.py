"""Dịch vụ Claim Studio phía server: từ chối video, đọc trạng thái, không mở Chrome thật."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import app
from runner.claim_studio import jobs as J
from runner.claim_studio.service import ClaimStudioService

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "claim_mau.json"


class ClaimStudioServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "Chuyến đò"
        self.project.mkdir()
        shutil.copy(FIXTURE, self.project / "du_an.json")
        self.service = ClaimStudioService(self.root / "profiles" / "google-flow" / "Default", self.root / "data")

    def tearDown(self):
        self.tmp.cleanup()

    def test_check_login_reads_only_selected_profile_and_releases_it(self):
        profile = self.service.profile(2)
        profile.mkdir(parents=True)
        (profile.parent / "Local State").touch()
        with mock.patch("runner.flow.FlowImageSession") as session:
            browser = session.return_value
            browser.driver.execute_script.side_effect = [
                {"host": "flow.google.com"}, {"email": "studio@example.org"}, {"signIn": True}]
            self.assertEqual(self.service.check_login(2)["email"], "studio@example.org")
            self.assertEqual(session.call_args.args[0], profile)
            self.assertEqual(self.service.check_login(2)["status"], "Cần đăng nhập")
            self.assertEqual(browser.close.call_count, 2)
            self.assertEqual(self.service.accounts()["accounts"][1]["state"], "idle")

    def test_video_start_is_refused_with_clear_message(self):
        with self.assertRaises(ValueError):
            self.service.start(str(self.project), "video", "720p", 1)

    def test_parallel_out_of_range_is_refused(self):
        with self.assertRaises(ValueError):
            self.service.start(str(self.project), "image", "1k", 0)

    def test_state_lists_every_scene_before_any_run(self):
        state = self.service.state(str(self.project))
        self.assertFalse(state["running"])
        self.assertEqual([r["scene"] for r in state["rows"]], [1, 2])
        self.assertTrue(all(r["state"] == "waiting" for r in state["rows"]))

    def test_state_without_project_is_empty(self):
        state = self.service.state(str(self.root / "khong_co"))
        self.assertEqual(state["rows"], [])

    def test_stop_without_run_is_safe(self):
        self.assertFalse(self.service.stop()["stopping"])

    def test_state_of_project_has_no_side_effects(self):
        store = J.JobStore(self.project / "claim_jobs.sqlite3")
        store.ensure("image", [1, 2])
        store.set_state("image", 1, J.RUNNING)
        for _ in range(2):  # trước đây mỗi lần hỏi trạng thái đều ghi cảnh đang chạy thành "cần kiểm tra"
            state = self.service.state(str(self.project))
        self.assertEqual(store.get("image", 1).state, J.RUNNING)
        self.assertEqual((state["project"], state["folder"]), (str(self.project), None))


class ClaimStudioRouteTests(unittest.TestCase):
    """Chỉ kiểm tra app.py chuyển đúng tham số; dịch vụ là đồ giả."""

    def setUp(self):
        self.studio = mock.Mock()
        self.handler = SimpleNamespace(server=SimpleNamespace(claim_studio=self.studio),
                                       reply=lambda data, status=200: (data, status))

    def post(self, body):
        return app.Handler.claim_studio_action(self.handler, "start", body)

    def test_prompts_body_starts_a_batch(self):
        self.post({"prompts": "a\nb", "folder": "D:/Anh", "quality": "2k", "parallel": 3})
        self.studio.start_batch.assert_called_once_with("a\nb", "D:/Anh", "2k", 3, "image")
        self.studio.start.assert_not_called()

    def test_project_body_is_unchanged(self):
        self.post({"project": "D:/Du an", "kind": "image", "quality": "1k", "parallel": 2})
        self.studio.start.assert_called_once_with("D:/Du an", "image", "1k", 2)
        self.studio.start_batch.assert_not_called()

    def test_errors_become_400(self):
        self.studio.start_batch.side_effect = ValueError("Chưa có prompt nào.")
        self.assertEqual(self.post({"prompts": "", "folder": ""}), ({"error": "Chưa có prompt nào."}, 400))

    def test_state_route_passes_folder_and_project(self):
        self.handler.allowed = lambda: True
        for query, args, kwargs in (("?folder=D%3A%5C%E1%BA%A2nh%20A", (None,), {"folder": "D:\\Ảnh A"}),
                                    ("?project=D%3A%5CB", ("D:\\B",), {"folder": None}),
                                    ("", (None,), {"folder": None})):
            self.handler.path = "/api/claim-studio/state" + query
            app.Handler.do_GET(self.handler)
            self.studio.state.assert_called_with(*args, **kwargs)


if __name__ == "__main__":
    unittest.main()
