"""Tạo ảnh hàng loạt bằng Google Flow (Chrome): cầu nối kết quả, nguồn mặc định và chuyển đổi nguồn (trình duyệt giả)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from runner import batch_flow
from runner.batch_image_store import BatchImageStore
from runner.store import Store


class _FakeFlow:
    """Thay cho FlowImages: nhận từng tác vụ như bộ chạy thật, gọi đúng các lời gọi refs."""

    script: dict = {}  # task id -> "ok" | "unsent" | "fail" | "badfile"

    def __init__(self, refs, claim, open_flow, status=None, stop=None):
        self.refs, self.claim = refs, claim

    def run(self):
        while True:
            claimed = self.claim()
            if not claimed:
                return
            task = claimed[0]
            tid = task["id"]
            mode = self.script.get(tid, "ok")
            if mode == "unsent":
                self.refs.unsubmit(tid)
                continue
            self.refs.submitting(tid, "Veo 3")
            if mode == "fail":
                self.refs.fail(tid, "Google Flow từ chối prompt.")
                continue
            self.refs.complete(tid, b"\x89PNG\r\n\x1a\n" + tid.encode(), "image.png")


class BatchFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = Store(Path(self.tmp.name) / "studio.sqlite3")
        self.images = BatchImageStore(self.store)
        self.out = Path(self.tmp.name) / "out"
        self.jobs = self.images.enqueue(["Cảnh rừng", "Cảnh biển", "Cảnh núi"], aspect="16:9")
        _FakeFlow.script = {}

    def tearDown(self):
        self.tmp.cleanup()

    def _payload(self, jobs=None):
        return [{"id": j["id"], "prompt": j["prompt"], "aspect": "16:9", "ref_paths": []} for j in (jobs or self.jobs)]

    def _run(self, jobs=None, verify=lambda p: (True, "")):
        return batch_flow.run_flow_jobs(
            self._payload(jobs), self.images, open_session=lambda folder: None,
            save_root=lambda: self.out, verify=verify, flow_factory=_FakeFlow,
        )

    def test_default_provider_is_flow_and_switch_round_trips(self):
        self.assertEqual(self.images.settings()["provider"], "flow")
        self.images.save_settings({"provider": "muse"})
        self.assertEqual(self.images.settings()["provider"], "muse")
        self.images.save_settings({"agent_count": 3})  # lưu thiết lập khác không được làm mất nguồn
        self.assertEqual(self.images.settings()["provider"], "muse")
        self.images.save_settings({"provider": "lạ"})
        self.assertEqual(self.images.settings()["provider"], "flow")

    def test_all_images_saved_and_marked_done(self):
        done = self._run()
        self.assertEqual(done, {j["id"] for j in self.jobs})
        files = sorted(p.name for p in self.out.glob("*.png"))
        self.assertEqual(len(files), 3)
        self.assertEqual(self.images.stats().get("done"), 3)

    def test_unsent_job_goes_back_to_queue_and_is_not_done(self):
        _FakeFlow.script = {self.jobs[1]["id"]: "unsent"}
        done = self._run()
        self.assertNotIn(self.jobs[1]["id"], done)
        self.assertEqual(self.images.stats().get("done"), 2)
        self.assertEqual(self.images.stats().get("waiting"), 1)

    def test_rejected_prompt_is_error_not_done(self):
        _FakeFlow.script = {self.jobs[0]["id"]: "fail"}
        done = self._run()
        self.assertNotIn(self.jobs[0]["id"], done)
        self.assertEqual(self.images.stats().get("done"), 2)

    def test_invalid_file_is_not_marked_done(self):
        done = self._run(verify=lambda p: (False, "File không phải ảnh."))
        self.assertEqual(done, set())
        self.assertEqual(self.images.stats().get("done", 0), 0)
        self.assertEqual(list(self.out.glob("*.png")), [])


if __name__ == "__main__":
    unittest.main()
