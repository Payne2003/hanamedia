"""Kiểm thử toàn diện tính năng Tạo video hàng loạt qua Muse Network (1..50 đệ, Đoạn chat chính).

Bao phủ:
1. Mẫu prompt Muse Network tạo video chuẩn tiếng Việt (giữ nguyên prompt từng dòng).
2. Thời lượng 30 giây CHỈ dành riêng cho Muse Network (`video_tools.DURATIONS` giữ tối đa 10s,
   `valid_duration`, `store.video_options`, `video_tools.request_spec`).
3. Phân biệt hạn mức đệ (`subagent_quota`: tài khoản chính giữ nguyên `ready`, KHÔNG `limited`)
   với hạn mức tài khoản chính (`main_quota`: tài khoản chính bị `limited` và tự động chuyển
   các cảnh chưa xong sang tài khoản khả dụng khác qua `failover_to_other_account`).
4. Tự động tải vào `<save_dir>/Video/` (tách biệt hoàn toàn với `Anh/`), đánh số `001_`, `002_`,
   không ghi đè, không tải trùng, cổng xác minh MP4 thật tạo bởi FFmpeg `lavfi` (`ftyp`+`moov`+`mdat`),
   retry tối đa 3 lần KHÔNG gửi lại prompt, `redownload_job(id, sync=True)`, và `resume_missing_downloads(background=False)`.
5. Cảnh thiếu/mơ hồ số thứ tự (`needs_review` / "cần kiểm tra"), bảo vệ lỗi sau `before_submit()`
   (`send_state="uncertain"`, `status="needs_review"`, không tự gửi lại), và chạy tuần tự theo đợt
   (4 cảnh với `agent_count=2` chạy đợt 1–2 xong mới chạy đợt 3–4; `job_ids` được giới hạn tối đa `N`).
6. Vòng khép kín HTTP API (`AppServer`) và giao diện Qt offscreen (`StudioPage`).
"""
from __future__ import annotations

from contextlib import nullcontext
import http.client
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid

from runner import authz, muse_network, store as store_mod, video_tools
from runner.engine import Engine
from runner.muse import MuseFailure
from runner.muse_video_network import JS_RESULT_VIDEOS_LABELED, MuseVideoNetworkRunner
from runner.store import Store

HAS_QT = importlib.util.find_spec("PySide6") is not None


def make_valid_mp4(path: Path, *, color: str = "navy", seconds: float = 0.6) -> Path:
    """Sinh file MP4 thật có đầy đủ `ftyp` + `moov` + `mdat` bằng FFmpeg `lavfi`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    proc = video_tools.run(
        [
            video_tools.ffmpeg(),
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=320x180:d={seconds}:r=12",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path),
        ],
        timeout=60,
    )
    if proc.returncode != 0 or not path.is_file():
        raise RuntimeError(f"Không tạo được MP4 giả lập bằng FFmpeg: {proc.stderr}")
    return path


def _wait_until(predicate, timeout: float = 8.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class _FakeMainChatDriver:
    """Driver giả lập Đoạn chat chính của Muse trả phản hồi DOM theo từng lượt poll."""

    engine_id = "playwright"

    def __init__(self, polls: list[dict], current_url: str = "https://muse.ai/chat/main-net-1"):
        self.polls = list(polls)
        self.current_url = current_url
        self._poll_idx = 0
        self.visited: list[str] = []

    def get(self, url: str) -> None:
        self.visited.append(url)
        self.current_url = url

    def execute_script(self, script, *_args):
        if script is JS_RESULT_VIDEOS_LABELED:
            if not self.polls:
                return {"found": True, "videos": [], "tail": "", "working": False, "quotaText": "", "alerts": ""}
            idx = min(self._poll_idx, len(self.polls) - 1)
            self._poll_idx += 1
            return self.polls[idx]
        return {}

    def get_cookies(self):
        return []


class _FakeMainChatBrowser:
    """Giả lập `MuseBrowser` chạy Đoạn chat chính (`side_chat=False`) cho MuseVideoNetworkRunner."""

    def __init__(
        self,
        polls: list[dict] | None = None,
        *,
        on_send=None,
        chat_url: str = "https://muse.ai/chat/main-net-1",
    ):
        self.driver = _FakeMainChatDriver(polls or [], current_url=chat_url)
        self._on_send = on_send
        self.side_chat = False
        self.new_chat_calls = 0
        self.sent_prompts: list[str] = []
        self.downloads = None

    def set_download_directory(self, folder: Path) -> None:
        self.downloads = Path(folder)

    def clear_download_directory(self) -> None:
        return None

    def new_chat(self) -> None:
        self.new_chat_calls += 1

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

    def exclusive(self):
        return nullcontext()

    def type_and_send(self, _box, request, _full, _marker, _images, before_submit, _automatic):
        self.sent_prompts.append(request)
        if callable(self._on_send):
            return self._on_send(self, request, before_submit)
        if callable(before_submit):
            before_submit()
        return None


class MuseNetworkVideoPromptAndDurationTests(unittest.TestCase):
    """1 & 2. Mẫu prompt video Muse Network và quy tắc 30 giây CHỈ cho Muse Network."""

    def test_exact_video_batch_prompt_template_and_numbered_prompts(self):
        prompt = muse_network.build_video_batch_prompt(
            [(1, "Tiger running"), (2, "Eagle flying")],
            agent_count=4,
            duration_s=30,
            aspect="16:9",
        )
        expected_header = (
            "Bạn có 4 đệ trong Muse Network. Giao cả 4 đệ tạo video CÙNG MỘT LÚC, "
            "mỗi video 30 giây, tỉ lệ 16:9. Mỗi dòng là 1 video, giữ nguyên prompt. "
            "Trả video ghi rõ Cảnh số mấy. Đệ hết lượt thì chuyển cho đệ khác, không làm lại cảnh đã xong."
        )
        self.assertIn(expected_header, prompt)
        lines = prompt.splitlines()
        self.assertIn("1. Tiger running", lines)
        self.assertIn("2. Eagle flying", lines)

    def test_thirty_second_duration_only_allowed_for_muse_network(self):
        # 1. video_tools.DURATIONS giữ tối đa 10 giây
        self.assertNotIn(30, video_tools.DURATIONS)
        self.assertLessEqual(max(video_tools.DURATIONS), 10)

        # 2. video_tools.valid_duration
        with self.assertRaises(ValueError):
            video_tools.valid_duration(30, muse_network=False)
        self.assertEqual(video_tools.valid_duration(30, muse_network=True), 30)
        self.assertEqual(video_tools.valid_duration(10, muse_network=False), 10)

        # 3. store.video_options
        with self.assertRaises(ValueError):
            store_mod.video_options({"duration": 30})
        opts_net = store_mod.video_options({"duration": 30}, muse_network=True)
        self.assertEqual(opts_net["duration"], 30)

        # 4. video_tools.request_spec
        spec_net = video_tools.request_spec("16:9", 30, muse_network=True)
        self.assertIn("30 giây", spec_net)
        spec_normal = video_tools.request_spec("16:9", 30, muse_network=False)
        self.assertNotIn("30 giây", spec_normal)
        self.assertNotIn("30", spec_normal)

    def test_valid_duration_float_edge_cases_for_muse_network(self):
        with self.assertRaises(ValueError):
            video_tools.valid_duration(7.0, muse_network=True)
        res = video_tools.valid_duration(30.0, muse_network=True)
        self.assertEqual(res, 30)
        self.assertIs(type(res), int)


class QuotaClassificationAndFailoverTests(unittest.TestCase):
    """3. Phân biệt hạn mức đệ (`subagent_quota`) vs tài khoản chính (`main_quota`) & failover."""

    @classmethod
    def setUpClass(cls):
        cls.media_dir = Path(tempfile.mkdtemp(prefix="hana-vid-quota-")).resolve()
        cls.mp4_a = make_valid_mp4(cls.media_dir / "scene_a.mp4", color="navy")
        cls.mp4_b = make_valid_mp4(cls.media_dir / "scene_b.mp4", color="darkgreen")
        cls.mp4_a_bytes = cls.mp4_a.read_bytes()
        cls.mp4_b_bytes = cls.mp4_b.read_bytes()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.media_dir, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name).resolve()
        self.save_dir = self.root / "save"
        self.save_dir.mkdir(parents=True, exist_ok=True)
        self.store = Store(self.root / "studio.sqlite3")
        self.store.save_setting("output_folder", str(self.save_dir))
        self.store.add_account("acc1@tuan89.site", "", 100)
        self.store.add_account("acc2@tuan89.site", "", 100)
        accounts = self.store.snapshot()["accounts"]
        self.acc1_id = accounts[0]["id"]
        self.acc2_id = accounts[1]["id"]
        # Đặt sẵn state='ready' cho cả hai tài khoản
        self.store.set_account(self.acc1_id, "ready", "")
        self.store.set_account(self.acc2_id, "ready", "")

    def tearDown(self):
        self.tmp.cleanup()

    def _account(self, acc_id: str) -> dict:
        return next(a for a in self.store.snapshot()["accounts"] if a["id"] == acc_id)

    def _job(self, job_id: str) -> dict:
        return next(j for j in self.store.snapshot()["jobs"] if j["id"] == job_id)

    def test_classify_network_quota_text_subagent_vs_main(self):
        self.assertEqual(
            muse_network.classify_network_quota_text("Đệ 2 đã hết lượt, đang chuyển cho đệ khác"),
            "subagent_quota",
        )
        self.assertEqual(
            muse_network.classify_network_quota_text("Tài khoản chính đã hết lượt hôm nay"),
            "main_quota",
        )

    def test_classify_network_quota_text_newest_first_prefers_main_quota(self):
        combined = "Đệ 1 hết lượt, chuyển đệ khác.\nBạn đã đạt giới hạn tạo video hôm nay."
        self.assertEqual(
            muse_network.classify_network_quota_text(combined),
            "main_quota",
        )
        # Thông báo chỉ riêng đệ hết lượt vẫn phân loại đúng subagent_quota
        self.assertEqual(
            muse_network.classify_network_quota_text("Đệ 1 hết lượt, chuyển đệ khác."),
            "subagent_quota",
        )

    def test_subagent_quota_keeps_main_account_ready_not_limited(self):
        self.store.enqueue(["Tiger running", "Eagle flying"], 1, uuid.uuid4().hex)
        jobs = sorted(self.store.snapshot()["jobs"], key=lambda j: j["ordinal"])

        polls = [
            {
                "found": True,
                "videos": [],
                "tail": "Đệ 2 đã hết lượt, đang chuyển cho đệ khác",
                "working": True,
                "quotaText": "",
                "alerts": "",
            },
            {
                "found": True,
                "videos": [
                    {
                        "index": 0,
                        "key": "vid1",
                        "src": "https://cdn.muse.test/sub_1.mp4",
                        "videoSrc": "https://cdn.muse.test/sub_1.mp4",
                        "fiberUrls": [],
                        "domUrls": [],
                        "ready": True,
                        "label": "scene_001.mp4",
                        "context": "Đệ 1 | Cảnh số 1",
                    },
                    {
                        "index": 1,
                        "key": "vid2",
                        "src": "https://cdn.muse.test/sub_2.mp4",
                        "videoSrc": "https://cdn.muse.test/sub_2.mp4",
                        "fiberUrls": [],
                        "domUrls": [],
                        "ready": True,
                        "label": "scene_002.mp4",
                        "context": "Đệ 3 | Cảnh số 2",
                    },
                ],
                "tail": "Đệ 2 đã hết lượt, đang chuyển cho đệ khác. Đệ 1 và Đệ 3 đã hoàn tất.",
                "working": False,
                "quotaText": "",
                "alerts": "",
            },
        ]
        browser = _FakeMainChatBrowser(polls)
        runner = MuseVideoNetworkRunner(self.store, engine=None, data_dir=self.root, browser_factory=lambda _a: browser)
        runner.POLL_INTERVAL_SECONDS = 0.01

        def fake_fetch(url: str, **_kwargs):
            return (self.mp4_a_bytes, ".mp4") if "sub_1" in url else (self.mp4_b_bytes, ".mp4")

        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", side_effect=fake_fetch):
                outcome = runner._run_wave(jobs, agent_count=3, duration=30, aspect="16:9")

            self.assertEqual(outcome["status"], "done")
            self.assertEqual(len(outcome["done"]), 2)
            # Tài khoản chính TUYỆT ĐỐI KHÔNG bị đánh dấu limited — vẫn là ready!
            acc1 = self._account(outcome["account_id"])
            self.assertEqual(acc1["state"], "ready")
            self.assertNotEqual(acc1["state"], "limited")
            self.assertEqual(runner.snapshot()["subagent_quota_events"], 1)
        finally:
            runner.shutdown()

    def test_main_account_quota_marks_limited_and_failovers_remaining_scenes_to_second_account(self):
        self.store.enqueue(["Scene one", "Scene two"], 1, uuid.uuid4().hex)
        jobs = sorted(self.store.snapshot()["jobs"], key=lambda j: j["ordinal"])

        # Cảnh 1 xong trên tài khoản 1, ngay sau đó tài khoản chính báo hết lượt -> Cảnh 2 tự chuyển sang tài khoản 2!
        polls_acc1 = [
            {
                "found": True,
                "videos": [
                    {
                        "index": 0,
                        "key": "vid1",
                        "src": "https://cdn.muse.test/main_1.mp4",
                        "videoSrc": "https://cdn.muse.test/main_1.mp4",
                        "fiberUrls": [],
                        "domUrls": [],
                        "ready": True,
                        "label": "scene_001.mp4",
                        "context": "Đệ 1 | Cảnh số 1",
                    }
                ],
                "tail": "Tài khoản chính đã hết lượt hôm nay",
                "working": False,
                "quotaText": "",
                "alerts": "",
            }
        ]
        browser = _FakeMainChatBrowser(polls_acc1)
        runner = MuseVideoNetworkRunner(self.store, engine=None, data_dir=self.root, browser_factory=lambda _a: browser)
        runner.POLL_INTERVAL_SECONDS = 0.01

        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", return_value=(self.mp4_a_bytes, ".mp4")), \
                 mock.patch.object(self.store, "failover_to_other_account", wraps=self.store.failover_to_other_account) as spy_failover:
                outcome = runner._run_wave(jobs, agent_count=2, duration=30, aspect="16:9")

            self.assertEqual(outcome["status"], "main_quota")
            failed_acc_id = outcome["account_id"]
            other_acc_id = self.acc2_id if failed_acc_id == self.acc1_id else self.acc1_id

            # Tài khoản chính bị đánh dấu limited
            self.assertEqual(self._account(failed_acc_id)["state"], "limited")
            self.assertEqual(self._account(other_acc_id)["state"], "ready")

            # Cảnh 1 đã hoàn tất; Cảnh 2 được gọi failover_to_other_account sang tài khoản thứ 2!
            self.assertEqual(self._job(jobs[0]["id"])["status"], "done")
            spy_failover.assert_called_once()
            self.assertEqual(spy_failover.call_args[0][0], jobs[1]["id"])
            self.assertEqual(outcome["failover_ids"], [jobs[1]["id"]])

            j2 = self._job(jobs[1]["id"])
            self.assertEqual(j2["status"], "waiting")
            self.assertEqual(j2["assigned_account_id"], other_acc_id)
        finally:
            runner.shutdown()


class VideoAutoDownloadRetryAndResumeTests(unittest.TestCase):
    """4. Tự động tải vào <save_dir>/Video/ (tách khỏi Anh/), cổng MP4 thật, retry 3 lần, redownload & resume."""

    @classmethod
    def setUpClass(cls):
        cls.media_dir = Path(tempfile.mkdtemp(prefix="hana-vid-dl-")).resolve()
        cls.mp4_1 = make_valid_mp4(cls.media_dir / "v1.mp4", color="blue")
        cls.mp4_2 = make_valid_mp4(cls.media_dir / "v2.mp4", color="red")
        cls.mp4_1_bytes = cls.mp4_1.read_bytes()
        cls.mp4_2_bytes = cls.mp4_2.read_bytes()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.media_dir, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name).resolve()
        self.save_dir = self.root / "ket_qua"
        self.store = Store(self.root / "studio.sqlite3")
        self.store.save_setting("output_folder", str(self.save_dir))
        self.store.add_account("dl@tuan89.site", "", 100)
        self.acc_id = self.store.snapshot()["accounts"][0]["id"]
        self.store.set_account(self.acc_id, "ready", "")

    def tearDown(self):
        self.tmp.cleanup()

    def _job(self, job_id: str) -> dict:
        return next(j for j in self.store.snapshot()["jobs"] if j["id"] == job_id)

    def test_video_subdir_separation_numbering_no_overwrite_and_no_duplicate(self):
        video_dir = muse_network.ensure_media_subdir(self.save_dir, "video")
        anh_dir = muse_network.ensure_media_subdir(self.save_dir, "image")
        self.assertTrue(video_dir.is_dir())
        self.assertEqual(video_dir, self.save_dir / "Video")
        self.assertNotEqual(video_dir, anh_dir)

        r1 = muse_network.download_with_retries(
            lambda _part: self.mp4_1_bytes,
            video_dir,
            number=1,
            prompt="Tiger running",
            ext=".mp4",
            kind="video",
            retry_delay=0.0,
        )
        r2 = muse_network.download_with_retries(
            lambda _part: self.mp4_2_bytes,
            video_dir,
            number=2,
            prompt="Eagle flying",
            ext=".mp4",
            kind="video",
            retry_delay=0.0,
        )
        self.assertTrue(r1["ok"] and r2["ok"])
        p1, p2 = Path(r1["path"]), Path(r2["path"])
        self.assertEqual(p1.parent, video_dir)
        self.assertTrue(p1.name.startswith("001_"))
        self.assertTrue(p2.name.startswith("002_"))
        self.assertEqual(list(anh_dir.iterdir()), [])  # Tuyệt đối không lẫn sang Anh/

        # Không ghi đè file đã có -> tạo hậu tố _2
        r1_second = muse_network.download_with_retries(
            lambda _part: self.mp4_2_bytes,
            video_dir,
            number=1,
            prompt="Tiger running",
            ext=".mp4",
            kind="video",
            retry_delay=0.0,
        )
        self.assertTrue(r1_second["ok"])
        p1_second = Path(r1_second["path"])
        self.assertNotEqual(p1_second, p1)
        self.assertTrue(p1_second.stem.endswith("_2"))
        self.assertEqual(p1.read_bytes(), self.mp4_1_bytes)
        self.assertEqual(p1_second.read_bytes(), self.mp4_2_bytes)

        # File đã xác minh tồn tại -> KHÔNG tải trùng
        fetch_calls = 0

        def _should_not_fetch(_part):
            nonlocal fetch_calls
            fetch_calls += 1
            return self.mp4_1_bytes

        r_dup = muse_network.download_with_retries(
            _should_not_fetch,
            video_dir,
            number=1,
            prompt="Tiger running",
            ext=".mp4",
            kind="video",
            retry_delay=0.0,
            existing_path=str(p1),
            existing_sha256=r1["sha256"],
        )
        self.assertTrue(r_dup["ok"])
        self.assertTrue(r_dup["skipped_duplicate"])
        self.assertEqual(r_dup["attempts"], 0)
        self.assertEqual(fetch_calls, 0)

    def test_openability_gate_rejects_corrupt_mp4_and_accepts_ffmpeg_mp4(self):
        video_dir = muse_network.ensure_media_subdir(self.save_dir, "video")

        # MP4 hỏng / rỗng / HTML giả mạo MUST NOT mark "done"
        for case, bad_bytes in (
            ("empty", b""),
            ("corrupt_small", b"not an mp4"),
            ("corrupt_large", b"FAKE_MP4_HEADER" * 200),
        ):
            with self.subTest(bad_case=case):
                res = muse_network.download_with_retries(
                    lambda _part, b=bad_bytes: b,
                    video_dir,
                    number=5,
                    prompt=f"Corrupt {case}",
                    ext=".mp4",
                    kind="video",
                    max_attempts=1,
                    retry_delay=0.0,
                )
                self.assertFalse(res["ok"])

        # Kiểm tra qua MuseVideoNetworkRunner: dữ liệu MP4 hỏng KHÔNG được đánh dấu "done"
        self.store.enqueue(["Corrupt clip", "Valid clip"], 1, uuid.uuid4().hex)
        jobs = sorted(self.store.snapshot()["jobs"], key=lambda j: j["ordinal"])
        polls = [
            {
                "found": True,
                "videos": [
                    {
                        "index": 0,
                        "key": "bad1",
                        "src": "https://cdn.muse.test/bad.mp4",
                        "videoSrc": "https://cdn.muse.test/bad.mp4",
                        "fiberUrls": [],
                        "domUrls": [],
                        "ready": True,
                        "label": "scene_001.mp4",
                        "context": "Đệ 1 | Cảnh số 1",
                    },
                    {
                        "index": 1,
                        "key": "good2",
                        "src": "https://cdn.muse.test/good.mp4",
                        "videoSrc": "https://cdn.muse.test/good.mp4",
                        "fiberUrls": [],
                        "domUrls": [],
                        "ready": True,
                        "label": "scene_002.mp4",
                        "context": "Đệ 2 | Cảnh số 2",
                    },
                ],
                "tail": "Đã hoàn tất 2 cảnh",
                "working": False,
                "quotaText": "",
                "alerts": "",
            }
        ]
        browser = _FakeMainChatBrowser(polls)
        runner = MuseVideoNetworkRunner(self.store, engine=None, data_dir=self.root, browser_factory=lambda _a: browser)
        runner.POLL_INTERVAL_SECONDS = 0.01

        def fetch_mixed(url: str, **_kwargs):
            if "bad.mp4" in url:
                return b"CORRUPT_NOT_MP4" * 200, ".mp4"
            return self.mp4_1_bytes, ".mp4"

        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", side_effect=fetch_mixed), \
                 mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                runner._run_wave(jobs, agent_count=2, duration=30, aspect="16:9")

            j_bad = self._job(jobs[0]["id"])
            j_good = self._job(jobs[1]["id"])
            self.assertNotEqual(j_bad["status"], "done")
            self.assertEqual(j_bad["status"], "download_failed")
            self.assertEqual(j_good["status"], "done")
            self.assertTrue(Path(j_good["output"]).is_file())
            self.assertEqual(Path(j_good["output"]).parent, self.save_dir / "Video")
            self.assertTrue(muse_network.verify_media_file(j_good["output"], "video")[0])
        finally:
            runner.shutdown()

    def test_download_retries_three_times_without_resending_prompt_and_redownload_job(self):
        # Trường hợp A: Thất bại 2 lần, thành công ở lần 3 -> prompt chỉ gửi 1 lần!
        self.store.enqueue(["Flaky download clip"], 1, uuid.uuid4().hex)
        job_a = sorted(self.store.snapshot()["jobs"], key=lambda j: j["ordinal"])[0]
        attempts_a = {"n": 0}

        def flaky_fetch(_url: str, **_kwargs):
            attempts_a["n"] += 1
            if attempts_a["n"] < 3:
                raise RuntimeError(f"Mất gói lần {attempts_a['n']}")
            return self.mp4_1_bytes, ".mp4"

        polls_a = [
            {
                "found": True,
                "videos": [
                    {
                        "index": 0,
                        "key": "fa",
                        "src": "https://cdn.muse.test/flaky.mp4",
                        "videoSrc": "https://cdn.muse.test/flaky.mp4",
                        "fiberUrls": [],
                        "domUrls": [],
                        "ready": True,
                        "label": "scene_001.mp4",
                        "context": "Đệ 1 | Cảnh số 1",
                    }
                ],
                "tail": "Xong Cảnh số 1",
                "working": False,
                "quotaText": "",
                "alerts": "",
            }
        ]
        browser_a = _FakeMainChatBrowser(polls_a)
        runner_a = MuseVideoNetworkRunner(self.store, engine=None, data_dir=self.root, browser_factory=lambda _a: browser_a)
        runner_a.POLL_INTERVAL_SECONDS = 0.01
        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", side_effect=flaky_fetch), \
                 mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                runner_a._run_wave([job_a], agent_count=1, duration=10, aspect="16:9")

            after_a = self._job(job_a["id"])
            self.assertEqual(after_a["status"], "done")
            self.assertEqual(attempts_a["n"], 3)
            self.assertEqual(len(browser_a.sent_prompts), 1)
        finally:
            runner_a.shutdown()

        # Trường hợp B: Thất bại cả 3 lần -> status="download_failed", sau đó redownload_job(id, sync=True) thành công
        # mà KHÔNG gửi lại prompt!
        batch_b = uuid.uuid4().hex
        self.store.enqueue(["Always fail then redownload"], 1, batch_b)
        job_b = next(j for j in self.store.snapshot()["jobs"] if j["batch"] == batch_b)
        polls_b = [
            {
                "found": True,
                "videos": [
                    {
                        "index": 0,
                        "key": "fb",
                        "src": "https://cdn.muse.test/fail3.mp4",
                        "videoSrc": "https://cdn.muse.test/fail3.mp4",
                        "fiberUrls": [],
                        "domUrls": [],
                        "ready": True,
                        "label": "scene_002.mp4",
                        "context": f"Đệ 1 | Cảnh số {int(job_b['ordinal']) + 1}",
                    }
                ],
                "tail": "Xong video",
                "working": False,
                "quotaText": "",
                "alerts": "",
            }
        ]
        browser_b = _FakeMainChatBrowser(polls_b)
        runner_b = MuseVideoNetworkRunner(self.store, engine=None, data_dir=self.root, browser_factory=lambda _a: browser_b)
        runner_b.POLL_INTERVAL_SECONDS = 0.01
        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", side_effect=RuntimeError("HTTP 503")), \
                 mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                runner_b._run_wave([job_b], agent_count=1, duration=10, aspect="16:9")

            mid_b = self._job(job_b["id"])
            self.assertEqual(mid_b["status"], "download_failed")
            self.assertEqual(mid_b["download_attempts"], 3)
            self.assertEqual(len(browser_b.sent_prompts), 1)

            # Gọi redownload_job(id, sync=True) -> tải lại video thành công, KHÔNG gửi prompt lần 2!
            with mock.patch.object(muse_network, "fetch_url_bytes", return_value=(self.mp4_2_bytes, ".mp4")), \
                 mock.patch.object(muse_network.time, "sleep", lambda _s: None):
                rd = runner_b.redownload_job(job_b["id"], sync=True)

            self.assertTrue(rd["ok"], rd)
            final_b = self._job(job_b["id"])
            self.assertEqual(final_b["status"], "done")
            self.assertEqual(len(browser_b.sent_prompts), 1)
            self.assertTrue(Path(final_b["output"]).is_file())
            self.assertEqual(Path(final_b["output"]).parent, self.save_dir / "Video")
        finally:
            runner_b.shutdown()

    def test_startup_resume_missing_downloads_restores_missing_videos_without_reprompting(self):
        video_dir = muse_network.ensure_media_subdir(self.save_dir, "video")
        self.store.enqueue(["Deleted done video", "Intact done video", "Failed download video"], 1, uuid.uuid4().hex)
        jobs = sorted(self.store.snapshot()["jobs"], key=lambda j: j["ordinal"])

        # Job 1: từng done nhưng file bị xóa khỏi ổ đĩa
        p1 = video_dir / "001_deleted_done_video.mp4"
        p1.write_bytes(self.mp4_1_bytes)
        self.store.set_job_network_fields(
            jobs[0]["id"],
            status="done",
            network_mode=1,
            output=str(p1),
            download_url="https://cdn.muse.test/restore1.mp4",
            source_url="https://muse.ai/chat/r1",
            send_state="sent",
            submitted=1,
        )
        p1.unlink()

        # Job 2: done và file MP4 hợp lệ vẫn còn -> KHÔNG tải lại
        p2 = video_dir / "002_intact_done_video.mp4"
        p2.write_bytes(self.mp4_2_bytes)
        self.store.set_job_network_fields(
            jobs[1]["id"],
            status="done",
            network_mode=1,
            output=str(p2),
            download_url="https://cdn.muse.test/intact2.mp4",
            source_url="https://muse.ai/chat/r2",
            send_state="sent",
            submitted=1,
        )

        # Job 3: download_failed có sẵn download_url
        self.store.set_job_network_fields(
            jobs[2]["id"],
            status="download_failed",
            network_mode=1,
            download_url="https://cdn.muse.test/restore3.mp4",
            source_url="https://muse.ai/chat/r3",
            send_state="sent",
            submitted=1,
        )

        fetched_urls: list[str] = []

        def fake_fetch(url: str, **_kwargs):
            fetched_urls.append(url)
            return self.mp4_1_bytes, ".mp4"

        runner = MuseVideoNetworkRunner(self.store, engine=None, data_dir=self.root)
        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", side_effect=fake_fetch):
                res = runner.resume_missing_downloads(background=False)

            self.assertTrue(res["ok"])
            self.assertEqual(res["checked"], 2)
            self.assertEqual(res["count"], 2)
            self.assertEqual(
                fetched_urls,
                ["https://cdn.muse.test/restore1.mp4", "https://cdn.muse.test/restore3.mp4"],
            )
            self.assertNotIn("https://cdn.muse.test/intact2.mp4", fetched_urls)

            j1 = self._job(jobs[0]["id"])
            j3 = self._job(jobs[2]["id"])
            self.assertEqual(j1["status"], "done")
            self.assertTrue(Path(j1["output"]).is_file())
            self.assertEqual(Path(j1["output"]).parent, video_dir)
            self.assertEqual(j3["status"], "done")
            self.assertTrue(Path(j3["output"]).is_file())
            self.assertEqual(Path(j3["output"]).parent, video_dir)
        finally:
            runner.shutdown()


class AmbiguousUncertaintyAndWaveSequencingTests(unittest.TestCase):
    """5. Mơ hồ số cảnh -> needs_review, lỗi sau before_submit -> uncertain, và chia đợt tuần tự."""

    @classmethod
    def setUpClass(cls):
        cls.media_dir = Path(tempfile.mkdtemp(prefix="hana-vid-seq-")).resolve()
        cls.mp4_bytes = make_valid_mp4(cls.media_dir / "seq.mp4", color="teal").read_bytes()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.media_dir, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name).resolve()
        self.save_dir = self.root / "save"
        self.save_dir.mkdir(parents=True, exist_ok=True)
        self.store = Store(self.root / "studio.sqlite3")
        self.store.save_setting("output_folder", str(self.save_dir))
        self.store.add_account("seq@tuan89.site", "", 100)
        self.acc_id = self.store.snapshot()["accounts"][0]["id"]
        self.store.set_account(self.acc_id, "ready", "")

    def tearDown(self):
        self.tmp.cleanup()

    def _job(self, job_id: str) -> dict:
        return next(j for j in self.store.snapshot()["jobs"] if j["id"] == job_id)

    def test_video_without_clear_scene_number_marks_needs_review(self):
        self.store.enqueue(["Tiger running", "Eagle flying"], 1, uuid.uuid4().hex)
        jobs = sorted(self.store.snapshot()["jobs"], key=lambda j: j["ordinal"])

        # Cảnh 1 ghi rõ "Cảnh số 1", video thứ 2 KHÔNG ghi rõ "Cảnh số mấy" -> KHÔNG đoán theo vị trí!
        polls = [
            {
                "found": True,
                "videos": [
                    {
                        "index": 0,
                        "key": "ok1",
                        "src": "https://cdn.muse.test/ok_scene1.mp4",
                        "videoSrc": "https://cdn.muse.test/ok_scene1.mp4",
                        "fiberUrls": [],
                        "domUrls": [],
                        "ready": True,
                        "label": "clip_a.mp4",
                        "context": "Đệ 1 | Cảnh số 1",
                    },
                    {
                        "index": 1,
                        "key": "nolabel2",
                        "src": "https://cdn.muse.test/unlabeled.mp4",
                        "videoSrc": "https://cdn.muse.test/unlabeled.mp4",
                        "fiberUrls": [],
                        "domUrls": [],
                        "ready": True,
                        "label": "clip_b.mp4",
                        "context": "Đệ 2 đã hoàn tất video",
                    },
                ],
                "tail": "Đã xong các video",
                "working": False,
                "quotaText": "",
                "alerts": "",
            }
        ]
        browser = _FakeMainChatBrowser(polls)
        runner = MuseVideoNetworkRunner(self.store, engine=None, data_dir=self.root, browser_factory=lambda _a: browser)
        runner.POLL_INTERVAL_SECONDS = 0.01
        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", return_value=(self.mp4_bytes, ".mp4")):
                outcome = runner._run_wave(jobs, agent_count=2, duration=30, aspect="16:9")

            self.assertEqual(outcome["status"], "done")
            self.assertEqual(self._job(jobs[0]["id"])["status"], "done")
            j2 = self._job(jobs[1]["id"])
            self.assertEqual(j2["status"], "needs_review")
            self.assertIn("cần kiểm tra", (j2["review_note"] + " " + j2["error"] + " " + j2["phase"]).lower())
        finally:
            runner.shutdown()

    def test_uncertain_send_after_before_submit_marks_needs_review_and_never_auto_resends(self):
        self.store.enqueue(["Scene alpha", "Scene beta"], 1, uuid.uuid4().hex)
        jobs = sorted(self.store.snapshot()["jobs"], key=lambda j: j["ordinal"])
        send_calls = {"n": 0}

        def fail_after_submit(_browser, _request, before_submit):
            send_calls["n"] += 1
            if callable(before_submit):
                before_submit()
            raise RuntimeError("Mất kết nối trình duyệt ngay sau khi nhấn gửi")

        browser = _FakeMainChatBrowser([], on_send=fail_after_submit)
        runner = MuseVideoNetworkRunner(self.store, engine=None, data_dir=self.root, browser_factory=lambda _a: browser)
        runner.POLL_INTERVAL_SECONDS = 0.01
        try:
            outcome = runner._run_wave(jobs, agent_count=2, duration=30, aspect="16:9")
            self.assertEqual(outcome["status"], "uncertain")
            self.assertEqual(send_calls["n"], 1)

            for job in jobs:
                row = self._job(job["id"])
                self.assertEqual(row["send_state"], "uncertain")
                self.assertEqual(row["status"], "needs_review")

            # TUYỆT ĐỐI không được nhận lại vào đợt kế tiếp
            self.assertEqual(self.store.network_waiting_jobs(10), [])
            self.assertEqual(runner._pick_waiting_jobs(10), [])
        finally:
            runner.shutdown()

    def test_wave_sequencing_runs_wave1_then_wave2_and_selected_job_ids_caps_at_n(self):
        # 4 cảnh đang chờ, gọi start_batch(agent_count=2) -> đợt 1 (cảnh 1-2) xong hoàn toàn rồi mới gửi đợt 2 (cảnh 3-4)
        self.store.enqueue(["Cảnh 1", "Cảnh 2", "Cảnh 3", "Cảnh 4"], 1, uuid.uuid4().hex)
        events: list[tuple[str, list[int]]] = []
        active_waves = {"count": 0, "max_concurrent": 0}

        def make_browser(_acc):
            def on_send(b, request, before_submit):
                scenes = [
                    int(line.split(".", 1)[0])
                    for line in request.splitlines()
                    if line[:1].isdigit() and ". " in line
                ]
                active_waves["count"] += 1
                active_waves["max_concurrent"] = max(active_waves["max_concurrent"], active_waves["count"])
                events.append(("start", scenes))
                b.driver.polls = [
                    {
                        "found": True,
                        "videos": [
                            {
                                "index": idx,
                                "key": f"seq_{s}",
                                "src": f"https://cdn.muse.test/wave_{s}.mp4",
                                "videoSrc": f"https://cdn.muse.test/wave_{s}.mp4",
                                "fiberUrls": [],
                                "domUrls": [],
                                "ready": True,
                                "label": f"scene_{s:03d}.mp4",
                                "context": f"Đệ {idx + 1} | Cảnh số {s}",
                            }
                            for idx, s in enumerate(scenes)
                        ],
                        "tail": f"Hoàn tất cảnh {scenes}",
                        "working": False,
                        "quotaText": "",
                        "alerts": "",
                    }
                ]
                b.driver._poll_idx = 0
                if callable(before_submit):
                    before_submit()

            return _FakeMainChatBrowser([], on_send=on_send)

        runner = MuseVideoNetworkRunner(self.store, engine=None, data_dir=self.root, browser_factory=make_browser)
        runner.POLL_INTERVAL_SECONDS = 0.01

        orig_run_wave = runner._run_wave

        def tracked_run_wave(wave, **kwargs):
            scenes = [int(j["ordinal"]) + 1 for j in wave]
            try:
                return orig_run_wave(wave, **kwargs)
            finally:
                active_waves["count"] = max(0, active_waves["count"] - 1)
                events.append(("done", scenes))

        runner._run_wave = tracked_run_wave  # type: ignore[method-assign]
        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", return_value=(self.mp4_bytes, ".mp4")):
                res = runner.start_batch(agent_count=2, duration=30, aspect="16:9")
                self.assertEqual(res["count"], 2)
                self.assertEqual(res["scenes"], [1, 2])
                self.assertTrue(_wait_until(lambda: not runner.is_running()))

            # Đợt 1 (1, 2) phải hoàn tất trước khi Đợt 2 (3, 4) bắt đầu
            self.assertEqual(
                events,
                [("start", [1, 2]), ("done", [1, 2]), ("start", [3, 4]), ("done", [3, 4])],
            )
            self.assertEqual(active_waves["max_concurrent"], 1)
            self.assertEqual([j["status"] for j in self.store.snapshot()["jobs"]], ["done"] * 4)

            # Kiểm tra chọn job_ids nhiều hơn N -> chỉ chạy tối đa N cảnh!
            self.store.enqueue(["Sel 1", "Sel 2", "Sel 3"], 1, uuid.uuid4().hex)
            waiting = sorted(
                [j for j in self.store.snapshot()["jobs"] if j["status"] == "waiting"],
                key=lambda j: j["ordinal"],
            )
            selected_ids = [j["id"] for j in waiting]
            self.assertEqual(len(selected_ids), 3)

            with mock.patch.object(muse_network, "fetch_url_bytes", return_value=(self.mp4_bytes, ".mp4")):
                capped = runner.start_batch(agent_count=2, job_ids=selected_ids, duration=30, aspect="16:9")
                self.assertEqual(capped["count"], 2)
                self.assertEqual(len(capped["job_ids"]), 2)
                self.assertEqual(capped["job_ids"], selected_ids[:2])
                self.assertTrue(_wait_until(lambda: not runner.is_running()))

            # Cảnh thứ 3 không được gửi vì restricted theo job_ids tối đa N=2
            self.assertEqual(self._job(selected_ids[0])["status"], "done")
            self.assertEqual(self._job(selected_ids[1])["status"], "done")
            self.assertEqual(self._job(selected_ids[2])["status"], "waiting")
        finally:
            runner.shutdown()

    def test_multi_batch_ordinal_collision_and_single_batch_network_waiting_jobs(self):
        batch1 = uuid.uuid4().hex
        batch2 = uuid.uuid4().hex
        self.store.enqueue(["Batch 1 scene 1", "Batch 1 scene 2"], 1, batch1)
        self.store.enqueue(["Batch 2 scene 1", "Batch 2 scene 2"], 1, batch2)

        all_jobs = self.store.snapshot()["jobs"]
        b1_jobs = sorted([j for j in all_jobs if j["batch"] == batch1], key=lambda j: j["ordinal"])
        b2_jobs = sorted([j for j in all_jobs if j["batch"] == batch2], key=lambda j: j["ordinal"])
        self.assertEqual(b1_jobs[0]["ordinal"], 0)
        self.assertEqual(b2_jobs[0]["ordinal"], 0)

        # network_waiting_jobs không truyền job_ids chỉ lấy 1 batch tại một thời điểm (không trộn 2 batch)
        pulled = self.store.network_waiting_jobs(10)
        self.assertEqual([j["id"] for j in pulled], [b1_jobs[0]["id"], b1_jobs[1]["id"]])
        self.assertEqual({j["batch"] for j in pulled}, {batch1})

        # Truyền 2 job từ 2 batch khác nhau (cùng ordinal=0) qua job_ids -> cấp số cảnh duy nhất 1, 2 và hoàn tất CẢ HAI
        sent_scene_numbers: list[list[int]] = []

        def make_browser(_acc):
            def on_send(b, request, before_submit):
                scenes = [
                    int(line.split(".", 1)[0])
                    for line in request.splitlines()
                    if line[:1].isdigit() and ". " in line
                ]
                sent_scene_numbers.append(scenes)
                b.driver.polls = [
                    {
                        "found": True,
                        "videos": [
                            {
                                "index": idx,
                                "key": f"collide_{s}",
                                "src": f"https://cdn.muse.test/collide_{s}.mp4",
                                "videoSrc": f"https://cdn.muse.test/collide_{s}.mp4",
                                "fiberUrls": [],
                                "domUrls": [],
                                "ready": True,
                                "label": f"scene_{s:03d}.mp4",
                                "context": f"Đệ {idx + 1} | Cảnh số {s}",
                            }
                            for idx, s in enumerate(scenes)
                        ],
                        "tail": "Hoàn tất cả 2 cảnh",
                        "working": False,
                        "quotaText": "",
                        "alerts": "",
                    }
                ]
                b.driver._poll_idx = 0
                if callable(before_submit):
                    before_submit()

            return _FakeMainChatBrowser([], on_send=on_send)

        runner = MuseVideoNetworkRunner(self.store, engine=None, data_dir=self.root, browser_factory=make_browser)
        runner.POLL_INTERVAL_SECONDS = 0.01
        try:
            with mock.patch.object(muse_network, "fetch_url_bytes", return_value=(self.mp4_bytes, ".mp4")):
                started = runner.start_batch(
                    agent_count=2,
                    job_ids=[b1_jobs[0]["id"], b2_jobs[0]["id"]],
                    duration=10,
                    aspect="16:9",
                )
                self.assertEqual(started["count"], 2)
                self.assertEqual(started["scenes"], [1, 2])
                self.assertTrue(_wait_until(lambda: not runner.is_running()))

            self.assertEqual(sent_scene_numbers, [[1, 2]])
            j_a0 = self._job(b1_jobs[0]["id"])
            j_b0 = self._job(b2_jobs[0]["id"])
            self.assertEqual(j_a0["status"], "done")
            self.assertEqual(j_b0["status"], "done")
            self.assertTrue(Path(j_a0["output"]).is_file())
            self.assertTrue(Path(j_b0["output"]).is_file())

            # Sau khi hoàn tất 2 job đầu, network_waiting_jobs không job_ids vẫn chỉ lấy phần còn lại của batch1
            pulled_next = self.store.network_waiting_jobs(10)
            self.assertEqual([j["id"] for j in pulled_next], [b1_jobs[1]["id"]])
            self.assertEqual({j["batch"] for j in pulled_next}, {batch1})

            # Khi batch1 không còn waiting -> mới chuyển sang kéo batch2
            self.store.set_job_network_fields(b1_jobs[1]["id"], status="done")
            pulled_batch2 = self.store.network_waiting_jobs(10)
            self.assertEqual([j["id"] for j in pulled_batch2], [b2_jobs[1]["id"]])
            self.assertEqual({j["batch"] for j in pulled_batch2}, {batch2})
        finally:
            runner.shutdown()

    def test_unsent_30s_wave_revert_restores_duration_budget_and_store_claim_refuses_unsafe_jobs(self):
        # 1. Đảo ngược đợt Muse Network 30s chưa gửi phải trả duration <= 10, network_mode == 0 và đúng ngân sách gốc
        initial_budget = float(
            next(a for a in self.store.snapshot()["accounts"] if a["id"] == self.acc_id)["budget"]
        )
        batch_id = uuid.uuid4().hex
        self.store.enqueue(["Unsent 30s A", "Unsent 30s B"], 2.5, batch_id, options={"duration": 8})
        jobs = sorted(
            [j for j in self.store.snapshot()["jobs"] if j["batch"] == batch_id],
            key=lambda j: j["ordinal"],
        )

        def fail_before_submit(_browser, _request, _before_submit):
            raise MuseFailure("Mất kết nối trước khi nhấn gửi", unsent=True)

        runner = MuseVideoNetworkRunner(
            self.store,
            engine=None,
            data_dir=self.root,
            browser_factory=lambda _a: _FakeMainChatBrowser([], on_send=fail_before_submit),
        )
        runner.POLL_INTERVAL_SECONDS = 0.01
        try:
            outcome = runner._run_wave(jobs, agent_count=2, duration=30, aspect="16:9")
            self.assertEqual(outcome["status"], "unsent")

            for job in jobs:
                row = self._job(job["id"])
                self.assertEqual(row["status"], "waiting")
                self.assertEqual(int(row["network_mode"]), 0)
                self.assertEqual(row["duration"], 8)
                self.assertLessEqual(float(row["duration"]), 10.0)
                self.assertEqual(row["send_state"], "unsent")
                self.assertEqual(int(row["submitted"]), 0)

            budget_after = float(
                next(a for a in self.store.snapshot()["accounts"] if a["id"] == self.acc_id)["budget"]
            )
            self.assertAlmostEqual(budget_after, initial_budget, places=6)

            # Gọi revert lặp lại tuyệt đối không được bơm phồng ngân sách
            runner._revert_wave_unsent(jobs, "redundant revert check")
            budget_after_repeat = float(
                next(a for a in self.store.snapshot()["accounts"] if a["id"] == self.acc_id)["budget"]
            )
            self.assertAlmostEqual(budget_after_repeat, initial_budget, places=6)
        finally:
            runner.shutdown()

        # 2. Store.claim phải từ chối mọi tác vụ có network_mode=1 / duration=30 / send_state='uncertain'
        claim_store = Store(self.root / "claim_guard.sqlite3")
        claim_store.add_account("guard@tuan89.site", "", 100)
        guard_acc_id = claim_store.snapshot()["accounts"][0]["id"]
        claim_store.set_account(guard_acc_id, "ready", "")

        guard_batch = uuid.uuid4().hex
        claim_store.enqueue(
            ["Guard net mode", "Guard 30s duration", "Guard uncertain send"],
            1,
            guard_batch,
            options={"duration": 5},
        )
        guard_jobs = sorted(
            [j for j in claim_store.snapshot()["jobs"] if j["batch"] == guard_batch],
            key=lambda j: j["ordinal"],
        )
        claim_store.set_job_network_fields(guard_jobs[0]["id"], network_mode=1)
        claim_store.set_job_network_fields(guard_jobs[1]["id"], duration=30)
        claim_store.set_job_network_fields(guard_jobs[2]["id"], send_state="uncertain")

        self.assertIsNone(claim_store.claim(1))

        # Chỉ tác vụ thường hợp lệ (network_mode=0, duration<=10, send_state!='uncertain') mới được Store.claim nhận
        ok_batch = uuid.uuid4().hex
        claim_store.enqueue(["Normal valid scene"], 1, ok_batch, options={"duration": 5})
        normal_job = next(j for j in claim_store.snapshot()["jobs"] if j["batch"] == ok_batch)

        claimed = claim_store.claim(1)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed[0]["id"], normal_job["id"])
        self.assertIsNone(claim_store.claim(1))


class VideoNetworkHTTPAndQtTests(unittest.TestCase):
    """6. Kiểm thử HTTP API (`AppServer`) và giao diện Qt offscreen (`StudioPage`)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name).resolve()
        self.save_dir = self.root / "outputs"
        self.save_dir.mkdir(parents=True, exist_ok=True)
        self.store = Store(self.root / "studio.sqlite3")
        self.store.save_setting("output_folder", str(self.save_dir))
        self.store.add_account("studio@tuan89.site", "", 100)

        from app import AppServer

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

    def test_http_api_muse_network_settings_and_open_video_folder(self):
        import app as app_mod

        # POST /api/settings/muse-network (agent_count=6, duration=30)
        status, saved = self._call("POST", "/api/settings/muse-network", {"agent_count": 6, "duration": 30})
        self.assertEqual(status, 200, saved)

        # Kiểm tra lưu bền vững trong GET /api/state
        status, state = self._call("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertIn("muse_network", state)
        self.assertEqual(state["muse_network"]["agent_count"], 6)
        self.assertEqual(state["muse_network"]["duration"], 30)

        # POST /api/jobs/open-video-folder -> tự tạo <save_dir>/Video/ (kể cả khi chưa tồn tại)
        video_dir = self.save_dir / "Video"
        shutil.rmtree(video_dir, ignore_errors=True)
        self.assertFalse(video_dir.exists())
        with mock.patch.object(app_mod, "open_folder", return_value=True):
            status, opened = self._call("POST", "/api/jobs/open-video-folder", {})
        self.assertEqual(status, 200, opened)
        self.assertTrue(video_dir.is_dir())
        self.assertEqual(Path(opened["path"]).resolve(), video_dir.resolve())

    def test_authz_network_run_and_runner_snapshot_fields(self):
        self.assertEqual(authz.required_permission("POST", "/api/jobs/network-run"), "create_jobs")
        self.assertEqual(authz.required_permission("POST", "/api/jobs/network-stop"), "create_jobs")
        self.assertEqual(authz.required_permission("POST", "/api/settings/muse-network"), "create_jobs")

        acc_id = self.store.snapshot()["accounts"][0]["id"]
        self.store.set_account(acc_id, "ready", "")
        self.store.enqueue(["Snapshot scene 1", "Snapshot scene 2"], 1, uuid.uuid4().hex)

        entered = threading.Event()
        release = threading.Event()

        def blocking_send(_browser, _request, _before_submit):
            entered.set()
            release.wait(timeout=5.0)
            raise MuseFailure("Dừng theo yêu cầu kiểm thử", unsent=True)

        runner = MuseVideoNetworkRunner(
            self.store,
            engine=None,
            data_dir=self.root,
            browser_factory=lambda _a: _FakeMainChatBrowser([], on_send=blocking_send),
        )
        runner.POLL_INTERVAL_SECONDS = 0.01
        try:
            idle_snap = runner.snapshot()
            for key in ("stopping", "active_workers", "running_count"):
                self.assertIn(key, idle_snap)
            self.assertFalse(idle_snap["running"])
            self.assertFalse(idle_snap["stopping"])
            self.assertEqual(idle_snap["active_workers"], 0)
            self.assertEqual(idle_snap["running_count"], 0)

            runner.start_batch(agent_count=2, duration=10, aspect="16:9")
            self.assertTrue(entered.wait(timeout=5.0))

            running_snap = runner.snapshot()
            self.assertTrue(running_snap["running"])
            self.assertFalse(running_snap["stopping"])
            self.assertEqual(running_snap["active_workers"], 2)
            self.assertEqual(running_snap["running_count"], 2)

            runner.stop()
            stopping_snap = runner.snapshot()
            self.assertTrue(stopping_snap["running"])
            self.assertTrue(stopping_snap["stopping"])
            self.assertEqual(stopping_snap["active_workers"], 2)
            self.assertEqual(stopping_snap["running_count"], 2)

            release.set()
            self.assertTrue(_wait_until(lambda: not runner.is_running()))

            done_snap = runner.snapshot()
            self.assertFalse(done_snap["running"])
            self.assertFalse(done_snap["stopping"])
            self.assertEqual(done_snap["active_workers"], 0)
            self.assertEqual(done_snap["running_count"], 0)
        finally:
            release.set()
            runner.shutdown()

    @unittest.skipUnless(HAS_QT, "chưa cài PySide6")
    def test_qt_studio_page_muse_network_controls_and_duration_separation(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QThreadPool
        from PySide6.QtWidgets import QApplication

        from hanaqt.api import ApiClient
        from hanaqt.app import MainWindow
        from hanaqt.pages.studio import StudioPage
        from hanaqt.settings_store import prefs

        qapp = QApplication.instance() or QApplication([])
        prev_agents = prefs.get("hana-muse-network-agents", 5)
        prev_dur = prefs.get("hana-muse-network-duration", "5")
        window = None
        try:
            client = ApiClient(self.server.origin)
            client.state()
            window = MainWindow(client, "HANA MEDIA studio test")
            window.resize(1400, 900)
            window.show_page("studio")
            qapp.processEvents()

            page = window.pages["studio"]
            self.assertIsInstance(page, StudioPage)

            # 1. Chế độ thường (`v_duration`): tối đa 10 giây, KHÔNG có 30 giây!
            normal_values = [page.v_duration.itemData(i) for i in range(page.v_duration.count())]
            numeric_normal = [int(v) for v in normal_values if str(v or "").isdigit()]
            self.assertTrue(numeric_normal)
            self.assertLessEqual(max(numeric_normal), 10)
            self.assertNotIn("30", [str(v) for v in normal_values])

            # 2. Chế độ Muse Network (`network_duration`): CÓ tùy chọn 30 giây!
            net_values = [str(page.network_duration.itemData(i)) for i in range(page.network_duration.count())]
            self.assertIn("30", net_values)

            # 3. Đổi `network_agents` -> cập nhật nhãn nút "Tạo cùng lúc N video" & lưu xuống backend!
            new_n = 9 if page.network_agents.value() != 9 else 11
            page.network_agents.setValue(new_n)
            qapp.processEvents()
            self.assertIn(f"Tạo cùng lúc {new_n} video", page.network_run_btn.text())
            self.assertEqual(int(prefs.get("hana-muse-network-agents", 0)), new_n)
            self.assertTrue(
                _wait_until(
                    lambda: (
                        qapp.processEvents() or True
                    )
                    and self._call("GET", "/api/state")[1].get("muse_network", {}).get("agent_count") == new_n,
                    timeout=5.0,
                )
            )

            # 4. Nút "Mở thư mục video"
            self.assertEqual(page.open_video_folder_btn.text().strip(), "Mở thư mục video")
        finally:
            prefs.set("hana-muse-network-agents", prev_agents)
            prefs.set("hana-muse-network-duration", prev_dur)
            if window is not None:
                window.timer.stop()
                window.feature_timer.stop()
                window._event_debounce.stop()
                if hasattr(window, "events"):
                    window.events.stop()
                st_page = window.pages.get("studio")
                if st_page is not None:
                    st_page.on_hide()
                window.hide()
                window.deleteLater()
            qapp.processEvents()
            QThreadPool.globalInstance().waitForDone(3000)
            qapp.processEvents()


if __name__ == "__main__":
    unittest.main()
