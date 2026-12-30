"""Muse Network một nút: nhập prompt → các đệ làm hết theo đợt; giục đệ đều; không gửi hai thời lượng trái nhau."""
import re
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from runner import muse_network
from runner.muse_video_network import ERR_HAS_IMAGES, MuseVideoNetworkRunner
from runner.store import Store
from tests.test_muse_network_batch_videos import _FakeMainChatBrowser, _wait_until


def _card(scene):
    url = f"https://cdn.muse.test/{scene}.mp4"
    return {"key": url, "src": url, "ready": True, "label": f"scene_{scene:03d}.mp4", "context": f"Đệ 1 | Cảnh số {scene}"}


def _poll(scenes=(), working=False):
    return {"found": True, "videos": [_card(s) for s in scenes], "tail": "", "working": working}


class OneClickNetworkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / "studio.sqlite3")
        self.store.save_setting("output_folder", str(self.root / "save"))
        self.store.add_account("one@tuan89.site", "", 1000)
        self.store.set_account(self.store.snapshot()["accounts"][0]["id"], "ready", "")
        self.browsers = []
        self.auto_finish = True

        def on_send(browser, request, before_submit):
            before_submit()
            if self.auto_finish:
                scenes = [int(m) for m in re.findall(r"^(\d+)\. ", request, re.M)]
                self.seen = sorted(set(getattr(browser, "scenes", [])) | set(scenes))
                browser.scenes = self.seen
                browser.driver.polls, browser.driver._poll_idx = [_poll(self.seen)], 0

        def factory(_account):
            self.browsers.append(_FakeMainChatBrowser([], on_send=on_send))
            return self.browsers[-1]

        self.runner = MuseVideoNetworkRunner(self.store, None, self.root, browser_factory=factory)
        self.runner.POLL_INTERVAL_SECONDS = 0.005
        self.runner._verify_video = lambda _p: (True, "")

        def download(job, _entry, browser=None, scene_num=0):
            path = self.root / f"{job['id']}.mp4"
            path.write_bytes(b"x")
            return {"ok": True, "path": str(path), "attempts": 1}

        self.runner._download_video_for_job = download

    def tearDown(self):
        self.runner.shutdown()
        self.tmp.cleanup()

    def enqueue(self, prompts, **kw):
        batch = uuid.uuid4().hex
        self.store.enqueue(prompts, 1, batch, options={"aspect": "16:9", "duration": 8}, **kw)
        return batch

    def rows(self, batch):
        return sorted((j for j in self.store.snapshot()["jobs"] if j["batch"] == batch), key=lambda j: j["ordinal"])

    def sent(self):
        return [p for b in self.browsers for p in b.sent_prompts]

    def test_new_prompts_run_to_the_end_in_waves_and_leave_the_old_queue_alone(self):
        old = self.enqueue(["cảnh cũ"])
        new = self.enqueue([f"mèo {i}" for i in range(5)], network=True)
        res = self.runner.start_batch(agent_count=2, duration=30, batch=new)
        self.assertEqual((res["count"], res["total"]), (2, 5))
        self.assertTrue(_wait_until(lambda: not self.runner.is_running()))
        self.assertEqual([j["status"] for j in self.rows(new)], ["done"] * 5)
        self.assertEqual(self.rows(old)[0]["status"], "waiting")
        self.assertEqual(len(self.sent()), 3)

    def test_prompt_no_longer_carries_a_second_duration(self):
        batch = self.enqueue(["A cat runs. Aspect ratio 16:9, duration 8 seconds."])
        self.runner.start_batch(agent_count=1, duration=30, batch=batch)
        self.assertTrue(_wait_until(lambda: not self.runner.is_running()))
        self.assertIn("mỗi video 30 giây", self.sent()[0])
        self.assertTrue(self.sent()[0].endswith("1. A cat runs."))
        self.assertEqual(muse_network.strip_prompt_spec("Wait 8 seconds, then run."), "Wait 8 seconds, then run.")

    def test_normal_engine_cannot_take_reserved_prompts_until_released(self):
        batch = self.enqueue(["a"], network=True)
        self.assertIsNone(self.store.claim(1))
        with mock.patch.object(self.runner, "_start_batch", side_effect=ValueError("bận")), self.assertRaises(ValueError):
            self.runner.start_batch(agent_count=1, duration=5, batch=batch)
        self.assertIsNotNone(self.store.claim(1))

    def test_restart_releases_reserved_prompts(self):
        self.enqueue(["a"], network=True)
        self.store.recover()
        self.assertIsNotNone(self.store.claim(1))

    def test_reminds_agents_repeatedly_until_video_arrives_but_not_while_muse_is_replying(self):
        self.auto_finish = False
        self.runner.REMIND_EVERY_SECONDS = 0.05
        batch = self.enqueue(["a", "b"])
        self.runner.start_batch(agent_count=2, duration=5, batch=batch)
        self.assertTrue(_wait_until(lambda: self.runner.snapshot()["reminder_count"] >= 3))
        reminders = self.sent()[1:]
        self.assertTrue(all("Cảnh số 1, 2" in r for r in reminders))
        # Tin giục không được giống tin giao đợt mới, nếu không JS sẽ cắt mất video trả về sau nó.
        self.assertFalse(any(re.search(r"đệ\s+trong\s+muse\s+network", r, re.I) for r in reminders))
        driver = self.browsers[0].driver
        driver.polls, driver._poll_idx = [_poll(working=True)], 0
        self.assertTrue(_wait_until(lambda: driver._poll_idx > 3))
        before = len(self.sent())
        self.assertTrue(_wait_until(lambda: driver._poll_idx > 30))
        self.assertEqual(len(self.sent()), before)
        driver.polls, driver._poll_idx = [_poll([1, 2])], 0
        self.assertTrue(_wait_until(lambda: not self.runner.is_running()))
        self.assertEqual([j["status"] for j in self.rows(batch)], ["done", "done"])

    def test_does_not_remind_scenes_waiting_for_the_user_to_choose(self):
        self.auto_finish = False
        self.runner.REMIND_EVERY_SECONDS = 0.05
        batch = self.enqueue(["a", "b"])
        self.runner.start_batch(agent_count=2, duration=5, batch=batch)
        self.assertTrue(_wait_until(lambda: self.browsers and self.sent()))
        driver = self.browsers[0].driver
        reply = {**_poll(), "tail": "Mình sẽ giục đệ 3 làm nhanh Cảnh 1 duy nhé. Cảnh 2 vẫn chờ duy chọn ở trên."}
        driver.polls, driver._poll_idx = [reply], 0
        self.assertTrue(_wait_until(lambda: driver._poll_idx > 3))
        before = len(self.sent())
        self.assertTrue(_wait_until(lambda: len(self.sent()) > before + 1))
        self.assertTrue(all("Cảnh số 1." in r for r in self.sent()[before + 1:]))
        driver.polls, driver._poll_idx = [{**_poll(), "tail": "Cảnh 1, 2 chờ duy bấm chọn."}], 0
        self.assertTrue(_wait_until(lambda: driver._poll_idx > 3))
        before = len(self.sent())
        self.assertTrue(_wait_until(lambda: driver._poll_idx > 60))
        self.assertEqual(len(self.sent()), before)
        self.assertIn("xác nhận", self.runner.snapshot()["phase"])

    def test_choice_wait_clears_once_an_agent_takes_the_scene(self):
        waits = muse_network.scenes_waiting_choice
        self.assertEqual(waits("Mình sẽ giục đệ 3 làm nhanh Cảnh 1 duy nhé. Cảnh 2 chờ duy bấm chọn ở trên."), {2})
        self.assertEqual(waits("Cảnh 2 chờ duy bấm chọn.\nĐệ 5 đã xác nhận “ok Cảnh số 2” và đang tạo rồi duy."), set())
        self.assertEqual(waits("Đệ 4 hết lượt. Mình sẽ chuyển Cảnh 1 → đệ 6, đệ 5 vẫn đang làm Cảnh 2."), set())

    def test_resume_collects_missing_videos_without_sending_the_prompt_again(self):
        self.auto_finish = False
        batch = self.enqueue(["a", "b"])
        self.runner.start_batch(agent_count=2, duration=5, batch=batch)
        self.assertTrue(_wait_until(lambda: self.sent()))
        self.browsers[0].driver.polls, self.browsers[0].driver._poll_idx = [_poll([1])], 0
        self.assertTrue(_wait_until(lambda: self.rows(batch)[0]["status"] == "done"))
        self.assertEqual(self.runner.snapshot()["resumable_count"], 0)  # đang chạy thì chưa cho nhận lại
        self.runner.stop()
        self.assertTrue(_wait_until(lambda: not self.runner.is_running()))
        self.assertEqual(self.runner.snapshot()["resumable_count"], 1)
        budget = self.store.snapshot()["accounts"][0]["budget"]
        make = self.runner.browser_factory

        def with_videos(account):
            browser = make(account)
            browser.driver.polls = [_poll([1]), _poll([1]), _poll([1, 2])]
            return browser

        self.runner.browser_factory = with_videos
        self.assertEqual(self.runner.resume_batch()["scenes"], [2])
        self.assertTrue(_wait_until(lambda: not self.runner.is_running()))
        self.assertEqual([j["status"] for j in self.rows(batch)], ["done", "done"])
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.store.snapshot()["accounts"][0]["budget"], budget)
        with self.assertRaises(ValueError):
            self.runner.resume_batch()

    def test_resume_gives_up_without_nagging_when_the_chat_no_longer_shows_the_batch(self):
        self.auto_finish = False
        batch = self.enqueue(["a"])
        self.runner.start_batch(agent_count=1, duration=5, batch=batch)
        self.assertTrue(_wait_until(lambda: self.sent()))
        self.runner.stop()
        self.assertTrue(_wait_until(lambda: not self.runner.is_running()))
        self.runner.RESUME_FIND_SECONDS, self.runner.REMIND_EVERY_SECONDS = 0.2, 0.02
        self.runner._poll_video_wave = lambda *_a: {"found": False, "videos": [], "tail": "", "working": False}
        self.runner.resume_batch()
        self.assertTrue(_wait_until(lambda: not self.runner.is_running()))
        self.assertIn("Không thấy tin nhắn", self.rows(batch)[0]["error"])
        self.assertEqual(len(self.sent()), 1)

    def test_default_reminder_interval_is_45_seconds(self):
        self.assertEqual(MuseVideoNetworkRunner.REMIND_EVERY_SECONDS, 45)

    def test_queue_mode_gives_next_scene_even_when_network_duration_differs(self):
        self.runner.save_settings(agent_count=1, duration=30, queue_per_worker=True)
        self.assertTrue(self.runner.snapshot()["queue_per_worker"])
        batch = self.enqueue(["a", "b", "c"])
        self.runner.start_batch(agent_count=1, duration=30, batch=batch)
        self.assertTrue(_wait_until(lambda: not self.runner.is_running()))
        self.assertEqual([j["status"] for j in self.rows(batch)], ["done"] * 3)
        self.assertEqual(len(self.browsers), 1)
        self.assertNotIn("Đệ Đệ", "".join(self.sent()))

    def test_prompts_with_images_are_refused_instead_of_silently_dropping_images(self):
        batch = self.enqueue(["a"])
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET images=?", ('["' + "a" * 32 + '"]',))
        with self.assertRaisesRegex(ValueError, re.escape(ERR_HAS_IMAGES)):
            self.runner.start_batch(agent_count=1, duration=5, batch=batch)


class ApprovalMouseClickTests(unittest.TestCase):
    def test_playwright_driver_clicks_with_the_real_mouse(self):
        element = mock.Mock()
        driver = mock.Mock(engine_id="playwright")
        driver.execute_script.side_effect = lambda script, *a: (
            {"clicked": 1, "labels": ["Chấp nhận"]} if script is muse_network.JS_MARK_NETWORK_APPROVALS else None)
        driver.find_elements.return_value = [element]
        res = muse_network.click_network_approvals(mock.Mock(driver=driver))
        self.assertEqual(res["clicked"], 1)
        element.click.assert_called_once()
        self.assertNotIn("el.click()", muse_network.JS_MARK_NETWORK_APPROVALS)


if __name__ == "__main__":
    unittest.main()
