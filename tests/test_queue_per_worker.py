"""Xếp hàng theo đệ (mặc định TẮT): đệ xong + tải xong → giao ngay mục kế tiếp trong cùng đoạn chat.

Toàn bộ chạy với trình duyệt giả (không gọi Muse thật, không tốn lượt)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runner import muse_image, muse_network
from runner.batch_image_store import BatchImageStore
from runner.store import Store
from tests.test_muse_network_live_fixes import _FakeAsyncSideChatBrowser


def _img(n: int, worker: str) -> dict:
    return {
        "src": f"https://cdn.muse.test/q_img_{n}.png",
        "w": 1280,
        "h": 720,
        "done": True,
        "label": "",
        "context": f"Ảnh số {n} xong rồi duy, {worker} vừa gửi về đây.",
    }


class FollowupPromptTests(unittest.TestCase):
    def test_image_followup_gives_one_item_to_the_free_worker(self) -> None:
        text = muse_network.build_followup_prompt("image", (7, "Cảnh rừng mưa"), "Đệ 2", "9:16")
        self.assertIn("Đệ 2 vừa xong và rảnh", text)
        self.assertIn("ĐÚNG 1 ảnh", text)
        self.assertIn("9:16", text)
        self.assertTrue(text.rstrip().endswith("7. Cảnh rừng mưa"))

    def test_video_followup_keeps_duration_and_unknown_worker_wording(self) -> None:
        text = muse_network.build_followup_prompt("video", (4, "Biển lúc hoàng hôn"), "", "16:9", 8)
        self.assertIn("Một đệ vừa rảnh", text)
        self.assertIn("ĐÚNG 1 video 8 giây", text)
        self.assertTrue(text.rstrip().endswith("4. Biển lúc hoàng hôn"))


class ImageQueueTests(unittest.TestCase):
    def _responses(self) -> list[dict]:
        img1, img2, img3 = _img(1, "đệ 1"), _img(2, "đệ 2"), _img(3, "đệ 3")
        return [
            {"found": False, "images": [], "videos": 0, "tail": ""},  # snapshot trước khi gửi
            {"found": True, "images": [img1], "videos": 0, "tail": ""},
            {"found": True, "images": [img1, img2], "videos": 0, "tail": ""},
            {"found": True, "images": [img1, img2, img3], "videos": 0, "tail": ""},
        ]

    def test_next_item_is_sent_into_same_chat_and_batch_waits_for_it(self) -> None:
        items = [(1, "Cảnh rừng bình minh"), (2, "Cảnh biển hoàng hôn")]
        offered: list[object] = []
        results: list[tuple] = []
        queue = [(3, "Cảnh núi tuyết")]

        def next_item(entry):
            offered.append(entry)
            return queue.pop(0) if queue else None

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            browser = _FakeAsyncSideChatBrowser(Path(tmp) / "downloads", self._responses())
            dispatched: list[int] = []
            with mock.patch.object(muse_image.time, "sleep", return_value=None):
                result = muse_image.generate_image_batch(
                    browser,
                    items,
                    agent_count=2,
                    aspect="16:9",
                    on_image_ready=lambda idx, _e, _u: dispatched.append(idx),
                    timeout=120,
                    next_item=next_item,
                    on_follow_result=lambda idx, status, err="": results.append((idx, status, err)),
                )

        self.assertEqual(len(browser.sent_requests), 2)  # lô đầu + 1 tin giao việc kế tiếp
        self.assertIn("Cảnh núi tuyết", browser.sent_requests[1])
        self.assertIn("ĐÚNG 1 ảnh", browser.sent_requests[1])
        self.assertEqual(results, [(3, "sent", "")])
        self.assertEqual(sorted(result["matched"].keys()), [1, 2, 3])
        self.assertEqual(result["missing"], [])
        self.assertEqual(dispatched, [1, 2, 3])
        self.assertEqual(len(offered), 3)  # mỗi ảnh xong hỏi một lần; hàng đợi chỉ còn 1 mục nên chỉ gửi 1 lần

    def test_default_off_sends_only_the_initial_batch(self) -> None:
        items = [(1, "Cảnh rừng bình minh"), (2, "Cảnh biển hoàng hôn")]
        responses = [
            {"found": False, "images": [], "videos": 0, "tail": ""},
            {"found": True, "images": [_img(1, "đệ 1"), _img(2, "đệ 2")], "videos": 0, "tail": ""},
        ]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            browser = _FakeAsyncSideChatBrowser(Path(tmp) / "downloads", responses)
            with mock.patch.object(muse_image.time, "sleep", return_value=None):
                muse_image.generate_image_batch(
                    browser, items, agent_count=2, aspect="16:9", timeout=120,
                    on_image_ready=lambda *_a: None,
                )
        self.assertEqual(len(browser.sent_requests), 1)


class QueueSettingsStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = Store(Path(self.tmp.name) / "studio.sqlite3")
        self.store.add_account("a@tuan89.site", "", 100)
        self.bstore = BatchImageStore(self.store)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_queue_flag_defaults_off_and_round_trips_for_images_and_video(self) -> None:
        self.assertFalse(self.bstore.settings()["queue_per_worker"])
        self.assertFalse(self.store.network_settings()["queue_per_worker"])
        self.bstore.save_settings({"queue_per_worker": True})
        self.assertTrue(self.bstore.settings()["queue_per_worker"])
        self.bstore.save_settings({"agent_count": 3})  # không làm mất cờ khi lưu phần khác
        self.assertTrue(self.bstore.settings()["queue_per_worker"])
        self.store.save_network_settings({"agent_count": 4, "queue_per_worker": True})
        self.assertTrue(self.store.network_settings()["queue_per_worker"])
        self.store.save_network_settings({"agent_count": 5})
        self.assertTrue(self.store.network_settings()["queue_per_worker"])

    def test_claim_follow_takes_only_matching_aspect_and_refs(self) -> None:
        jobs = self.bstore.enqueue(["A", "B", "C"], aspect="16:9")
        other = self.bstore.enqueue(["D"], aspect="9:16")
        running = self.bstore.claim_wave(1)  # job A đang chạy trong đợt
        got = self.bstore.claim_follow(str(running[0]["id"]))
        self.assertIsNotNone(got)
        self.assertEqual(got["prompt"], "B")  # cùng tỉ lệ 16:9, không lấy "D" (9:16)
        self.assertEqual(got["status"], "running")
        self.assertNotEqual(got["id"], other[0]["id"])
        self.assertIsNone(self.bstore.claim_follow("khong-co-job"))


if __name__ == "__main__":
    unittest.main()
