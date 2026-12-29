"""Dịch vụ Claim Studio phía server: từ chối video, đọc trạng thái, không mở Chrome thật."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
