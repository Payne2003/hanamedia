"""Trang Claim Studio (giao diện): mở dự án, bảng cảnh, nút Chạy khi chưa nối Flow."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "claim_mau.json"


class _FakeWindow:
    def __init__(self):
        self.api = None
        self.messages: list[tuple[str, bool]] = []

    def toast(self, message, error=False):
        self.messages.append((message, error))


class ClaimStudioPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from hanaqt.pages.claim_studio import ClaimStudioPage

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.window = _FakeWindow()
        self.page = ClaimStudioPage(self.window)
        self.project_dir = self.root / "Chuyến đò cuối cùng"
        self.project_dir.mkdir()
        shutil.copy(FIXTURE, self.project_dir / "du_an.json")

    def tearDown(self):
        self.page.timer.stop()
        self.tmp.cleanup()

    def test_opening_a_project_fills_the_scene_table(self):
        self.page.open_project(self.project_dir)
        self.assertEqual(self.page.table.rowCount(), 2)
        self.assertEqual(self.page.table.item(0, 0).text(), "1")
        self.assertEqual(self.page.table.item(1, 0).text(), "2")
        self.assertEqual(self.page.table.item(0, 2).text(), "Chờ")
        self.assertIn("2 cảnh", self.page.project_label.text())

    def test_render_shows_server_states_and_finishes_run(self):
        self.page.open_project(self.project_dir)
        self.page._running = True
        self.page._render({"running": True, "rows": [{"scene": 1, "state": "running"}, {"scene": 2, "state": "done"}]})
        self.assertEqual(self.page.table.item(0, 2).text(), "Đang tạo")
        self.assertEqual(self.page.table.item(1, 2).text(), "Xong")
        self.assertTrue(self.page._running)
        self.page._render({"running": False, "rows": [], "report": {"done": [1], "errors": {}, "uncertain": []}})
        self.assertFalse(self.page._running)
        self.assertIn("Xong: 1 cảnh", self.page.status_label.text())

    def test_folder_without_du_an_json_is_reported(self):
        empty = self.root / "trong"
        empty.mkdir()
        self.page.open_project(empty)
        self.assertIsNone(self.page.project)
        self.assertTrue(self.window.messages and self.window.messages[-1][1])

    def test_run_without_project_asks_to_open_one(self):
        self.page.toggle_run()
        self.assertFalse(self.page._running)
        self.assertTrue(self.window.messages and self.window.messages[-1][1])

    def test_quality_options_follow_the_kind(self):
        self.page.kind.setCurrentIndex(0)
        image_values = [self.page.quality.itemData(i) for i in range(self.page.quality.count())]
        self.assertEqual(image_values, ["1k", "2k", "4k"])
        self.page.kind.setCurrentIndex(1)
        video_values = [self.page.quality.itemData(i) for i in range(self.page.quality.count())]
        self.assertEqual(video_values, ["720p", "1080p"])

    def test_parallel_is_limited_to_one_to_fifty(self):
        self.assertEqual(self.page.parallel.minimum(), 1)
        self.assertEqual(self.page.parallel.maximum(), 50)


if __name__ == "__main__":
    unittest.main()
