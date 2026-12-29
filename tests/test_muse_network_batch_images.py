"""Kiểm thử toàn diện tính năng Tạo ảnh hàng loạt qua Muse Network (Batch Image Studio).

Bao phủ:
1. Mẫu prompt Muse Network tạo ảnh chuẩn tiếng Việt (giữ nguyên prompt từng dòng).
2. Phân tích phản hồi >6 ảnh (10 ảnh), tách tên đệ (Đệ 1, Đệ 2) không nhầm với số ảnh,
   và không đoán theo vị trí khi thiếu/mơ hồ số thứ tự (đưa vào unmatched -> needs_review).
3. Tự động tải vào <save_dir>/Anh/ (001_, 002_, không ghi đè -> _2, chống tải trùng),
   cổng xác minh mở được bằng Pillow, retry tải tối đa 3 lần KHÔNG gửi lại prompt,
   tải lại 1 ảnh (`redownload_one`), và tự tải tiếp ảnh thiếu khi mở lại app (`resume_missing_downloads`).
4. Chia đợt tuần tự (5 prompt với N=2 -> đợt 2, 2, 1 qua `open_side_chat`), bảo vệ lỗi mơ hồ
   sau `before_submit()` (`send_state="uncertain"`, `status="needs_review"`, `retry_failed()` bỏ qua),
   và cách ly lỗi hoàn toàn không làm đổi `video_engine.enabled`.
5. Vòng khép kín HTTP API (`AppServer`) và giao diện Qt offscreen (`BatchImagesPage` trong `MainWindow`).
"""
from __future__ import annotations

import base64
from contextlib import nullcontext
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from PIL import Image

from runner import authz, muse_image, muse_network
from runner.batch_image_engine import BatchImageEngine
from runner.batch_image_store import BatchImageStore
from runner.store import Store

HAS_QT = importlib.util.find_spec("PySide6") is not None


def make_png_bytes(width: int = 24, height: int = 24, color: tuple[int, int, int] = (255, 128, 0)) -> bytes:
    """Tạo dữ liệu PNG hợp lệ có thể mở được bằng Pillow."""
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def make_jpeg_bytes(width: int = 24, height: int = 24, color: tuple[int, int, int] = (20, 120, 220)) -> bytes:
    """Tạo dữ liệu JPEG hợp lệ có thể mở được bằng Pillow."""
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="JPEG")
    return buf.getvalue()


def make_png_data_url(color: tuple[int, int, int] = (255, 128, 0)) -> str:
    encoded = base64.b64encode(make_png_bytes(color=color)).decode("ascii")
    return f"data:image/png;base64,{encoded}"


class _FakeDriver:
    """Trình duyệt giả tối thiểu dùng cho kiểm thử luồng `muse_image.generate_image_batch`."""

    engine_id = "playwright"

    def __init__(self, current_url: str = "https://muse.ai/thread/batch-img-1"):
        self.current_url = current_url
        self.scripts: list[tuple] = []
        self.labeled_responses: list[dict] = []
        self.fetch_handler = None
        self._poll_index = 0
        self.visited: list[str] = []

    def get(self, url: str) -> None:
        self.visited.append(str(url))
        self.current_url = str(url)

    def execute_script(self, script, *args):
        self.scripts.append((script, args))
        if script is muse_image.JS_RESULT_IMAGES_LABELED:
            if not self.labeled_responses:
                return {"found": True, "images": [], "videos": 0, "tail": ""}
            idx = min(self._poll_index, len(self.labeled_responses) - 1)
            self._poll_index += 1
            return self.labeled_responses[idx]
        return {}

    def execute_async_script(self, script, *args):
        if callable(self.fetch_handler):
            return self.fetch_handler(args[0] if args else "")
        return {"ok": False, "error": "no fetch_handler"}

    def set_script_timeout(self, _timeout):
        return None


class _FakeSideChatBrowser:
    """Giả lập `MuseBrowser` chạy Đoạn chat phụ cho kiểm thử wave & send-uncertainty."""

    def __init__(
        self,
        downloads_dir: Path,
        *,
        labeled_responses: list[dict] | None = None,
        on_send=None,
        fetch_handler=None,
        chat_url: str = "https://muse.ai/thread/side-img-1",
    ):
        self.downloads = Path(downloads_dir)
        self.downloads.mkdir(parents=True, exist_ok=True)
        self.profile = self.downloads.parent / "profiles" / "acc1"
        self.driver = _FakeDriver(current_url=chat_url)
        self.driver.labeled_responses = list(labeled_responses or [])
        self.driver.fetch_handler = fetch_handler
        self._on_send = on_send
        self.open_side_chat_calls: int = 0
        self.sent_requests: list[str] = []
        self.phases: list[str] = []
        self.urls_seen: list[str] = []

    def open_side_chat(self) -> bool:
        self.open_side_chat_calls += 1
        return True

    def guard(self) -> None:
        return None

    def quota_notice(self):
        return None

    def named(self, _selector, _names):
        return None

    def wait_previous(self) -> None:
        return None

    def composer(self):
        return object()

    def clear_attachments(self) -> None:
        return None

    def attach_images(self, _images) -> None:
        return None

    def wait(self, fn, _timeout, _message):
        return fn()

    def exclusive(self):
        return nullcontext()

    def phase(self, text: str) -> None:
        self.phases.append(str(text))

    def url_seen(self, url: str) -> None:
        self.urls_seen.append(str(url))

    def type_and_send(self, _box, request, _full, _marker, _images, before_submit, _enter):
        self.sent_requests.append(request)
        if callable(self._on_send):
            return self._on_send(request, before_submit)
        if callable(before_submit):
            before_submit()
        return None


def _wait_until(predicate, timeout: float = 8.0, interval: float = 0.03) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class MuseNetworkImagePromptTests(unittest.TestCase):
    """1. Kiểm thử mẫu prompt chuẩn tiếng Việt cho Muse Network tạo ảnh hàng loạt."""

    def test_exact_image_batch_prompt_template_and_verbatim_lines(self):
        prompt = muse_network.build_image_batch_prompt(
            [(1, "Con mèo cam"), (2, "Chú chó trắng")],
            agent_count=3,
            aspect="9:16",
        )
        expected_header = (
            "Bạn có 3 đệ trong Muse Network. Giao cả 3 đệ tạo ảnh CÙNG MỘT LÚC, tỉ lệ 9:16. "
            "Mỗi dòng là 1 ảnh, giữ nguyên prompt. Trả ảnh ghi rõ Ảnh số mấy. "
            "Đệ hết lượt thì chuyển cho đệ khác, không làm lại ảnh đã xong."
        )
        self.assertIn(expected_header, prompt)
        lines = prompt.splitlines()
        self.assertIn("1. Con mèo cam", lines)
        self.assertIn("2. Chú chó trắng", lines)

    def test_prompt_preserves_special_text_and_clamps_agent_count(self):
        prompt = muse_network.build_image_batch_prompt(
            [(4, "Cảnh hoàng hôn 16:9, ánh sáng điện ảnh (8K)"), (5, "Studio portrait — soft key light")],
            agent_count=99,
            aspect="1:1",
        )
        self.assertIn("Bạn có 50 đệ trong Muse Network. Giao cả 50 đệ tạo ảnh CÙNG MỘT LÚC, tỉ lệ 1:1.", prompt)
        self.assertIn("4. Cảnh hoàng hôn 16:9, ánh sáng điện ảnh (8K)", prompt)
        self.assertIn("5. Studio portrait — soft key light", prompt)


class MuseNetworkImageParsingTests(unittest.TestCase):
    """2. Phân tích nhiều hơn 6 ảnh (10 ảnh), tách tên đệ & xử lý số ảnh thiếu/mơ hồ."""

    def test_parses_ten_images_extracts_workers_and_never_confuses_worker_id_with_image_number(self):
        entries = []
        for idx in range(1, 11):
            # Cố tình đảo số đệ khác số ảnh: Ảnh số 1 do Đệ 2 làm, Ảnh số 2 do Đệ 1 làm...
            worker_no = 2 if idx == 1 else (1 if idx == 2 else ((idx % 4) + 1))
            entries.append(
                {
                    "src": f"https://cdn.muse.test/img_{idx}.png",
                    "label": f"Đệ {worker_no} trả Ảnh số {idx}",
                    "context": f"Đệ {worker_no} hoàn thành Ảnh số {idx} tỉ lệ 9:16",
                    "done": True,
                }
            )

        parsed = muse_network.parse_labeled_media_results(entries, list(range(1, 11)), kind="image")
        self.assertEqual(len(parsed["matched"]), 10)
        self.assertEqual(parsed["missing"], [])
        self.assertEqual(parsed["unmatched"], [])
        self.assertEqual(parsed["duplicate_indices"], [])

        # Ảnh số 1 do Đệ 2 làm — tuyệt đối không nhầm "Đệ 2" thành Ảnh số 2
        self.assertEqual(parsed["matched"][1]["src"], "https://cdn.muse.test/img_1.png")
        self.assertEqual(parsed["matched"][1]["worker"], "Đệ 2")
        self.assertEqual(parsed["matched"][2]["src"], "https://cdn.muse.test/img_2.png")
        self.assertEqual(parsed["matched"][2]["worker"], "Đệ 1")
        self.assertEqual(parsed["matched"][10]["src"], "https://cdn.muse.test/img_10.png")

    def test_generate_image_batch_reads_more_than_six_images_in_single_reply(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            items = [(i, f"Prompt ảnh số {i}") for i in range(1, 11)]
            ten_images = [
                {
                    "src": f"https://cdn.muse.test/wave10_{i}.png",
                    "w": 512,
                    "h": 512,
                    "done": True,
                    "label": f"Đệ {2 if i == 1 else 1}: Ảnh số {i}",
                    "context": f"Đệ {2 if i == 1 else 1} đã tạo Ảnh số {i}",
                }
                for i in range(1, 11)
            ]
            # Lần 1 chụp before_srcs (rỗng), lần 2 trả đủ 10 ảnh đã hoàn tất
            browser = _FakeSideChatBrowser(
                Path(tmp) / "dl",
                labeled_responses=[
                    {"found": False, "images": [], "videos": 0, "tail": ""},
                    {"found": True, "images": ten_images, "videos": 0, "tail": "Đã xong 10 ảnh"},
                ],
            )
            ready_events: list[tuple[int, str]] = []
            res = muse_image.generate_image_batch(
                browser,
                items=items,
                agent_count=10,
                aspect="16:9",
                on_image_ready=lambda idx, entry, _url: ready_events.append((int(idx), entry.get("worker", ""))),
                timeout=30,
            )
            self.assertFalse(res["send_uncertain"])
            self.assertEqual(len(res["matched"]), 10)
            self.assertEqual(res["missing"], [])
            self.assertEqual(res["unmatched"], [])
            self.assertEqual(len(ready_events), 10)
            self.assertEqual(dict(ready_events)[1], "Đệ 2")
            self.assertEqual(dict(ready_events)[2], "Đệ 1")

    def test_missing_or_ambiguous_image_number_is_not_guessed_and_marks_needs_review(self):
        # Kiểm tra parser mức đơn vị
        entries = [
            {"src": "https://cdn.muse.test/ok1.png", "label": "Đệ 1: Ảnh số 1", "context": ""},
            {"src": "https://cdn.muse.test/unknown.png", "label": "Đệ 2: Đã hoàn thành xong ảnh", "context": ""},
            {"src": "https://cdn.muse.test/ambig.png", "label": "Ảnh số 2 và Ảnh số 3", "context": ""},
        ]
        parsed = muse_network.parse_labeled_media_results(entries, [1, 2, 3], kind="image")
        self.assertEqual(list(parsed["matched"].keys()), [1])
        self.assertEqual(parsed["missing"], [2, 3])
        self.assertEqual(len(parsed["unmatched"]), 2)
        for item in parsed["unmatched"]:
            self.assertIsNone(item["index"])
            self.assertIn("cần kiểm tra", item["reason"].lower())

        # Kiểm tra end-to-end qua BatchImageEngine -> job thiếu số bị đánh dấu needs_review
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            save_dir = root / "save"
            store = Store(root / "studio.sqlite3")
            store.add_account("img@tuan89.site", "", 100)
            bstore = BatchImageStore(store)
            bstore.save_settings({"provider": "muse"})  # đường Muse Network
            bstore.save_settings({"save_dir": str(save_dir), "agent_count": 2, "aspect": "16:9"})
            jobs = bstore.enqueue(["Con mèo", "Chú chó"])

            png_url = make_png_data_url((100, 200, 50))
            fake_result = {
                "send_uncertain": False,
                "chat_url": "https://muse.ai/thread/ambig-wave",
                "matched": {1: {"src": png_url, "worker": "Đệ 1"}},
                "unmatched": [{"src": "https://cdn.muse.test/no_label.png", "label": "Ảnh xong", "reason": "Không rõ số thứ tự (cần kiểm tra)"}],
                "missing": [2],
                "duplicate_indices": [],
                "main_quota": False,
                "quota_error": "",
                "subagent_notes": [],
            }
            fake_browser = _FakeSideChatBrowser(root / "dl")
            engine = BatchImageEngine(store, video_engine=None, data_dir=root, images=bstore, browser_factory=lambda _acc: fake_browser)
            try:
                with mock.patch.object(muse_image, "generate_image_batch", return_value=fake_result):
                    engine.start(agent_count=2)
                    self.assertTrue(_wait_until(lambda: not engine.snapshot()["running"]))
                j1 = bstore.get_job(jobs[0]["id"])
                j2 = bstore.get_job(jobs[1]["id"])
                self.assertEqual(j1["status"], "done")
                self.assertEqual(j2["status"], "needs_review")
                self.assertIn("cần kiểm tra", (j2["error"] + " " + j2["phase"]).lower())
            finally:
                engine.shutdown()


class AutoDownloadAndRetryTests(unittest.TestCase):
    """3. Tự động tải vào <save_dir>/Anh/, chống ghi đè, cổng Pillow, retry 3 lần & tự tải tiếp khi mở lại."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.save_dir = self.root / "ket_qua"
        self.store = Store(self.root / "studio.sqlite3")
        self.store.add_account("a@tuan89.site", "", 100)
        self.bstore = BatchImageStore(self.store)
        self.bstore.save_settings({"save_dir": str(self.save_dir), "agent_count": 2, "aspect": "16:9"})
        self.bstore.save_settings({"provider": "muse"})  # các test này kiểm thử đường Muse Network
        self.valid_png = make_png_bytes(32, 32, (240, 120, 20))
        self.valid_jpg = make_jpeg_bytes(32, 32, (15, 90, 200))

    def tearDown(self):
        self.tmp.cleanup()

    def test_auto_creates_anh_folder_numbering_no_overwrite_and_no_duplicate(self):
        anh_dir = muse_network.ensure_media_subdir(self.save_dir, "image")
        self.assertTrue(anh_dir.is_dir())
        self.assertEqual(anh_dir, self.save_dir / "Anh")

        r1 = muse_network.download_with_retries(
            lambda _part: self.valid_png,
            anh_dir,
            number=1,
            prompt="Con mèo cam",
            ext=".png",
            kind="image",
            retry_delay=0.0,
        )
        r2 = muse_network.download_with_retries(
            lambda _part: self.valid_jpg,
            anh_dir,
            number=2,
            prompt="Chú chó trắng",
            ext=".jpg",
            kind="image",
            retry_delay=0.0,
        )
        self.assertTrue(r1["ok"] and r2["ok"])
        p1, p2 = Path(r1["path"]), Path(r2["path"])
        self.assertEqual(p1.parent, anh_dir)
        self.assertTrue(p1.name.startswith("001_"))
        self.assertTrue(p2.name.startswith("002_"))

        # Lưu thêm một ảnh khác trùng số 1 + cùng prompt -> KHÔNG ghi đè, tạo hậu tố _2
        other_png = make_png_bytes(40, 40, (10, 200, 10))
        r1_second = muse_network.download_with_retries(
            lambda _part: other_png,
            anh_dir,
            number=1,
            prompt="Con mèo cam",
            ext=".png",
            kind="image",
            retry_delay=0.0,
        )
        self.assertTrue(r1_second["ok"])
        p1_second = Path(r1_second["path"])
        self.assertNotEqual(p1_second, p1)
        self.assertTrue(p1_second.stem.endswith("_2"))
        self.assertEqual(p1.read_bytes(), self.valid_png)
        self.assertEqual(p1_second.read_bytes(), other_png)

        # File đã xác minh tồn tại sẵn -> KHÔNG tải trùng (fetch_fn không được gọi)
        fetch_calls = 0

        def _should_not_run(_part):
            nonlocal fetch_calls
            fetch_calls += 1
            return self.valid_png

        r_dup = muse_network.download_with_retries(
            _should_not_run,
            anh_dir,
            number=1,
            prompt="Con mèo cam",
            ext=".png",
            kind="image",
            retry_delay=0.0,
            existing_path=str(p1),
            existing_sha256=r1["sha256"],
        )
        self.assertTrue(r_dup["ok"])
        self.assertTrue(r_dup["skipped_duplicate"])
        self.assertEqual(r_dup["attempts"], 0)
        self.assertEqual(fetch_calls, 0)
        self.assertEqual(r_dup["path"], str(p1))

    def test_openability_gate_rejects_corrupt_empty_non_image_and_accepts_valid_png_jpeg(self):
        anh_dir = muse_network.ensure_media_subdir(self.save_dir, "image")
        engine = BatchImageEngine(self.store, video_engine=None, data_dir=self.root, images=self.bstore)
        try:
            for label, bad_bytes in (
                ("empty", b""),
                ("text", b"<html>502 Bad Gateway</html>"),
                ("corrupt_png", b"\x89PNG\r\n\x1a\n" + b"\x00corrupt_truncated"),
            ):
                with self.subTest(case=label):
                    res = muse_network.download_with_retries(
                        lambda _part, b=bad_bytes: b,
                        anh_dir,
                        number=9,
                        prompt=f"Ảnh hỏng {label}",
                        ext=".png",
                        kind="image",
                        max_attempts=1,
                        retry_delay=0.0,
                    )
                    self.assertFalse(res["ok"])

                    job = self.bstore.enqueue([f"Prompt hỏng {label}"])[0]
                    bad_data_url = "data:image/png;base64," + base64.b64encode(bad_bytes).decode("ascii")
                    dl = engine._download_item(job, bad_data_url, browser=None)
                    self.assertFalse(dl["ok"])
                    updated = self.bstore.get_job(job["id"])
                    self.assertNotEqual(updated["status"], "done")
                    self.assertNotEqual(updated["phase"], "Xong")
                    self.assertEqual(updated["status"], "download_failed")

            # Chỉ PNG & JPEG mở được bằng Pillow mới được đánh dấu "done" ("Xong")
            for ext_name, data_url in (
                ("png", "data:image/png;base64," + base64.b64encode(self.valid_png).decode("ascii")),
                ("jpeg", "data:image/jpeg;base64," + base64.b64encode(self.valid_jpg).decode("ascii")),
            ):
                with self.subTest(valid=ext_name):
                    job = self.bstore.enqueue([f"Prompt hợp lệ {ext_name}"])[0]
                    dl = engine._download_item(job, data_url, browser=None)
                    self.assertTrue(dl["ok"], dl.get("error"))
                    updated = self.bstore.get_job(job["id"])
                    self.assertEqual(updated["status"], "done")
                    self.assertEqual(updated["phase"], "Xong")
                    with Image.open(updated["file_path"]) as img:
                        img.verify()
        finally:
            engine.shutdown()

    def test_download_retries_three_times_without_resending_prompt_and_redownload_one(self):
        # Trường hợp 1: Tải thất bại 2 lần, lần 3 thành công -> attempts=3, prompt chỉ gửi ĐÚNG 1 LẦN
        jobs_ok = self.bstore.enqueue(["Mèo ngồi trên mái nhà"])
        fetch_attempts = {"n": 0}

        def flaky_fetch(_src):
            fetch_attempts["n"] += 1
            if fetch_attempts["n"] < 3:
                return {"ok": False, "error": f"lỗi mạng lần {fetch_attempts['n']}"}
            return {"ok": True, "data": base64.b64encode(self.valid_png).decode("ascii"), "type": "image/png"}

        browser_ok = _FakeSideChatBrowser(
            self.root / "dl1",
            labeled_responses=[
                {"found": False, "images": [], "videos": 0, "tail": ""},
                {
                    "found": True,
                    "images": [
                        {
                            "src": "https://cdn.muse.test/cat1.png",
                            "w": 512,
                            "h": 512,
                            "done": True,
                            "label": "Đệ 1: Ảnh số 1",
                            "context": "Đệ 1 xong Ảnh số 1",
                        }
                    ],
                    "videos": 0,
                    "tail": "Xong Ảnh số 1",
                },
            ],
            fetch_handler=flaky_fetch,
        )
        engine = BatchImageEngine(
            self.store,
            video_engine=None,
            data_dir=self.root,
            images=self.bstore,
            browser_factory=lambda _acc: browser_ok,
        )
        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", side_effect=RuntimeError("offline")), \
                 mock.patch.object(muse_image.time, "sleep", lambda _s: None), \
                 mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                engine.start(agent_count=1)
                self.assertTrue(_wait_until(lambda: not engine.snapshot()["running"]))

            job1 = self.bstore.get_job(jobs_ok[0]["id"])
            self.assertEqual(job1["status"], "done")
            self.assertEqual(job1["download_attempts"], 3)
            self.assertEqual(len(browser_ok.sent_requests), 1)
            self.assertTrue(Path(job1["file_path"]).is_file())
            self.assertEqual(Path(job1["file_path"]).parent, self.save_dir / "Anh")
        finally:
            engine.shutdown()

        # Trường hợp 2: Tải thất bại cả 3 lần -> download_failed, download_attempts=3, KHÔNG gửi lại prompt;
        # sau đó bấm redownload_one(job_id) -> thành công mà KHÔNG gửi lại prompt!
        jobs_fail = self.bstore.enqueue(["Chó chạy ngoài bãi biển"])
        browser_fail = _FakeSideChatBrowser(
            self.root / "dl2",
            labeled_responses=[
                {"found": False, "images": [], "videos": 0, "tail": ""},
                {
                    "found": True,
                    "images": [
                        {
                            "src": "https://cdn.muse.test/dog2.png",
                            "w": 512,
                            "h": 512,
                            "done": True,
                            "label": "Đệ 2: Ảnh số 2",
                            "context": "Đệ 2 xong Ảnh số 2",
                        }
                    ],
                    "videos": 0,
                    "tail": "Xong Ảnh số 2",
                },
            ],
            fetch_handler=lambda _src: {"ok": False, "error": "timeout"},
        )
        engine2 = BatchImageEngine(
            self.store,
            video_engine=None,
            data_dir=self.root,
            images=self.bstore,
            browser_factory=lambda _acc: browser_fail,
        )
        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", side_effect=RuntimeError("HTTP 503")), \
                 mock.patch.object(muse_image.time, "sleep", lambda _s: None), \
                 mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                engine2.start(agent_count=1)
                self.assertTrue(_wait_until(lambda: not engine2.snapshot()["running"]))

            j2 = self.bstore.get_job(jobs_fail[0]["id"])
            self.assertEqual(j2["status"], "download_failed")
            self.assertEqual(j2["download_attempts"], 3)
            self.assertEqual(j2["send_state"], "sent")
            self.assertEqual(j2["source_url"], "https://cdn.muse.test/dog2.png")
            self.assertEqual(len(browser_fail.sent_requests), 1)

            # Tải lại 1 ảnh (redownload_one) — tuyệt đối không gửi lại prompt!
            with mock.patch.object(muse_network, "fetch_url_bytes", return_value=(self.valid_png, ".png")), \
                 mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                res_rd = engine2.redownload_one(j2["id"], sync=True)

            self.assertTrue(res_rd["ok"], res_rd)
            j2_after = self.bstore.get_job(j2["id"])
            self.assertEqual(j2_after["status"], "done")
            self.assertEqual(len(browser_fail.sent_requests), 1)
            self.assertTrue(Path(j2_after["file_path"]).is_file())
            self.assertEqual(Path(j2_after["file_path"]).parent, self.save_dir / "Anh")
        finally:
            engine2.shutdown()

    def test_resume_missing_downloads_only_downloads_missing_or_failed_without_resending(self):
        anh_dir = muse_network.ensure_media_subdir(self.save_dir, "image")
        jobs = self.bstore.enqueue(["Ảnh một bị xóa", "Ảnh hai còn nguyên", "Ảnh ba lỗi tải"])

        # Ảnh 1: từng done nhưng bị xóa file trên đĩa
        p1 = anh_dir / "001_anh_mot_bi_xoa.png"
        p1.write_bytes(self.valid_png)
        self.bstore.mark_done(
            jobs[0]["id"],
            str(p1),
            file_sha256=muse_network.sha256_file(p1),
            worker_name="Đệ 1",
            source_url="https://cdn.muse.test/missing1.png",
        )
        p1.unlink()

        # Ảnh 2: done và file vẫn hợp lệ trên đĩa -> KHÔNG tải lại
        p2 = anh_dir / "002_anh_hai_con_nguyen.png"
        p2.write_bytes(self.valid_jpg)
        self.bstore.mark_done(
            jobs[1]["id"],
            str(p2),
            file_sha256=muse_network.sha256_file(p2),
            worker_name="Đệ 2",
            source_url="https://cdn.muse.test/intact2.jpg",
        )

        # Ảnh 3: download_failed có sẵn source_url -> tự tải tiếp khi mở lại app
        self.bstore.mark_download_failed(
            jobs[2]["id"],
            "Mất mạng lúc tải",
            attempts=3,
            source_url="https://cdn.muse.test/failed3.png",
            worker_name="Đệ 3",
        )

        fetched_urls: list[str] = []

        def fake_fetch_bytes(url: str, **_kwargs):
            fetched_urls.append(url)
            return self.valid_png, ".png"

        # Mở lại app với engine mới; không truyền browser_factory (chứng minh không gửi prompt)
        engine = BatchImageEngine(self.store, video_engine=None, data_dir=self.root, images=self.bstore)
        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", side_effect=fake_fetch_bytes), \
                 mock.patch.object(muse_image, "generate_image_batch", side_effect=AssertionError("Không được gửi lại prompt!")):
                summary = engine.resume_missing_downloads(background=False)

            self.assertEqual(summary["found"], 2)
            self.assertEqual(summary["done"], 2)
            self.assertEqual(summary["failed"], 0)
            self.assertEqual(
                fetched_urls,
                ["https://cdn.muse.test/missing1.png", "https://cdn.muse.test/failed3.png"],
            )
            self.assertNotIn("https://cdn.muse.test/intact2.jpg", fetched_urls)

            j1 = self.bstore.get_job(jobs[0]["id"])
            j2 = self.bstore.get_job(jobs[1]["id"])
            j3 = self.bstore.get_job(jobs[2]["id"])
            self.assertEqual(j1["status"], "done")
            self.assertTrue(Path(j1["file_path"]).is_file())
            self.assertEqual(Path(j1["file_path"]).parent, anh_dir)
            self.assertEqual(j2["file_path"], str(p2))
            self.assertEqual(j3["status"], "done")
            self.assertTrue(Path(j3["file_path"]).is_file())
            self.assertEqual(Path(j3["file_path"]).parent, anh_dir)
        finally:
            engine.shutdown()

    def test_extensionless_url_returning_jpeg_and_jpg_ext_saves_as_jpg(self):
        anh_dir = muse_network.ensure_media_subdir(self.save_dir, "image")
        extensionless_url = "https://cdn.muse.test/media/asset_98765?token=sig"
        job = self.bstore.enqueue(["Cảnh hoàng hôn không đuôi mở rộng"])[0]
        engine = BatchImageEngine(self.store, video_engine=None, data_dir=self.root, images=self.bstore)
        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", return_value=(self.valid_jpg, ".jpg")), \
                 mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                dl = engine._download_item(job, extensionless_url, browser=None)
                direct_dl = muse_image.download_image_src(
                    None,
                    "https://cdn.muse.test/media/asset_54321",
                    anh_dir,
                    2,
                    "Ảnh trực tiếp JPEG",
                    max_attempts=1,
                )

            self.assertTrue(dl["ok"], dl.get("error"))
            saved_path = Path(dl["path"])
            self.assertEqual(saved_path.suffix, ".jpg")
            self.assertNotEqual(saved_path.suffix, ".png")
            self.assertEqual(saved_path.parent, anh_dir)
            with Image.open(saved_path) as img:
                self.assertEqual(img.format, "JPEG")

            updated = self.bstore.get_job(job["id"])
            self.assertEqual(updated["status"], "done")
            self.assertEqual(Path(updated["file_path"]).suffix, ".jpg")

            self.assertTrue(direct_dl["ok"], direct_dl.get("error"))
            direct_path = Path(direct_dl["path"])
            self.assertEqual(direct_path.suffix, ".jpg")
            self.assertNotEqual(direct_path.suffix, ".png")
            with Image.open(direct_path) as img2:
                self.assertEqual(img2.format, "JPEG")
        finally:
            engine.shutdown()

    def test_redownload_one_falls_back_to_browser_and_chat_url_without_resending_prompt(self):
        b64_png = base64.b64encode(self.valid_png).decode("ascii")
        b64_jpg = base64.b64encode(self.valid_jpg).decode("ascii")

        # Trường hợp 1: source_url là blob: còn sống trong phiên trình duyệt -> đọc trực tiếp qua browser, KHÔNG gửi lại prompt
        job_live_blob = self.bstore.enqueue(["Ảnh blob còn sống"])[0]
        self.bstore.mark_download_failed(
            job_live_blob["id"],
            "Không tải trực tiếp được blob:",
            attempts=1,
            source_url="blob:https://muse.ai/live-blob-1",
            worker_name="Đệ 1",
            chat_url="",
        )
        browser_live = _FakeSideChatBrowser(
            self.root / "dl_blob_live",
            fetch_handler=lambda src: (
                {"ok": True, "data": b64_png, "type": "image/png"}
                if src == "blob:https://muse.ai/live-blob-1"
                else {"ok": False, "error": f"unexpected {src}"}
            ),
        )
        engine_live = BatchImageEngine(
            self.store,
            video_engine=None,
            data_dir=self.root,
            images=self.bstore,
            browser_factory=lambda _acc: browser_live,
        )
        try:
            with mock.patch.object(
                muse_image,
                "generate_image_batch",
                side_effect=AssertionError("Không được gửi lại prompt khi tải lại!"),
            ), mock.patch.object(muse_image.time, "sleep", lambda _s: None), \
               mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                res_live = engine_live.redownload_one(job_live_blob["id"], sync=True)

            self.assertTrue(res_live["ok"], res_live)
            after_live = self.bstore.get_job(job_live_blob["id"])
            self.assertEqual(after_live["status"], "done")
            self.assertTrue(Path(after_live["file_path"]).is_file())
            self.assertEqual(browser_live.sent_requests, [])
        finally:
            engine_live.shutdown()

        # Trường hợp 2: source_url là blob: đã hết hạn nhưng có chat_url -> mở chat_url chỉ đọc, tìm ảnh khớp ordinal, KHÔNG gửi lại prompt
        job_expired_blob = self.bstore.enqueue(["Ảnh blob hết hạn có chat_url"])[0]
        ord_exp = int(job_expired_blob["ordinal"])
        chat_url_exp = "https://muse.ai/thread/blob-expired-fallback-2"
        fresh_url_exp = "https://cdn.muse.test/recovered-from-chat-2.jpg"
        self.bstore.mark_download_failed(
            job_expired_blob["id"],
            "Blob đã hết hạn sau khi tải lại trang",
            attempts=1,
            source_url="blob:https://muse.ai/expired-blob-2",
            worker_name="",
            chat_url=chat_url_exp,
        )
        browser_exp = _FakeSideChatBrowser(
            self.root / "dl_blob_exp",
            chat_url="https://muse.ai/thread/other",
            labeled_responses=[
                {
                    "found": True,
                    "images": [
                        {
                            "src": fresh_url_exp,
                            "w": 512,
                            "h": 512,
                            "done": True,
                            "label": f"Đệ 3: Ảnh số {ord_exp}",
                            "context": f"Đệ 3 đã tạo Ảnh số {ord_exp}",
                        }
                    ],
                    "videos": 0,
                    "tail": f"Hoàn tất Ảnh số {ord_exp}",
                }
            ],
            fetch_handler=lambda src: (
                {"ok": True, "data": b64_jpg, "type": "image/jpeg"}
                if src == fresh_url_exp
                else {"ok": False, "error": "blob expired"}
            ),
        )
        engine_exp = BatchImageEngine(
            self.store,
            video_engine=None,
            data_dir=self.root,
            images=self.bstore,
            browser_factory=lambda _acc: browser_exp,
        )
        try:
            with mock.patch.object(
                muse_image,
                "generate_image_batch",
                side_effect=AssertionError("Không được gửi lại prompt khi tải lại!"),
            ), mock.patch.object(muse_image.time, "sleep", lambda _s: None), \
               mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                res_exp = engine_exp.redownload_one(job_expired_blob["id"], sync=True)

            self.assertTrue(res_exp["ok"], res_exp)
            after_exp = self.bstore.get_job(job_expired_blob["id"])
            self.assertEqual(after_exp["status"], "done")
            self.assertEqual(after_exp["source_url"], fresh_url_exp)
            self.assertEqual(after_exp["worker_name"], "Đệ 3")
            self.assertEqual(Path(after_exp["file_path"]).suffix, ".jpg")
            self.assertEqual(browser_exp.driver.visited, [chat_url_exp])
            self.assertEqual(browser_exp.sent_requests, [])
        finally:
            engine_exp.shutdown()

        # Trường hợp 3: source_url rỗng nhưng có chat_url -> mở chat_url chỉ đọc tìm lại ảnh, KHÔNG gửi lại prompt
        job_chat_only = self.bstore.enqueue(["Ảnh chỉ có chat_url"])[0]
        ord_chat = int(job_chat_only["ordinal"])
        chat_url_only = "https://muse.ai/thread/empty-src-chat-3"
        fresh_url_chat = "https://cdn.muse.test/recovered-chat-only-3.png"
        self.bstore.mark_download_failed(
            job_chat_only["id"],
            "Chưa lưu được link nguồn trực tiếp",
            attempts=1,
            source_url="",
            worker_name="",
            chat_url=chat_url_only,
        )
        browser_chat = _FakeSideChatBrowser(
            self.root / "dl_chat_only",
            chat_url="https://muse.ai/thread/initial",
            labeled_responses=[
                {
                    "found": True,
                    "images": [
                        {
                            "src": fresh_url_chat,
                            "w": 512,
                            "h": 512,
                            "done": True,
                            "label": f"Đệ 4: Ảnh số {ord_chat}",
                            "context": f"Đệ 4 hoàn tất Ảnh số {ord_chat}",
                        }
                    ],
                    "videos": 0,
                    "tail": f"Đã xong Ảnh số {ord_chat}",
                }
            ],
            fetch_handler=lambda src: (
                {"ok": True, "data": b64_png, "type": "image/png"}
                if src == fresh_url_chat
                else {"ok": False, "error": "unexpected url"}
            ),
        )
        engine_chat = BatchImageEngine(
            self.store,
            video_engine=None,
            data_dir=self.root,
            images=self.bstore,
            browser_factory=lambda _acc: browser_chat,
        )
        try:
            with mock.patch.object(
                muse_image,
                "generate_image_batch",
                side_effect=AssertionError("Không được gửi lại prompt khi tải lại!"),
            ), mock.patch.object(muse_image.time, "sleep", lambda _s: None), \
               mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                res_chat = engine_chat.redownload_one(job_chat_only["id"], sync=True)

            self.assertTrue(res_chat["ok"], res_chat)
            after_chat = self.bstore.get_job(job_chat_only["id"])
            self.assertEqual(after_chat["status"], "done")
            self.assertEqual(after_chat["source_url"], fresh_url_chat)
            self.assertEqual(after_chat["worker_name"], "Đệ 4")
            self.assertTrue(Path(after_chat["file_path"]).is_file())
            self.assertEqual(browser_chat.driver.visited, [chat_url_only])
            self.assertEqual(browser_chat.sent_requests, [])
        finally:
            engine_chat.shutdown()


class WaveBatchingUncertaintyAndIsolationTests(unittest.TestCase):
    """4. Chia đợt 2-2-1 qua open_side_chat, bảo vệ send-uncertainty & cách ly video_engine."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.save_dir = self.root / "save"
        self.store = Store(self.root / "studio.sqlite3")
        self.store.add_account("wave@tuan89.site", "", 100)
        self.bstore = BatchImageStore(self.store)
        self.bstore.save_settings({"save_dir": str(self.save_dir), "agent_count": 2, "aspect": "16:9"})
        self.bstore.save_settings({"provider": "muse"})  # các test này kiểm thử đường Muse Network

    def tearDown(self):
        self.tmp.cleanup()

    def test_five_prompts_with_n2_runs_waves_2_2_1_sequentially_via_open_side_chat(self):
        prompts = [f"Cảnh ảnh {i}" for i in range(1, 6)]
        self.bstore.enqueue(prompts, agent_count=2)

        wave_sizes: list[int] = []
        wave_ordinals: list[list[int]] = []
        open_side_chat_count = {"n": 0}
        png_url = make_png_data_url((80, 160, 240))

        def make_browser(_acc):
            class _WaveBrowser(_FakeSideChatBrowser):
                def open_side_chat(self_b) -> bool:
                    open_side_chat_count["n"] += 1
                    return super().open_side_chat()

                def type_and_send(self_b, _box, request, _full, _marker, _images, before_submit, _enter):
                    # Phân tích số dòng prompt trong đợt vừa gửi
                    numbered = [
                        int(line.split(".", 1)[0])
                        for line in request.splitlines()
                        if line[:1].isdigit() and ". " in line
                    ]
                    wave_sizes.append(len(numbered))
                    wave_ordinals.append(numbered)
                    self_b.driver.labeled_responses = [
                        {
                            "found": True,
                            "images": [
                                {
                                    "src": png_url,
                                    "w": 512,
                                    "h": 512,
                                    "done": True,
                                    "label": f"Đệ {(pos % 2) + 1}: Ảnh số {ord_no}",
                                    "context": f"Đệ {(pos % 2) + 1} hoàn thành Ảnh số {ord_no}",
                                }
                                for pos, ord_no in enumerate(numbered)
                            ],
                            "videos": 0,
                            "tail": "Hoàn tất đợt",
                        }
                    ]
                    self_b.driver._poll_index = 0
                    if callable(before_submit):
                        before_submit()

            return _WaveBrowser(
                self.root / "dl_wave",
                labeled_responses=[{"found": False, "images": [], "videos": 0, "tail": ""}],
            )

        engine = BatchImageEngine(
            self.store,
            video_engine=None,
            data_dir=self.root,
            images=self.bstore,
            browser_factory=make_browser,
        )
        try:
            with mock.patch.object(muse_image.time, "sleep", lambda _s: None):
                engine.start(agent_count=2)
                self.assertTrue(_wait_until(lambda: not engine.snapshot()["running"]))

            self.assertEqual(wave_sizes, [2, 2, 1])
            self.assertEqual(wave_ordinals, [[1, 2], [3, 4], [5]])
            self.assertEqual(open_side_chat_count["n"], 3)
            all_jobs = self.bstore.list_jobs()
            self.assertEqual([j["status"] for j in all_jobs], ["done"] * 5)
        finally:
            engine.shutdown()

    def test_exception_after_before_submit_marks_uncertain_needs_review_and_retry_failed_skips(self):
        jobs = self.bstore.enqueue(["Prompt một", "Prompt hai"], agent_count=2)
        send_count = {"n": 0}

        def crash_after_before_submit(_request, before_submit):
            send_count["n"] += 1
            if callable(before_submit):
                before_submit()
            raise RuntimeError("Đứt kết nối trình duyệt ngay sau khi nhấn Enter")

        browser = _FakeSideChatBrowser(
            self.root / "dl_uncertain",
            labeled_responses=[{"found": False, "images": [], "videos": 0, "tail": ""}],
            on_send=crash_after_before_submit,
        )
        engine = BatchImageEngine(
            self.store,
            video_engine=None,
            data_dir=self.root,
            images=self.bstore,
            browser_factory=lambda _acc: browser,
        )
        try:
            engine.start(agent_count=2)
            self.assertTrue(_wait_until(lambda: not engine.snapshot()["running"]))

            self.assertEqual(send_count["n"], 1)
            for job in jobs:
                row = self.bstore.get_job(job["id"])
                self.assertEqual(row["send_state"], "uncertain")
                self.assertEqual(row["status"], "needs_review")

            # Không bao giờ tự nhận lại vào wave mới
            self.assertEqual(self.bstore.claim_wave(2), [])

            # retry_failed() phải bỏ qua các tác vụ uncertain
            retry_res = self.bstore.retry_failed()
            self.assertEqual(retry_res["requeued_prompts"], 0)
            self.assertEqual(retry_res["skipped_uncertain"], 2)
            for job in jobs:
                row = self.bstore.get_job(job["id"])
                self.assertEqual(row["send_state"], "uncertain")
                self.assertEqual(row["status"], "needs_review")

            # regenerate_job không có xác nhận phải chặn lỗi
            with self.assertRaises(ValueError):
                self.bstore.regenerate_job(jobs[0]["id"], confirmed=False)
        finally:
            engine.shutdown()

    def test_exception_inside_batch_image_engine_never_changes_video_engine_enabled(self):
        class _FakeVideoEngine:
            def __init__(self):
                self.enabled = True

        video_engine = _FakeVideoEngine()
        self.bstore.enqueue(["Prompt gây lỗi trong batch image"])

        def exploding_factory(_acc):
            raise RuntimeError("Lỗi bất ngờ bên tạo ảnh")

        engine = BatchImageEngine(
            self.store,
            video_engine=video_engine,
            data_dir=self.root,
            images=self.bstore,
            browser_factory=exploding_factory,
        )
        try:
            engine.start(agent_count=2)
            self.assertTrue(_wait_until(lambda: not engine.snapshot()["running"]))
            self.assertTrue(video_engine.enabled)
        finally:
            engine.shutdown()
        self.assertTrue(video_engine.enabled)

    def test_claim_wave_keeps_incompatible_aspect_and_ref_images_in_separate_waves(self):
        j1 = self.bstore.enqueue(["Prompt 16:9 không ref A"], aspect="16:9", ref_images=[])[0]
        j2 = self.bstore.enqueue(["Prompt 9:16 không ref A"], aspect="9:16", ref_images=[])[0]
        j3 = self.bstore.enqueue(["Prompt 16:9 có ref A"], aspect="16:9", ref_images=["ref_a.png"])[0]
        j4 = self.bstore.enqueue(["Prompt 16:9 không ref B"], aspect="16:9", ref_images=[])[0]
        j5 = self.bstore.enqueue(["Prompt 9:16 không ref B"], aspect="9:16", ref_images=[])[0]
        j6 = self.bstore.enqueue(["Prompt 16:9 có ref B"], aspect="16:9", ref_images=["ref_b.png"])[0]

        wave1 = self.bstore.claim_wave(10)
        self.assertEqual([j["id"] for j in wave1], [j1["id"], j4["id"]])
        self.assertTrue(all(j["aspect"] == "16:9" and j["ref_images"] == [] for j in wave1))

        wave2 = self.bstore.claim_wave(10)
        self.assertEqual([j["id"] for j in wave2], [j2["id"], j5["id"]])
        self.assertTrue(all(j["aspect"] == "9:16" and j["ref_images"] == [] for j in wave2))

        wave3 = self.bstore.claim_wave(10)
        self.assertEqual([j["id"] for j in wave3], [j3["id"]])
        self.assertEqual(wave3[0]["ref_images"], ["ref_a.png"])

        wave4 = self.bstore.claim_wave(10)
        self.assertEqual([j["id"] for j in wave4], [j6["id"]])
        self.assertEqual(wave4[0]["ref_images"], ["ref_b.png"])

        self.assertEqual(self.bstore.claim_wave(10), [])


class BatchImagesHTTPAndQtTests(unittest.TestCase):
    """5. Kiểm thử HTTP API (AppServer) và giao diện Qt offscreen (`BatchImagesPage` trong `MainWindow`)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name).resolve()
        self.save_dir = self.root / "outputs"
        self.save_dir.mkdir(parents=True, exist_ok=True)
        self.store = Store(self.root / "studio.sqlite3")
        self.store.save_setting("output_folder", str(self.save_dir))
        self.store.add_account("api@tuan89.site", "", 100)

        from app import AppServer
        from runner.engine import Engine

        self.engine = Engine(self.store, self.root)
        self.server = AppServer(0, self.store, self.engine)
        self._server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._server_thread.start()

    def tearDown(self):
        stop_ev = getattr(self.server, "_stop", None)
        if stop_ev is not None:
            stop_ev.set()
        self.server.shutdown()
        for attr, method in (
            ("batch_images", "shutdown"),
            ("batch_image_engine", "shutdown"),
            ("muse_video_network", "shutdown"),
            ("automation", "shutdown"),
            ("veo", "stop"),
            ("autorun", "stop"),
            ("voice", "stop"),
        ):
            svc = getattr(self.server, attr, None)
            if svc is not None and hasattr(svc, method):
                getattr(svc, method)()
        self.engine.shutdown()
        self.engine.close_browsers()
        self.server.server_close()
        self.tmp.cleanup()

    def _call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"Origin": self.server.origin, "X-Runner-Key": self.server.secret}
        raw_body = None
        if body is not None:
            raw_body = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw_body, headers=headers)
        resp = conn.getresponse()
        payload = resp.read()
        status = resp.status
        conn.close()
        parsed = json.loads(payload.decode("utf-8")) if payload else {}
        return status, parsed

    def test_http_api_roundtrip_state_settings_enqueue_delete_open_folder(self):
        import app as app_mod

        # GET /api/batch-images/state
        status, state = self._call("GET", "/api/batch-images/state")
        self.assertEqual(status, 200, state)
        self.assertIn("settings", state)
        self.assertIn("jobs", state)

        # POST /api/batch-images/settings
        status, saved = self._call(
            "POST",
            "/api/batch-images/settings",
            {"agent_count": 6, "aspect": "9:16", "save_dir": str(self.save_dir)},
        )
        self.assertEqual(status, 200, saved)
        status, state_after = self._call("GET", "/api/batch-images/state")
        self.assertEqual(status, 200)
        self.assertEqual(state_after["settings"]["agent_count"], 6)
        self.assertEqual(state_after["settings"]["aspect"], "9:16")

        # POST /api/batch-images/enqueue
        status, enqueued = self._call(
            "POST",
            "/api/batch-images/enqueue",
            {"prompts": ["Con mèo cam", "Chú chó trắng"], "agent_count": 6, "aspect": "9:16"},
        )
        self.assertEqual(status, 200, enqueued)
        status, state_q = self._call("GET", "/api/batch-images/state")
        self.assertEqual(status, 200)
        self.assertEqual(len(state_q["jobs"]), 2)
        first_id = state_q["jobs"][0]["id"]

        # POST /api/batch-images/delete
        status, deleted = self._call("POST", "/api/batch-images/delete", {"ids": [first_id]})
        self.assertEqual(status, 200, deleted)
        status, state_del = self._call("GET", "/api/batch-images/state")
        self.assertEqual(status, 200)
        self.assertEqual(len(state_del["jobs"]), 1)

        # POST /api/batch-images/open-folder (tự tạo thư mục Anh/)
        anh_dir = self.save_dir / "Anh"
        self.assertFalse(anh_dir.exists())
        with mock.patch.object(app_mod, "open_folder", return_value=True):
            status, opened = self._call("POST", "/api/batch-images/open-folder", {})
        self.assertEqual(status, 200, opened)
        self.assertTrue(anh_dir.is_dir())

    def test_authz_required_permission_for_batch_images_routes(self):
        self.assertEqual(authz.required_permission("POST", "/api/batch-images/start"), "create_jobs")
        self.assertEqual(authz.required_permission("POST", "/api/batch-images/enqueue"), "create_jobs")
        self.assertEqual(authz.required_permission("POST", "/api/batch-images/settings"), "create_jobs")
        self.assertEqual(authz.required_permission("POST", "/api/batch-images/redownload"), "create_jobs")
        self.assertIsNone(authz.required_permission("POST", "/api/batch-images/open-folder"))
        self.assertIsNone(authz.required_permission("GET", "/api/batch-images/state"))

    @unittest.skipUnless(HAS_QT, "chưa cài PySide6")
    def test_qt_batch_images_page_inside_main_window(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import Qt, QThreadPool
        from PySide6.QtWidgets import QApplication

        from hanaqt.api import ApiClient
        from hanaqt.app import MainWindow
        from hanaqt.pages.batch_images import BatchImagesPage, PREF_AGENTS_KEY
        from hanaqt.settings_store import prefs

        qapp = QApplication.instance() or QApplication([])
        prev_agents_pref = prefs.get(PREF_AGENTS_KEY, 5)
        window = None
        try:
            client = ApiClient(self.server.origin)
            client.state()
            window = MainWindow(client, "HANA MEDIA test")
            window.resize(1400, 900)
            window.show_page("batch_images")
            qapp.processEvents()

            page = window.pages["batch_images"]
            self.assertIsInstance(page, BatchImagesPage)

            # Xác minh 4 mục ngang
            self.assertEqual(page.splitter.orientation(), Qt.Horizontal)
            self.assertEqual(page.splitter.count(), 4)
            self.assertIsNotNone(page.section_input)
            self.assertIsNotNone(page.section_settings)
            self.assertIsNotNone(page.section_queue)
            self.assertIsNotNone(page.section_results)

            # Xác minh nút "Mở thư mục ảnh"
            self.assertEqual(page.open_folder_btn.text().strip(), "Mở thư mục ảnh")
            self.assertEqual(page.result_open_btn.text().strip(), "Mở thư mục ảnh")

            # Đổi agent_spin -> lưu N vào prefs & backend /api/batch-images/settings
            new_n = 7 if page.agent_spin.value() != 7 else 8
            # Chờ settings đầu tiên từ server nạp xong; nếu không, snapshot cũ (5) có thể ghi đè giá trị vừa đổi.
            self.assertTrue(_wait_until(lambda: (qapp.processEvents() or True) and page._settings_loaded, timeout=5.0))
            page.agent_spin.setValue(new_n)
            self.assertTrue(
                _wait_until(
                    lambda: (
                        qapp.processEvents() or True
                    )
                    and self._call("GET", "/api/batch-images/state")[1].get("settings", {}).get("agent_count") == new_n,
                    timeout=5.0,
                )
            )
            self.assertEqual(int(prefs.get(PREF_AGENTS_KEY, 0)), new_n)
        finally:
            prefs.set(PREF_AGENTS_KEY, prev_agents_pref)
            if window is not None:
                window.timer.stop()
                window.feature_timer.stop()
                window._event_debounce.stop()
                if hasattr(window, "events"):
                    window.events.stop()
                bi_page = window.pages.get("batch_images")
                if bi_page is not None:
                    bi_page.on_hide()
                window.hide()
                window.deleteLater()
            qapp.processEvents()
            QThreadPool.globalInstance().waitForDone(3000)
            qapp.processEvents()


if __name__ == "__main__":
    unittest.main()
