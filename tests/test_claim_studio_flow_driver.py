"""Bộ điều khiển Flow của Claim Studio, chạy với trang Flow GIẢ LẬP (không có Chrome, không có tài khoản Flow)."""
from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path

from runner.claim_studio import flow_driver as F
from runner.claim_studio import jobs as J
from runner.claim_studio.runner import Blocked, QuotaExceeded, SubmitUncertain

OLD_ID = "00000000-old"


class Element:
    def __init__(self, on_click=lambda: None, enabled=True):
        self.on_click, self.enabled = on_click, enabled

    def is_displayed(self):
        return True

    def is_enabled(self):
        return self.enabled

    def click(self):
        self.on_click()


class FakeFlow:
    """Trang Flow tối giản. Chỉ cú bấm chuột thật (Element.click) mới có tác dụng, giống trang thật."""

    def __init__(self, downloads: Path):
        self.downloads = downloads
        self.current_url = "https://flow.google.com/project/p1"
        self.ids, self.pending, self.seen, self.failed = [OLD_ID], [], {}, []
        self.box, self.notice, self.captcha = "", "", False
        self.chip = "Nano Banana 2.1 crop_16_9 x1"
        self.sent: list[str] = []
        self.clicks: list[str] = []
        self.ignore_clicks = 0       # số lần bấm mũi tên bị Flow bỏ qua
        self.make_tile = True
        self.after_send_notice = ""
        self.download_works = True
        self.marked = ""

    # --- thao tác ---
    def send(self):
        self.clicks.append("send")
        if self.ignore_clicks:
            self.ignore_clicks -= 1
            return
        self.accept()

    def accept(self):
        self.sent.append(self.box)
        if self.make_tile:
            self.pending.insert(0, {"prompt": self.box, "label": "6%"})
        self.box, self.notice = "", self.after_send_notice

    def finish(self, prompt, media_id, *, seen=True):
        self.pending = [p for p in self.pending if p["prompt"] != prompt]
        self.ids.insert(0, media_id)
        if seen:
            self.seen.setdefault(prompt, []).append(media_id)

    def download(self, media_id):
        self.clicks.append("download")
        if self.download_works:
            (self.downloads / f"Ten_anh_{media_id[:8]}.jpg").write_bytes(media_id.encode())

    # --- giao diện driver ---
    def execute_script(self, js, *args):
        if js is F.JS_SNAPSHOT:
            return {"ids": list(self.ids), "pending": [dict(p) for p in self.pending], "failed": list(self.failed),
                    "seen": {k: list(v) for k, v in self.seen.items()}, "box": self.box, "can_send": bool(self.box),
                    "notice": self.notice, "captcha": self.captcha}
        if js is F.JS_SCROLL:
            return False
        if js is F.JS_SETTINGS:
            return self.chip
        if js is F.JS_SRC:
            return f"https://flow.google.com/asb/{args[0]}=s1600-rw"
        if js is F.JS_MARK:
            self.marked = args[0]
            return True
        raise AssertionError("JS không biết")

    def execute_async_script(self, js, url):
        self.fetched = url
        return {"ok": True, "type": "image/jpeg", "data": "data:image/jpeg;base64," + base64.b64encode(b"goc").decode()}

    def find_elements(self, _by, css):
        if css == F.SEND_BUTTON:
            return [Element(self.send, bool(self.box))]
        if css == "[data-claim-target]":
            return [Element(lambda: self.clicks.append(self.marked))]
        for media_id in self.ids:
            if media_id in css:
                return [Element(lambda m=media_id: self.download(m) if "Tải xuống" in css else self.clicks.append("tile"))]
        if "cài đặt" in css:
            return [Element(lambda: self.clicks.append("settings"))]
        return []


class FakeSession:
    def __init__(self, flow):
        self.driver, self.dumps = flow, []

    def prompt(self, text):
        self.driver.box = text

    def prompt_box(self):
        flow = self.driver

        class Box:
            def send_keys(self, *keys):
                if F.ENTER in keys:
                    flow.clicks.append("enter")
                    flow.accept()

        return Box()

    def dump(self, reason):
        self.dumps.append(reason)


def job(scene=1, kind="image"):
    return J.SceneJob(kind=kind, scene=scene)


class FlowClaimDriverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "dl").mkdir()
        self.flow = FakeFlow(self.root / "dl")
        self.session = FakeSession(self.flow)
        self.now = 0.0
        self.driver = self.make()

    def make(self, **options):
        driver = F.FlowClaimDriver(self.session, self.root / "dl", sleep=self.sleep, clock=lambda: self.now,
                                   poll_seconds=0.5, wait_seconds=5, **options)
        driver._hover = lambda element: None
        return driver

    def sleep(self, seconds):
        self.now += seconds

    def submit(self, prompt, scene=1):
        return self.driver.submit(job(scene), prompt, "16:9")

    # --- gửi ---
    def test_video_is_not_connected_yet(self):
        with self.assertRaises(Blocked):
            self.driver.submit(job(kind="video"), "p", "16:9")

    def test_submit_types_one_line_and_presses_the_arrow_once(self):
        self.submit("dòng một\n  dòng hai")
        self.assertEqual(self.flow.sent, ["dòng một dòng hai"])
        self.assertEqual(self.flow.clicks, ["send"])

    def test_arrow_is_pressed_again_when_flow_ignores_the_click(self):
        self.flow.ignore_clicks = 1
        self.submit("a")
        self.assertEqual(self.flow.sent, ["a"])
        self.assertEqual(self.flow.clicks, ["send", "send"])

    def test_enter_is_the_last_resort(self):
        self.flow.ignore_clicks = 2
        self.submit("a")
        self.assertEqual(self.flow.sent, ["a"])
        self.assertEqual(self.flow.clicks, ["send", "send", "enter"])

    def test_sent_without_a_tile_is_uncertain_and_not_resent(self):
        self.flow.make_tile = False
        with self.assertRaises(SubmitUncertain):
            self.submit("a")
        self.assertEqual(self.flow.sent, ["a"])

    def test_captcha_blocks_before_sending(self):
        self.flow.captcha = True
        with self.assertRaises(Blocked):
            self.submit("a")
        self.assertEqual(self.flow.sent, [])

    def test_quota_notice_raises_quota(self):
        self.flow.notice = "Bạn đang gửi quá nhiều yêu cầu"
        with self.assertRaises(QuotaExceeded):
            self.submit("a")

    def test_wrong_settings_are_never_used_silently(self):
        self.flow.chip = "Veo 3 crop_9_16 x4"
        with self.assertRaises(Blocked):
            self.submit("a")
        self.assertEqual(self.flow.sent, [])

    def test_only_pre_submit_concurrency_notice_allows_transfer(self):
        self.flow.notice = "Too many media generations in progress"
        with self.assertRaises(F.CapacityFull):
            self.submit("a")
        self.assertEqual(self.flow.sent, [])
        self.flow.after_send_notice = self.flow.notice
        self.flow.notice = ""
        self.flow.make_tile = False
        with self.assertRaises(SubmitUncertain):
            self.submit("a")
        self.assertEqual(self.flow.sent, ["a"])

    # --- ghép ảnh với cảnh ---
    def test_images_are_matched_by_prompt_even_when_finished_out_of_order(self):
        a, b = self.submit("cảnh a", 1), self.submit("cảnh b", 2)
        self.assertEqual(self.driver.poll(a), "running")
        self.flow.finish("cảnh b", "bbbbbbbb-1")
        self.assertEqual((self.driver.poll(a), self.driver.poll(b)), ("running", "done"))
        self.flow.finish("cảnh a", "aaaaaaaa-1")
        self.assertEqual(self.driver.poll(a), "done")
        self.assertEqual(self.driver.fetch(a, 1, self.root / "o").read_bytes(), b"aaaaaaaa-1")
        self.assertEqual(self.driver.fetch(b, 2, self.root / "o").read_bytes(), b"bbbbbbbb-1")

    def test_two_scenes_with_the_same_prompt_get_two_images(self):
        a, b = self.submit("giống nhau", 1), self.submit("giống nhau", 2)
        self.flow.seen["giống nhau"] = ["11111111-x", "22222222-x"]
        self.flow.ids[:0] = ["22222222-x", "11111111-x"]
        self.assertEqual((self.driver.poll(a), self.driver.poll(b)), ("done", "done"))
        self.assertNotEqual(self.driver.sent[a].media_id, self.driver.sent[b].media_id)

    def test_missed_handover_uses_the_only_new_image(self):
        a = self.submit("a")
        self.flow.finish("a", "aaaaaaaa-1", seen=False)
        self.assertEqual(self.driver.poll(a), "running")
        self.now += 4
        self.assertEqual(self.driver.poll(a), "done")
        self.assertEqual(self.driver.sent[a].media_id, "aaaaaaaa-1")

    def test_missed_handover_never_guesses_between_two_scenes(self):
        a, b = self.submit("a", 1), self.submit("b", 2)
        self.flow.finish("a", "aaaaaaaa-1", seen=False)
        self.driver.poll(a)
        self.now += 60
        self.assertTrue(self.driver.poll(a).startswith("error:"))
        self.assertEqual(self.driver.poll(b), "running")

    def test_flow_failure_and_timeout_are_reported(self):
        a, b = self.submit("a", 1), self.submit("b", 2)
        next(p for p in self.flow.pending if p["prompt"] == "a")["label"] = "Tạo không thành công"
        self.assertIn("không thành công", self.driver.poll(a))
        self.now += 601
        self.assertTrue(self.driver.poll(b).startswith("error:"))

    def test_broken_tile_with_retry_button_is_a_failure(self):
        a = self.submit("một con mèo")
        self.flow.pending, self.flow.failed = [], ["Đã xảy ra lỗi một con mèo"]
        self.assertEqual(self.driver.poll(a), "running")
        self.now += 6
        self.assertEqual(self.driver.poll(a), "error:Flow báo tạo ảnh hỏng: Đã xảy ra lỗi")

    # --- tải ---
    def finished(self, **options):
        self.driver = self.make(**options)
        handle = self.submit("a")
        self.flow.finish("a", "aaaaaaaa-1")
        self.driver.poll(handle)
        return handle

    def test_fetch_ignores_other_files_in_the_download_folder(self):
        handle = self.finished()
        (self.root / "dl" / "khac_12345678.jpg").write_bytes(b"khac")
        target = self.driver.fetch(handle, 7, self.root / "o")
        self.assertEqual((target.name, target.read_bytes()), ("7.jpg", b"aaaaaaaa-1"))
        self.assertTrue((self.root / "dl" / "khac_12345678.jpg").exists())

    def test_broken_download_button_falls_back_to_the_image_address(self):
        handle = self.finished()
        self.flow.download_works = False
        self.assertEqual(self.driver.fetch(handle, 7, self.root / "o").read_bytes(), b"goc")
        self.assertEqual(self.flow.fetched, "https://flow.google.com/asb/aaaaaaaa-1=s0")

    def test_2k_is_never_replaced_by_a_smaller_image(self):
        handle = self.finished(quality="2k")
        self.flow.download_works = False
        with self.assertRaisesRegex(RuntimeError, "2K"):
            self.driver.fetch(handle, 7, self.root / "o")


if __name__ == "__main__":
    unittest.main()
