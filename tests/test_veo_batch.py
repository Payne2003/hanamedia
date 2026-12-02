import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from runner.store import Store
from runner.veo_batch import VeoBatch, flow_home_url


def write_video(path):
    boxes = [(b"ftyp", b"isom"), (b"moov", b""), (b"mdat", b"x" * 1100)]
    path.write_bytes(b"".join(struct.pack(">I4s", len(data) + 8, kind) + data for kind, data in boxes))
    return path


class VeoBatchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.flow = Mock()
        self.engine = SimpleNamespace(closing=False, flow_status="", queue_flow=Mock())
        self.license = Mock()
        self.store = Store(self.root / "test.db")
        self.queue = VeoBatch(self.store, self.engine, self.license, self.root)
        self.queue.output.mkdir()
        self.project = "https://flow.google.com/project/example"
        self.keys = []
        self.sent = []
        self.state = {"url": "https://flow.google.com", "onProject": False}
        self.current_prompt = None
        self.flow.call.side_effect = self.call

    def call(self, method, *args):
        if method == "state":
            return self.state
        if method == "openNewProject":
            self.state = {"url": self.project, "onProject": True}
            return {"ok": True, "url": self.project}
        if method == "setPrompt":
            self.current_prompt = args[0]
        if method == "snapshot":
            return {"keys": list(self.keys)}
        if method == "clickGenerateAndConfirm":
            active = next(job for job in self.queue.status()["jobs"] if job["status"] == "submitted")
            self.assertEqual(active["prompt"], self.current_prompt)
            self.sent.append(self.current_prompt)
            self.keys.append("result-" + str(len(self.sent)))
            return {"ok": True, "evidence": {}}
        if method == "watch":
            return {"state": "done", "tile": {"key": self.keys[-1], "isVideo": True}}
        return {"ok": True}

    def queue_prompts(self):
        self.queue.enqueue("Dawn\n\nDusk", "Veo 3.1 - Fast", "16:9")

    def jobs(self):
        return {job["prompt"]: job for job in self.queue.status()["jobs"]}

    def test_batch_submits_each_prompt_in_order_and_saves_one_video_per_job(self):
        self.queue_prompts()
        self.queue.start()
        self.queue.start()
        self.engine.queue_flow.assert_called_once()
        with patch("runner.veo_batch.wait_download", side_effect=lambda folder, *_: write_video(folder / "result.mp4")):
            self.queue.process(self.flow, self.root)
        self.assertEqual(self.sent, ["Dawn", "Dusk"])
        self.assertEqual(self.license.reserve_jobs.call_count, 2)
        for job in self.jobs().values():
            self.assertEqual(job["status"], "done")
            self.assertTrue((self.queue.output / (job["id"] + ".mp4")).is_file())

    def test_unknown_submission_stops_without_requeueing_or_refunding(self):
        self.queue_prompts()

        def lost_confirmation(method, *args):
            if method == "clickGenerateAndConfirm":
                raise RuntimeError("Browser connection lost")
            return self.call(method, *args)

        self.flow.call.side_effect = lost_confirmation
        self.queue.process(self.flow, self.root)
        jobs = self.jobs()
        self.assertEqual(jobs["Dawn"]["status"], "uncertain")
        self.assertIn(self.project, jobs["Dawn"]["detail"])
        self.assertEqual(jobs["Dusk"]["status"], "waiting")
        self.license.reserve_jobs.assert_called_once_with(1)
        self.license.refund_jobs.assert_not_called()
        with self.assertRaises(ValueError):
            self.queue.retry(jobs["Dawn"]["id"])

    def test_restart_preserves_submission_uncertainty_but_recovers_preparation(self):
        self.queue_prompts()
        jobs = self.jobs()
        self.queue.update(jobs["Dawn"]["id"], "preparing")
        self.queue.update(jobs["Dusk"]["id"], "submitted", self.project)
        self.queue = VeoBatch(self.store, self.engine, self.license, self.root)
        self.assertEqual(self.jobs()["Dawn"]["status"], "waiting")
        self.assertEqual(self.jobs()["Dusk"]["status"], "uncertain")
        self.assertIn(self.project, self.jobs()["Dusk"]["detail"])

    def test_account_url_keeps_google_account_path_and_rejects_external_urls(self):
        account = "https://flow.google.com/u/2/?pli=1"
        self.assertEqual(flow_home_url(account), account)
        for url in ("https://flow.google.com.evil.example/u/2/", "https://flow.google.com/project/test"):
            with self.assertRaises(ValueError):
                flow_home_url(url)

    def test_account_redirect_stops_before_creating_project(self):
        self.queue_prompts()
        self.state["url"] = "https://flow.google.com/u/0/"
        self.queue.process(self.flow, self.root, "https://flow.google.com/u/2/?pli=1")
        self.flow.call.assert_called_once_with("state")
        self.assertEqual(self.jobs()["Dawn"]["status"], "error")
        self.assertEqual(self.jobs()["Dusk"]["status"], "waiting")
        self.license.reserve_jobs.assert_not_called()

    def test_pause_after_current_video_leaves_other_prompt_waiting(self):
        self.queue_prompts()

        def pause_on_watch(method, *args):
            if method == "watch":
                self.queue.pause()
            return self.call(method, *args)

        self.flow.call.side_effect = pause_on_watch
        with patch("runner.veo_batch.wait_download", return_value=write_video(self.root / "result.mp4")):
            self.queue.process(self.flow, self.root)
        self.assertEqual(self.jobs()["Dawn"]["status"], "done")
        self.assertEqual(self.jobs()["Dusk"]["status"], "waiting")
