"""Chạy hàng loạt từ prompt dán vào: tách prompt, thư mục đợt, chạy tiếp, trạng thái. Dùng Flow giả, không mở Chrome."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from runner.claim_studio import jobs as J
from runner.claim_studio import service as S
from runner.claim_studio.batch import BATCH_FILE, JOBS_FILE, BatchFolder, open_batch, parse_prompts, project_key
from runner.claim_studio.project import ProjectError


class FakeSession:
    def __init__(self, *_args):
        self.closed = False

    def close(self):
        self.closed = True


class FakeDriver:
    """Flow giả: mỗi cảnh ra một ảnh. `gate` giữ các ô ở trạng thái đang tạo cho đến khi được mở."""
    instances: list["FakeDriver"] = []
    gate: threading.Event | None = None
    fail: set[int] = set()

    def __init__(self, session, downloads, **options):
        self.options, self.submitted = options, []
        FakeDriver.instances.append(self)

    def submit(self, job, prompt, aspect):
        self.submitted.append((job.scene, prompt))
        if job.scene in self.fail:
            raise ValueError("Prompt bị từ chối.")
        return f"o-{job.scene}"

    def poll(self, handle):
        return "running" if self.gate and not self.gate.is_set() else "done"

    def fetch(self, handle, scene, dest_dir):
        path = Path(dest_dir) / f"{scene}.jpg"
        path.write_bytes(f"img-{scene}-{len(FakeDriver.instances)}".encode())
        return path


class ParsePromptsTests(unittest.TestCase):
    def test_empty(self):
        for text in ("", None, "  \r\n \n\t"):
            self.assertEqual(parse_prompts(text), [])

    def test_one_prompt_per_line_ignores_outer_blank_lines(self):
        self.assertEqual(parse_prompts("\n\ufeffa  cat\r\na\tdog \r\n\r\n"), ["a cat", "a dog"])

    def test_blank_lines_make_blocks_and_newlines_collapse(self):
        self.assertEqual(parse_prompts("a cat\non a mat\r\n \t\r\n\r\na dog"), ["a cat on a mat", "a dog"])

    def test_numbering_is_stripped_when_every_prompt_has_it(self):
        self.assertEqual(parse_prompts("1. a cat\n2) a dog\nCảnh 3: a cow\nPROMPT 4: 2D bird"),
                         ["a cat", "a dog", "a cow", "2D bird"])
        self.assertEqual(parse_prompts("Cảnh 1:\na cat\n\nCảnh 2:\na dog"), ["a cat", "a dog"])
        self.assertEqual(parse_prompts("Ca\u0309nh 1: a cat"), ["a cat"])

    def test_text_that_merely_starts_with_a_number_is_kept(self):
        for text in ("2D Korean webtoon\n3 men in a boat", "1. a cat\na dog", "1.5 m tall man\n2.5 m wall",
                     "1980. A street in Saigon", "3:4 portrait\n16:9 landscape", "Prompt engineering room"):
            self.assertEqual(parse_prompts(text), text.split("\n"))


class BatchFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.dir = self.root / "dot"
        self.dir.mkdir()
        self.batch = BatchFolder(self.dir)
        self.source = self.root / "tai.webp"
        self.source.write_bytes(b"A")

    def test_saves_directly_in_folder(self):
        self.assertFalse(self.batch.has_image(2))
        self.assertEqual(self.batch.save(2, self.source), self.dir / "2.webp")
        self.assertTrue(self.batch.has_image(2))
        self.assertFalse(self.batch.has_video(2))
        self.assertEqual([f.name for f in self.dir.iterdir()], ["2.webp"])

    def test_refuses_overwrite_duplicates_empty_and_unknown(self):
        (self.dir / "1.png").write_bytes(b"cua nguoi dung")
        with self.assertRaises(ProjectError):
            self.batch.save(1, self.source)
        self.batch.save(2, self.source)
        with self.assertRaises(ProjectError):
            self.batch.save(3, self.source)
        for name, content in (("rong.png", b""), ("la.txt", b"x")):
            (self.root / name).write_bytes(content)
            with self.assertRaises(ProjectError):
                self.batch.save(4, self.root / name)
        self.assertEqual((self.dir / "1.png").read_bytes(), b"cua nguoi dung")
        self.assertEqual(sorted(f.name for f in self.dir.iterdir()), ["1.png", "2.webp"])


class BatchServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.save = self.root / "Ảnh đã tạo"
        FakeDriver.instances, FakeDriver.gate, FakeDriver.fail = [], None, set()
        self.sessions = []

        def session(*args):
            self.sessions.append(FakeSession())
            return self.sessions[-1]

        fake_flow = SimpleNamespace(FlowImageSession=session)
        for patcher in (mock.patch.dict("sys.modules", {"runner.flow": fake_flow}),
                        mock.patch.object(S, "FlowClaimDriver", FakeDriver)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.service = self.new_service()

    def new_service(self):
        return S.ClaimStudioService(self.root / "profile", self.root / "data")

    def finish(self, service=None):
        thread = (service or self.service)._run.thread
        thread.join(20)
        self.assertFalse(thread.is_alive())

    def run_batch(self, text="a cat\na dog"):
        result = self.service.start_batch(text, str(self.save), "1k", 2)
        self.finish()
        return Path(result["folder"])

    def test_batch_saves_images_and_prompts_in_dated_subfolder(self):
        result = self.service.start_batch("a cat\na dog", str(self.save), "2k", 2)
        self.finish()
        folder = Path(result["folder"])
        self.assertEqual((result["ok"], result["running"], result["total"]), (True, True, 2))
        self.assertEqual(folder.parent, self.save)
        self.assertRegex(folder.name, r"^\d{4}-\d\d-\d\d \d\d-\d\d-\d\d$")
        self.assertEqual({f.name for f in folder.iterdir()}, {"1.jpg", "2.jpg", BATCH_FILE, JOBS_FILE})
        self.assertEqual(json.loads((folder / BATCH_FILE).read_text(encoding="utf-8"))["prompts"], ["a cat", "a dog"])
        self.assertEqual(sorted(FakeDriver.instances[0].submitted), [(1, "a cat"), (2, "a dog")])
        self.assertEqual(FakeDriver.instances[0].options["quality"], "2k")
        self.assertTrue(self.sessions[0].closed)
        state = self.service.state(folder=str(folder))
        self.assertEqual([r["state"] for r in state["rows"]], ["done", "done"])
        self.assertEqual(sorted(state["report"]["done"]), [1, 2])

    def test_incomplete_batch_resumes_and_complete_one_starts_new(self):
        FakeDriver.fail = {2}
        first = self.run_batch()
        self.assertEqual(self.service.state(folder=str(first))["rows"][1]["state"], "error")
        kept = (first / "1.jpg").read_bytes()
        FakeDriver.fail = set()
        second = self.run_batch("1. a cat\n2. a   dog")
        self.assertEqual(second, first)
        self.assertEqual(FakeDriver.instances[1].submitted, [(2, "a dog")])
        self.assertEqual((first / "1.jpg").read_bytes(), kept)
        keys = [d.options["project_key"] for d in FakeDriver.instances]
        self.assertEqual(keys[0], keys[1])
        third = self.run_batch()
        self.assertNotEqual(third, first)
        self.assertNotEqual(FakeDriver.instances[2].options["project_key"], keys[0])

    def test_deleted_image_is_generated_again(self):
        folder = self.run_batch()
        (folder / "1.jpg").unlink()
        self.assertEqual(self.service.state(folder=str(folder))["rows"][0]["state"], "waiting")
        self.assertEqual(self.run_batch(), folder)
        self.assertEqual(FakeDriver.instances[1].submitted, [(1, "a cat")])

    def test_other_prompts_get_another_folder(self):
        FakeDriver.fail = {1}
        self.assertNotEqual(self.run_batch("a cat"), self.run_batch("a dog"))

    def test_only_latest_matching_batch_is_resumed(self):
        old = open_batch(str(self.save), ["x"])
        with mock.patch("runner.claim_studio.batch._latest_match", return_value=None):
            new = open_batch(str(self.save), ["x"])
        self.assertNotEqual(old, new)
        self.assertEqual(open_batch(str(self.save), ["x"]), new)
        (new / "1.png").write_bytes(b"x")
        self.assertNotIn(open_batch(str(self.save), ["x"]), (old, new))

    def test_project_key_survives_rename(self):
        folder = open_batch(str(self.save), ["x"])
        key = project_key(folder)
        self.assertEqual(project_key(folder.rename(self.save / "Tên khác")), key)

    def test_validation(self):
        blocked = self.root / "tep.txt"
        blocked.write_text("x", encoding="utf-8")
        for text, folder, parallel, message in (
            (" \n ", str(self.save), 1, "prompt"),
            ("a", "  ", 1, "thư mục"),
            ("a", "anh", 1, "đường dẫn đầy đủ"),
            ("a", str(blocked / "con"), 1, "thư mục"),
            ("a", str(self.save), 0, "Số luồng"),
            ("a", str(self.save), S.MAX_PARALLEL + 1, "Số luồng"),
            ("a", str(self.save), "nhiều", "Số luồng"),
        ):
            with self.subTest(message=message, parallel=parallel), self.assertRaisesRegex(ValueError, message):
                self.service.start_batch(text, folder, "1k", parallel)
        self.assertFalse(self.save.exists())
        self.assertEqual(self.sessions, [])

    def test_unwritable_folder(self):
        self.save.mkdir()
        with mock.patch.object(Path, "mkdir", side_effect=[None, PermissionError("cấm")]):
            with self.assertRaisesRegex(ValueError, "Không ghi được"):
                open_batch(str(self.save), ["a"])

    def test_polling_does_not_disturb_a_live_run(self):
        FakeDriver.gate = threading.Event()
        self.addCleanup(FakeDriver.gate.set)
        folder = self.service.start_batch("a cat\na dog", str(self.save), "1k", 2)["folder"]
        store = self.service._run.store
        for _ in range(500):
            if store.counts("image")[J.RUNNING] == 2:
                break
            threading.Event().wait(0.01)
        for kwargs in ({}, {"folder": folder}, {"folder": folder}):
            state = self.service.state(**kwargs)
            self.assertTrue(state["running"])
            self.assertEqual([r["state"] for r in state["rows"]], ["running", "running"])
            self.assertEqual((state["folder"], state["project"]), (folder, None))
        self.assertEqual(store.counts("image")[J.RUNNING], 2)
        with self.assertRaisesRegex(RuntimeError, "đang chạy"):
            self.service.start_batch("khác", str(self.save), "1k", 1)
        self.assertEqual(len(list(self.save.iterdir())), 1)
        other = open_batch(str(self.root / "noi khac"), ["x"])
        self.assertFalse(self.service.state(folder=str(other))["running"])
        FakeDriver.gate.set()
        self.finish()
        state = self.service.state()
        self.assertFalse(state["running"])
        self.assertEqual([r["state"] for r in state["rows"]], ["done", "done"])

    def test_inactive_folder_is_read_without_side_effects(self):
        folder = open_batch(str(self.save), ["a", "b"])
        self.assertEqual([r["state"] for r in self.service.state(folder=str(folder))["rows"]], ["waiting"] * 2)
        self.assertFalse((folder / JOBS_FILE).exists())
        store = J.JobStore(folder / JOBS_FILE)
        store.ensure("image", [1, 2])
        store.set_state("image", 1, J.RUNNING)
        self.assertEqual(self.service.state(folder=str(folder))["rows"][0]["state"], J.UNCERTAIN)
        self.assertEqual(store.get("image", 1).state, J.RUNNING)

    def test_state_with_incomplete_report(self):
        folder = self.run_batch()
        for report in (SimpleNamespace(done=[1]), SimpleNamespace(errors=None), SimpleNamespace(errors={2: None})):
            self.service._run.report = report
            self.assertTrue(self.service.state(folder=str(folder))["ok"])

    def test_state_keys_when_nothing_ran(self):
        state = self.service.state()
        self.assertEqual((state["rows"], state["folder"], state["project"]), ([], None, None))

    def test_pacing_waits_between_images_and_skips_final_wait(self):
        (self.root / "Local State").touch()
        waits = []

        def wait(seconds):
            waits.append((len(FakeDriver.instances[0].submitted), seconds))
            return False

        original = S._Run

        def make_run(*args, **kwargs):
            run = original(*args, **kwargs)
            run.stop.wait = wait
            return run

        with mock.patch.object(S, "_Run", make_run), mock.patch.object(S, "randint", side_effect=lambda low, high: low):
            self.service.start_batch("\n".join(f"scene {i}" for i in range(22)), str(self.save),
                                     parallel=8, paced=True)
            self.finish()
        self.assertEqual(waits, [(i, 300 if i == 20 else 15) for i in range(1, 22)])
        self.assertEqual(len(self.service.state()["report"]["done"]), 22)

    def test_stop_interrupts_pacing_without_sending_next_prompt(self):
        (self.root / "Local State").touch()
        self.service.start_batch("a\nb", str(self.save), paced=True)
        self.addCleanup(self.service.stop)
        for _ in range(300):
            state = self.service.state()["workers"][1]
            if state["state"] == "delay":
                break
            threading.Event().wait(0.01)
        self.assertEqual(state["state"], "delay")
        self.assertTrue(1 <= state["seconds"] <= 30)
        self.service.stop()
        self.service._run.thread.join(2)
        self.assertFalse(self.service.running)
        self.assertEqual(FakeDriver.instances[0].submitted, [(1, "a")])

    def test_new_profile_waits_for_login_before_opening_flow(self):
        self.service.start_batch("a", str(self.save), paced=True)
        self.addCleanup(self.service.stop)
        for _ in range(300):
            state = self.service.state()["workers"][1]
            if state["state"] == "waiting":
                break
            threading.Event().wait(0.01)
        self.assertIn("Đăng nhập", state["reason"])
        self.assertEqual(self.sessions, [])
        (self.root / "Local State").touch()
        self.service.resume(1)
        self.finish()
        self.assertEqual(self.service.state()["report"]["done"], [1])

    def test_full_profile_transfers_to_already_finished_profile(self):
        from runner.claim_studio.runner import CapacityFull
        original = FakeDriver.submit
        accepted = []

        def submit(driver, job, prompt, aspect):
            if job.account == 1:
                for _ in range(300):
                    if self.service.state()["workers"][2]["state"] == "finished":
                        break
                    threading.Event().wait(0.01)
                raise CapacityFull("too many media generations in progress")
            accepted.append((job.account, job.scene, prompt))
            return original(driver, job, prompt, aspect)

        with mock.patch.object(FakeDriver, "submit", submit):
            self.service.start_batch("cat\ndog\nfox", str(self.save), accounts=[1, 2])
            self.addCleanup(self.service.stop)
            self.finish()
        self.assertEqual(accepted, [(2, 2, "dog"), (2, 1, "cat"), (2, 3, "fox")])
        self.assertEqual(self.service.state()["report"]["done"], [1, 2, 3])

    def test_every_profile_full_waits_without_looping(self):
        from runner.claim_studio.runner import CapacityFull
        with mock.patch.object(FakeDriver, "submit", side_effect=CapacityFull("concurrent generation limit")) as send:
            self.service.start_batch("cat", str(self.save), accounts=[1, 2])
            self.addCleanup(self.service.stop)
            for _ in range(300):
                state = self.service.state()
                if state["workers"][2]["state"] == "waiting":
                    break
                threading.Event().wait(0.01)
            self.assertEqual(send.call_count, 2)
            self.assertEqual(state["rows"][0]["state"], "waiting")
        self.service.resume(2)
        self.finish()
        self.assertEqual(self.service.state()["report"]["done"], [1])

    def test_one_profile_waits_while_the_other_finishes(self):
        from runner.claim_studio.runner import Blocked
        original = FakeDriver.submit
        failed = []

        def submit(driver, job, prompt, aspect):
            if job.account == 1 and not failed:
                failed.append(job.scene)
                raise Blocked("Cần đăng nhập")
            return original(driver, job, prompt, aspect)

        with mock.patch.object(FakeDriver, "submit", submit):
            self.service.start_batch("a\nb\nc\nd", str(self.save), parallel=2, accounts=[1, 2])
            self.addCleanup(self.service.stop)
            for _ in range(300):
                state = self.service.state()
                if state["workers"][2]["state"] == "finished" and state["workers"][1]["state"] == "waiting":
                    break
                threading.Event().wait(0.01)
            self.assertEqual([r["state"] for r in state["rows"]], ["waiting", "done", "waiting", "done"])
            self.assertEqual([r["account"] for r in state["rows"]], [1, 2, 1, 2])
            accounts = self.service.accounts()["accounts"]
            self.assertEqual(accounts[0]["state"], "waiting")
            self.assertEqual(accounts[1]["done"], 2)
            self.service.resume(1)
            self.finish()
        self.assertEqual(self.service.state()["report"]["done"], [1, 2, 3, 4])
        self.assertEqual(sorted(n for d in FakeDriver.instances for n, _ in d.submitted), [1, 2, 3, 4])
        self.assertTrue(all(s.closed for s in self.sessions))

    def test_recover_after_poll_failure_does_not_submit_uncertain_scene_again(self):
        def poll(driver, handle):
            if handle == "o-1":
                raise RuntimeError("Chrome disconnected")
            return "done"

        with mock.patch.object(FakeDriver, "poll", poll):
            self.service.start_batch("a\nb\nc", str(self.save), parallel=1, accounts=[1, 2])
            self.addCleanup(self.service.stop)
            for _ in range(300):
                if self.service.state()["workers"][1]["state"] == "waiting":
                    break
                threading.Event().wait(0.01)
            self.service.resume(1)
            self.finish()
        state = self.service.state()
        self.assertEqual(state["report"]["uncertain"], [1])
        self.assertEqual(state["report"]["done"], [2, 3])
        self.assertEqual(sorted(n for d in FakeDriver.instances for n, _ in d.submitted), [1, 2, 3])

    def test_stop_wakes_profiles_that_failed_to_open(self):
        with mock.patch.dict("sys.modules", {"runner.flow": SimpleNamespace(
                FlowImageSession=mock.Mock(side_effect=RuntimeError("Chrome busy")))}):
            self.service.start_batch("a\nb", str(self.save), accounts=[1, 2])
            for _ in range(300):
                if all(w["state"] == "waiting" for w in self.service.state()["workers"].values()):
                    break
                threading.Event().wait(0.01)
            self.service.stop()
            self.finish()
            self.assertTrue(self.service.state()["report"]["stopped"])

    def test_chrome_failure_leaves_service_usable(self):
        with mock.patch.dict("sys.modules", {"runner.flow": SimpleNamespace(
                FlowImageSession=mock.Mock(side_effect=RuntimeError("Không mở được Flow")))}):
            with self.assertRaises(RuntimeError):
                self.service.start_batch("a", str(self.save), "1k", 1)
        self.assertFalse(self.service.running)
        self.run_batch("a")
        self.assertEqual(len(list(self.save.iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
