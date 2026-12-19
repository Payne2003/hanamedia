"""Chạy tự động xong một video → tự tách sườn theo hồi (nối cách tự động với cách làm theo sườn)."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from runner import claude_bridge as bridge
from runner import release_notes
from runner.autorun import AutoRunner


class FakeFlows:
    runs = {}

    def running(self, slug):
        return False


class AutoOutlineTests(unittest.TestCase):
    def run_chat(self, after):
        with tempfile.TemporaryDirectory() as temp:
            video = Path(temp) / "a.mp4"
            video.write_bytes(b"v")
            flows = FakeFlows()
            flows.open_chat = lambda slug, engine, project="": None
            runner = AutoRunner(flows, lambda v: {"name": "a"}, pick=lambda pref: "claude", poll=.02,
                                chat=lambda: True, done=lambda slug, name: True, after=after)
            runner.enqueue(video)
            for _ in range(200):
                if runner.history:
                    break
                time.sleep(.02)
            return runner.history[0]

    def test_after_runs_when_video_finishes(self):
        calls = []
        entry = self.run_chat(lambda slug, project, engine: calls.append((slug, project, engine)) or "Đang tách sườn.")
        self.assertTrue(entry["ok"])
        self.assertEqual(calls, [("wildlife", "a", "claude")])
        self.assertIn("Đang tách sườn.", entry["message"])

    def test_after_error_keeps_video_ok(self):
        def boom(*_):
            raise RuntimeError("máy chưa cài")
        entry = self.run_chat(boom)
        self.assertTrue(entry["ok"])
        self.assertIn("Chưa tự tách sườn được", entry["message"])

    def test_outline_source_prefers_script(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "output" / "clip"
            out.mkdir(parents=True)
            self.assertIsNone(bridge.outline_source(temp, "clip"))
            (out / "hanamedia_clip.json").write_text("{}", encoding="utf-8")
            self.assertEqual(bridge.outline_source(temp, "clip").name, "hanamedia_clip.json")
            (out / "kich-ban_clip.md").write_text("# kb", encoding="utf-8")
            self.assertEqual(bridge.outline_source(temp, "clip").name, "kich-ban_clip.md")
            self.assertIsNone(bridge.outline_source(temp, "khac"))

    def test_app_auto_outline_starts_extract(self):
        import app
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "output" / "clip"
            out.mkdir(parents=True)
            (out / "kich-ban_clip.md").write_text("# kb", encoding="utf-8")
            settings = {"claude_folder": temp}
            fake = mock.Mock()
            fake.store.setting = lambda key, default=None: settings.get(key, default)
            cls = app.AppServer
            message = cls.auto_outline(fake, "wildlife", "clip", "claude")
            fake.skills.outlines.extract.assert_called_once()
            args, kwargs = fake.skills.outlines.extract.call_args
            self.assertEqual(args[:2], ("claude", "auto"))
            self.assertTrue(kwargs["input_file"].endswith("kich-ban_clip.md"))
            self.assertIn("Sườn kịch bản", message)
            fake.skills.outlines.extract.reset_mock()
            settings["auto_outline"] = False
            self.assertEqual(cls.auto_outline(fake, "wildlife", "clip", "claude"), "")
            self.assertEqual(cls.auto_outline(fake, "thoai-phim", "clip", "claude"), "")
            fake.skills.outlines.extract.assert_not_called()

    def test_popup_has_guide(self):
        first = release_notes.CURRENT_RELEASE["items"][0]
        self.assertIn("sườn", first["title"].lower())
        self.assertEqual(first["action_page"], "skills")
        self.assertTrue(first["steps"])
        self.assertEqual(release_notes.CURRENT_RELEASE["id"], release_notes.LATEST_RELEASE_ID)


if __name__ == "__main__":
    unittest.main()
