"""Claim Studio bước 2: trạng thái cảnh và bộ chạy hàng loạt, test bằng Flow giả (không tốn credit)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from runner.claim_studio import jobs as J
from runner.claim_studio.project import Project
from runner.claim_studio.runner import Blocked, ClaimRunner, QuotaExceeded, SubmitUncertain


class FakeFlow:
    """Giả lập Flow: ô hoàn thành sau vài lần kiểm tra, theo thứ tự xáo trộn."""

    def __init__(self, polls_needed=None, max_inflight=None, block_on=None, uncertain_on=None):
        self.submits: list[int] = []
        self.polls_needed = polls_needed or (lambda scene: (scene * 7) % 4 + 1)
        self.max_inflight = max_inflight
        self.block_on = block_on  # số cảnh gây CAPTCHA/chặn
        self.uncertain_on = uncertain_on
        self.live: dict[str, dict] = {}
        self.counter = 0

    def submit(self, job, prompt, aspect):
        if self.block_on == job.scene:
            raise Blocked("Flow hiện CAPTCHA, dừng để người dùng xử lý.")
        if self.max_inflight is not None and len(self.live) >= self.max_inflight:
            raise QuotaExceeded("too many media generations in progress")
        if self.uncertain_on == job.scene:
            raise SubmitUncertain("Mất kết nối sau khi bấm Tạo.")
        self.submits.append(job.scene)
        self.counter += 1
        handle = f"tile-{self.counter}"
        self.live[handle] = {"scene": job.scene, "kind": job.kind, "left": self.polls_needed(job.scene)}
        return handle

    def poll(self, handle):
        item = self.live[handle]
        if item["left"] > 0:
            item["left"] -= 1
            return "running"
        return "done"

    def fetch(self, handle, scene, dest_dir):
        # Flow đổi tên ô thành số cảnh rồi tải: tệp tải về mang đúng số cảnh và nội dung của cảnh đó.
        item = self.live.pop(handle, {"kind": "image"})
        path = Path(dest_dir) / (f"{scene}.mp4" if item["kind"] == "video" else f"{scene}.png")
        path.write_bytes(f"img-{scene}".encode())
        return path


class ClaimRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.project = Project.open_or_create(self.root, "Chuyến đò cuối cùng")
        self.store = J.JobStore(self.project.path / "claim_jobs.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def _runner(self, flow, **kwargs):
        return ClaimRunner(self.project, self.store, flow, sleep=lambda s: None, poll_seconds=0,
                           quota_wait_seconds=0, **kwargs)

    def test_stop_keeps_images_flow_is_already_making(self):
        flow = FakeFlow(polls_needed=lambda scene: 3)
        runner = self._runner(flow)
        submit = flow.submit

        def submit_then_stop(job, prompt, aspect):
            handle = submit(job, prompt, aspect)
            if job.scene == 2:
                runner.stop_event.set()
            return handle

        flow.submit = submit_then_stop
        report = runner.run("image", self._prompts(5), parallel=2)
        self.assertEqual((sorted(report.done), report.stopped), ([1, 2], True))
        self.assertEqual(flow.submits, [1, 2])  # không gửi thêm sau khi bấm Dừng
        self.assertEqual(self.store.counts("image")[J.WAITING], 3)

    def test_browser_error_on_one_scene_does_not_stop_the_batch(self):
        flow = FakeFlow()
        submit = flow.submit
        flow.submit = lambda job, *a: (_ for _ in ()).throw(RuntimeError("mất nút")) if job.scene == 2 else submit(job, *a)
        report = self._runner(flow).run("image", self._prompts(3), parallel=1)
        self.assertEqual((sorted(report.done), report.errors), ([1, 3], {2: "mất nút"}))
        flow.submit = submit  # bấm Chạy lại: chỉ cảnh lỗi được gửi lại
        report = self._runner(flow).run("image", self._prompts(3), parallel=1, retry_uncertain=True)
        self.assertEqual(report.done, [2])

    def _failing(self, reason, times):
        flow, left = FakeFlow(), {"n": times}
        poll = flow.poll

        def flaky(handle):
            if flow.live[handle]["scene"] == 2 and left["n"]:
                left["n"] -= 1
                flow.live.pop(handle)
                return "error:" + reason
            return poll(handle)

        flow.poll = flaky
        return flow

    def test_scene_flow_failed_to_make_is_resent_automatically(self):
        flow = self._failing("Flow báo tạo ảnh hỏng.", 2)
        report = self._runner(flow).run("image", self._prompts(3), parallel=2)
        self.assertEqual((sorted(report.done), report.errors), ([1, 2, 3], {}))
        self.assertEqual(flow.submits.count(2), 3)

    def test_resend_gives_up_after_three_attempts_and_never_for_policy(self):
        for reason, sends in (("Flow báo tạo ảnh hỏng.", 3), ("Vi phạm chính sách", 1)):
            with self.subTest(reason):
                self.tearDown()
                self.setUp()
                flow = self._failing(reason, 99)
                report = self._runner(flow).run("image", self._prompts(3), parallel=2)
                self.assertEqual((sorted(report.done), report.errors), ([1, 3], {2: reason}))
                self.assertEqual(flow.submits.count(2), sends)

    def test_three_failed_submits_in_a_row_stop_and_keep_the_rest_waiting(self):
        flow = FakeFlow()

        def broken(*_args):
            raise RuntimeError("trang hỏng")

        flow.submit = broken
        report = self._runner(flow).run("image", self._prompts(10), parallel=4)
        self.assertIn("trang hỏng", report.blocked)
        self.assertEqual(self.store.counts("image")[J.WAITING], 7)

    def _prompts(self, n):
        return {i: f"prompt {i}" for i in range(1, n + 1)}

    def test_fifty_parallel_out_of_order_every_file_matches_its_scene(self):
        flow = FakeFlow()
        report = self._runner(flow).run("image", self._prompts(50), parallel=50)
        self.assertEqual(sorted(report.done), list(range(1, 51)))
        self.assertEqual(self.project.missing_scenes(50), [])
        for n in range(1, 51):
            self.assertEqual(self.project.image_path(n).read_bytes(), f"img-{n}".encode())
        self.assertEqual(sorted(flow.submits), list(range(1, 51)))  # mỗi cảnh gửi đúng một lần

    def test_quota_rejection_lowers_parallel_and_loses_nothing(self):
        flow = FakeFlow(max_inflight=5)
        report = self._runner(flow).run("image", self._prompts(20), parallel=12)
        self.assertEqual(sorted(report.done), list(range(1, 21)))
        self.assertEqual(sorted(flow.submits), list(range(1, 21)))  # không gửi trùng khi bị từ chối
        self.assertEqual(report.errors, {})

    def test_rerun_skips_scenes_already_saved(self):
        flow = FakeFlow()
        self._runner(flow).run("image", self._prompts(3), parallel=3)
        second = FakeFlow()
        report = self._runner(second).run("image", self._prompts(3), parallel=3)
        self.assertEqual(second.submits, [])
        self.assertEqual(sorted(report.skipped), [1, 2, 3])

    def test_reopen_during_send_marks_uncertain_and_never_resends(self):
        self.store.ensure("image", [1, 2])
        self.store.set_state("image", 1, J.SENDING)
        self.store.set_state("image", 2, J.RUNNING, handle="old")
        reopened = J.JobStore(self.project.path / "claim_jobs.sqlite3")
        self.assertEqual(reopened.get("image", 1).state, J.UNCERTAIN)
        self.assertEqual(reopened.get("image", 2).state, J.UNCERTAIN)
        flow = FakeFlow()
        self._runner(flow).run("image", self._prompts(2), parallel=2)
        self.assertEqual(flow.submits, [])  # cảnh uncertain không được gửi lại tự động

    def test_captcha_stops_everything_and_unsent_scene_waits(self):
        flow = FakeFlow(block_on=3)
        runner = self._runner(flow)
        report = runner.run("image", self._prompts(5), parallel=1)
        self.assertIn("CAPTCHA", report.blocked)
        self.assertTrue(report.stopped)
        self.assertEqual(self.store.get("image", 3).state, J.WAITING)
        self.assertNotIn(3, flow.submits)

    def test_uncertain_submit_is_not_retried(self):
        flow = FakeFlow(uncertain_on=2)
        report = self._runner(flow).run("image", self._prompts(3), parallel=1)
        self.assertEqual(report.uncertain, [2])
        self.assertEqual(self.store.get("image", 2).state, J.UNCERTAIN)
        self.assertEqual(sorted(report.done), [1, 3])

    def test_video_without_matching_image_is_reported_not_created(self):
        self.project.save(1, self._png_file("one.png"))
        flow = FakeFlow()
        report = self._runner(flow).run("video", self._prompts(2), parallel=2)
        self.assertEqual(flow.submits, [1])  # cảnh 1 có ảnh nên được tạo video
        self.assertIn(2, report.errors)  # cảnh 2 thiếu ảnh: báo, không tạo
        self.assertEqual(self.store.get("video", 2).state, J.ERROR)
        self.assertEqual(self.store.get("video", 1).state, J.DONE)

    def test_parallel_range_is_enforced(self):
        runner = self._runner(FakeFlow())
        with self.assertRaises(ValueError):
            runner.run("image", self._prompts(1), parallel=0)
        with self.assertRaises(ValueError):
            runner.run("image", self._prompts(1), parallel=51)

    def _png_file(self, name):
        path = self.root / name
        path.write_bytes(b"png-" + name.encode())
        return path


if __name__ == "__main__":
    unittest.main()
