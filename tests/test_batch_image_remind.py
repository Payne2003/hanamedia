"""Tạo ảnh hàng loạt: khi đệ im lặng mà còn thiếu ảnh thì nhắc TẤT CẢ đệ gửi về (trình duyệt giả, không gọi Muse thật)."""
from __future__ import annotations

import itertools
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runner import muse_image
from tests.test_muse_network_live_fixes import _FakeAsyncSideChatBrowser


def _img(n: int) -> dict:
    return {
        "src": f"https://cdn.muse.test/remind_img_{n}.png",
        "w": 1280,
        "h": 720,
        "done": True,
        "label": "",
        "context": f"Ảnh số {n} xong rồi duy, đệ {n} vừa gửi về đây.",
    }


class RemindMissingTests(unittest.TestCase):
    def test_reminder_sent_to_all_workers_for_missing_images_while_idle(self) -> None:
        items = [(1, "Cảnh rừng"), (2, "Cảnh biển"), (3, "Cảnh núi")]
        responses = [{"found": False, "images": [], "videos": 0, "tail": ""}] + [
            {"found": True, "images": [_img(1)], "videos": 0, "tail": ""}
        ]
        clock = itertools.count(0, 5.0)  # mỗi lần đọc đồng hồ tăng 5 giây
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            browser = _FakeAsyncSideChatBrowser(Path(tmp) / "downloads", responses)
            with mock.patch.object(muse_image.time, "sleep", return_value=None), \
                 mock.patch.object(muse_image.time, "monotonic", side_effect=lambda: float(next(clock))):
                result = muse_image.generate_image_batch(
                    browser, items, agent_count=3, aspect="16:9",
                    on_image_ready=lambda *_a: None, timeout=900,
                )

        reminders = [r for r in browser.sent_requests if "chưa nhận được ảnh" in r]
        self.assertGreaterEqual(len(reminders), 1, "không có tin nhắc khi đệ im lặng")
        self.assertLessEqual(len(reminders), muse_image.REMIND_MAX)
        self.assertIn("2, 3", reminders[0], "tin nhắc phải nêu đủ số ảnh còn thiếu")
        self.assertIn("Không tạo ảnh mới", reminders[0])
        self.assertEqual(sorted(result["matched"].keys()), [1])
        self.assertEqual(sorted(result["missing"]), [2, 3])

    def test_no_reminder_when_all_images_arrive(self) -> None:
        items = [(1, "Cảnh rừng"), (2, "Cảnh biển")]
        responses = [
            {"found": False, "images": [], "videos": 0, "tail": ""},
            {"found": True, "images": [_img(1), _img(2)], "videos": 0, "tail": ""},
        ]
        clock = itertools.count(0, 5.0)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            browser = _FakeAsyncSideChatBrowser(Path(tmp) / "downloads", responses)
            with mock.patch.object(muse_image.time, "sleep", return_value=None), \
                 mock.patch.object(muse_image.time, "monotonic", side_effect=lambda: float(next(clock))):
                muse_image.generate_image_batch(
                    browser, items, agent_count=2, aspect="16:9",
                    on_image_ready=lambda *_a: None, timeout=900,
                )
        self.assertFalse([r for r in browser.sent_requests if "chưa nhận được ảnh" in r])


class _WrongTabBrowser(_FakeAsyncSideChatBrowser):
    """Tab đoạn chat phụ của đợt không chọn lại được (ví dụ Chrome đang ở đoạn chat chính): không được gửi gì."""

    def chat_window(self):
        return "side-tab"

    def focus_chat_window(self, handle, need_thread=True):
        self.focus_calls = getattr(self, "focus_calls", 0) + 1
        return False


class RemindWrongTabTests(unittest.TestCase):
    def test_no_reminder_or_followup_when_wave_tab_is_lost(self) -> None:
        items = [(1, "Cảnh rừng"), (2, "Cảnh biển"), (3, "Cảnh núi")]
        responses = [{"found": False, "images": [], "videos": 0, "tail": ""}] * 3
        clock = itertools.count(0, 5.0)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            browser = _WrongTabBrowser(Path(tmp) / "downloads", responses)
            with mock.patch.object(muse_image.time, "sleep", return_value=None), \
                 mock.patch.object(muse_image.time, "monotonic", side_effect=lambda: float(next(clock))):
                muse_image.generate_image_batch(
                    browser, items, agent_count=3, aspect="16:9",
                    on_image_ready=lambda *_a: None, timeout=900,
                )
        self.assertGreaterEqual(browser.focus_calls, 1, "phải kiểm tra tab đoạn chat phụ trước khi nhắc")
        self.assertFalse([r for r in browser.sent_requests if "chưa nhận được ảnh" in r],
                         "không được nhắc ở đoạn chat chính khi mất tab đoạn chat phụ")


if __name__ == "__main__":
    unittest.main()
