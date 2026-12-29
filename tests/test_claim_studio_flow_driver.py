"""Bộ điều khiển Flow của Claim Studio, chạy với trình duyệt GIẢ LẬP (không có Chrome, không có tài khoản Flow)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from runner.claim_studio import flow_driver as F
from runner.claim_studio import jobs as J
from runner.claim_studio.runner import Blocked, QuotaExceeded, SubmitUncertain


class FakeKeys:
    def __init__(self, element):
        self.element = element

    def send_keys(self, *keys):
        self.element.typed.extend(keys)


class FakeSwitch:
    def __init__(self, element):
        self.active_element = element


class FakeDriver:
    """Trả lời các đoạn JavaScript theo đúng hằng số đã định nghĩa trong flow_driver."""

    def __init__(self):
        self.clicks: list[str] = []
        self.tiles: list[str] = []          # mã ô hiện có trên trang
        self.states: dict[str, dict] = {}   # trạng thái từng ô
        self.text = "Quá trình tạo sẽ tốn 0 tín dụng"
        self.buttons: set[str] = {"Video", "Hình ảnh", "16:9", "Nano Banana 2.1", "Cao", "x1", "Bắt đầu tạo", "Đổi tên", "Tải xuống", "1K"}
        self.on_download = None
        self.box = type("Box", (), {"typed": []})()
        self.box.send_keys = lambda *keys: self.box.typed.extend(keys)
        self.switch_to = FakeSwitch(self.box)
        self.on_submit = None

    def execute_async_script(self, js, *args):
        import base64
        self.direct_calls = getattr(self, "direct_calls", []) + [args[0]]
        return {"ok": True, "type": "image/png",
                "data": "data:image/png;base64," + base64.b64encode(b"PNGDATA").decode()}

    def execute_script(self, js, *args):
        if js is F.JS_CLICK:
            label = args[0]
            hit = next((b for b in self.buttons if self._match(label, b)), None)
            if hit is None:
                return False
            self.clicks.append(hit)
            if hit == "Bắt đầu tạo" and self.on_submit:
                self.on_submit(self)
            if hit == "1K" and self.on_download:
                self.on_download(self)
            return True
        if js is F.JS_TILES:
            return list(self.tiles)
        if js is F.JS_TILE_STATE:
            return self.states.get(args[0], {"found": False, "busy": False, "error": ""})
        if js is F.JS_SRC:
            return getattr(self, "direct_url", "")  # rỗng: các test dùng đường menu
        if js is F.JS_MORE:
            return args[0] in self.tiles
        if js is F.JS_CONTEXT:
            return args[0] in self.tiles
        if js is F.JS_CLOSE_MENUS:
            return True
        if js is F.JS_SEND:
            if self.on_submit:
                self.on_submit(self)
            return True
        if "Nano Banana" in js and "x1" in js:
            return bool(getattr(self, "chip_ready", False))
        if "innerText" in js:
            return self.text
        raise AssertionError("JS không biết")

    @staticmethod
    def _match(pattern, label):
        import re
        return re.search(pattern, label, re.I) is not None


class FakeSession:
    def __init__(self, driver):
        self.driver = driver
        self.prompts: list[str] = []
        self.dumps: list[str] = []

    def prompt(self, text):
        self.prompts.append(text)

    def prompt_box(self):
        driver = self.driver

        class Box:
            def send_keys(self, *keys):
                if F.ENTER in keys and driver.on_submit:
                    driver.on_submit(driver)

        return Box()

    def dump(self, reason):
        self.dumps.append(reason)


def image_job(scene=1):
    return J.SceneJob(kind="image", scene=scene)


class DirectDownloadTests(unittest.TestCase):
    def test_direct_url_saves_scene_without_menu(self):
        import tempfile
        fake = FakeDriver()
        fake.direct_url = "https://flow.google.com/asb/abc=s1600-rw"
        fake.tiles = ["t1"]
        session = FakeSession(fake)
        with tempfile.TemporaryDirectory() as tmp:
            driver = F.FlowClaimDriver(session, Path(tmp) / "dl", sleep=lambda s: None, poll_seconds=0)
            target = driver.fetch("t1", 4, Path(tmp) / "out")
            self.assertEqual(target.name, "4.png")
            self.assertEqual(target.read_bytes(), b"PNGDATA")
        self.assertEqual(fake.direct_calls, ["https://flow.google.com/asb/abc=s1600-rw"])
        self.assertEqual(fake.clicks, [])  # không bấm menu nào


class FlowClaimDriverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.downloads = self.root / "downloads"
        self.downloads.mkdir()
        self.fake = FakeDriver()
        self.session = FakeSession(self.fake)
        self.sleeps = []
        self.driver = F.FlowClaimDriver(self.session, self.downloads, sleep=lambda s: self.sleeps.append(s),
                                        clock=self._clock, wait_seconds=10, poll_seconds=1)
        self.now = 0.0

    def _clock(self):
        self.now += 0.5
        return self.now

    def tearDown(self):
        self.tmp.cleanup()

    def test_video_is_not_connected_yet(self):
        with self.assertRaises(Blocked):
            self.driver.submit(J.SceneJob(kind="video", scene=1), "p", "16:9")

    def test_settings_are_applied_in_documented_order(self):
        self.driver.ensure_image_settings()
        self.assertEqual(self.fake.clicks[-5:], ["Hình ảnh", "16:9", "Nano Banana 2.1", "Cao", "x1"])

    def test_settings_do_not_check_credit_anymore(self):
        self.fake.text = "Quá trình tạo sẽ tốn 5 tín dụng"
        self.driver.ensure_image_settings()
        self.assertEqual(self.fake.clicks[-5:], ["Hình ảnh", "16:9", "Nano Banana 2.1", "Cao", "x1"])

    def test_submit_returns_handle_of_new_tile_only(self):
        self.fake.tiles = ["old"]
        self.fake.on_submit = lambda d: d.tiles.append("new1")
        handle = self.driver.submit(image_job(), "prompt cảnh 1", "16:9")
        self.assertEqual(handle, "new1")
        self.assertEqual(self.session.prompts, ["prompt cảnh 1"])

    def test_no_new_tile_is_uncertain_and_not_resubmitted(self):
        self.fake.tiles = []
        with self.assertRaises(SubmitUncertain):
            self.driver.submit(image_job(), "p", "16:9")
        self.assertEqual(self.session.prompts, ["p"])  # gửi đúng một lần, không gửi lại

    def test_captcha_blocks(self):
        self.fake.text = "Vui lòng xác minh bạn không phải robot captcha"
        with self.assertRaises(Blocked):
            self.driver.submit(image_job(), "p", "16:9")

    def test_quota_text_raises_quota(self):
        self.fake.text = "Bạn đang gửi quá nhiều yêu cầu"
        with self.assertRaises(QuotaExceeded):
            self.driver.submit(image_job(), "p", "16:9")

    def test_poll_states(self):
        self.fake.states = {
            "a": {"found": True, "busy": True, "error": ""},
            "b": {"found": True, "busy": False, "error": ""},
            "c": {"found": True, "busy": False, "error": "Tạo không thành công"},
        }
        self.assertEqual(self.driver.poll("a"), "running")
        self.assertEqual(self.driver.poll("b"), "done")
        self.assertTrue(self.driver.poll("c").startswith("error:"))
        self.assertEqual(self.driver.poll("missing"), "running")

    def test_fetch_renames_then_downloads_and_returns_scene_file(self):
        self.fake.tiles = ["t1"]

        def finish_download(driver):
            (self.downloads / "1_bacbcf14.jpg").write_bytes(b"img")

        self.fake.on_download = finish_download
        target = self.driver.fetch("t1", 1, self.root / "staging")
        self.assertEqual(target.name, "1.jpg")
        self.assertEqual(target.read_bytes(), b"img")
        # Đổi tên trước khi tải: gõ số cảnh rồi Enter
        self.assertIn("1", self.fake.box.typed)
        self.assertLess(self.fake.clicks.index("Đổi tên"), self.fake.clicks.index("Tải xuống"))

    def test_fetch_ignores_files_of_other_scenes(self):
        self.fake.tiles = ["t1"]
        self.fake.on_download = lambda d: (self.downloads / "2_xyz.jpg").write_bytes(b"x")
        self.driver.wait_seconds = 1
        with self.assertRaises(RuntimeError):
            self.driver.fetch("t1", 1, self.root / "staging")


if __name__ == "__main__":
    unittest.main()
