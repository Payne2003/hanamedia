"""Kiểm thử chuyên sâu các bản sửa lỗi Muse Network thực chiến từ ảnh chụp thật (`image_2.png`).

Bao phủ:
1. Kiểm thử DOM trên Chromium thật (Playwright headless):
   - Tái hiện nguyên văn đoạn hội thoại Muse Network 8 đệ (`image_2.png`): thumbnail 16:9 kích thước
     hiển thị `150×84px` (natural `1280×720`, nhúng `data:image/png` thật), đặt cạnh thanh công cụ
     hành động `☺ ↑ •••`, có lượt người dùng trả lời chen giữa (`data-message-role="user"`),
     kiểm chứng `muse_image.JS_RESULT_IMAGES_LABELED` nhận đủ cả Ảnh số 4 và Ảnh số 1 và
     `muse_network.parse_labeled_media_results` ghép đúng `matched[4]` / `matched[1]` (`Đệ 4`).
   - Kiểm chứng `muse_network.JS_CLICK_NETWORK_APPROVALS` chỉ bấm đúng nút `"Chấp nhận"` trên thẻ
     phê duyệt nhận file, bỏ qua hoàn toàn nút nguy hiểm (`"Xóa"`, `"Đăng xuất"`, `"Từ chối"`).
   - Kiểm chứng `muse_network.JS_CLICK_NETWORK_HANDOFF_CHOICE` chọn đúng phương án chuyển sớm,
     không chọn phương án giữ chờ, và không bao giờ bấm trùng lần 2.
2. Kiểm thử chờ bất đồng bộ nhiều lượt (Async Multi-Turn Waiting):
   - `muse_network.is_async_network_in_progress` & `muse_network.mentions_main_chat_approval`.
   - `muse_image.generate_image_batch` (wave 3 ảnh, `working=False` xuyên suốt 9 lượt poll) -> ghép
     và gửi sự kiện đủ cả 3 ảnh, không thoát sớm sau 6 giây khi mới về 0 hoặc 1 ảnh.
   - `MuseVideoNetworkRunner._run_wave` (wave 2 video, `working=False` xuyên suốt 9 lượt poll) ->
     tải xác minh MP4 thật đủ cả 2 video `done`, không thoát sớm sau `STABLE_TICKS_DONE=2`.
3. Kiểm thử bố cục Qt offscreen cho `BatchImagesPage` ở độ phân giải `1280×720`:
   - Các nút thao tác trong `section_queue` (`queue_run_btn`, `queue_stop_btn`, `retry_failed_btn`,
     `delete_selected_btn`, `clear_done_btn`) và bộ lọc trạng thái có bề rộng > 0 và nằm gọn
     bên trong `section_queue.width()`, không bị tràn ngang hay cắt chữ.
"""
from __future__ import annotations

import base64
import glob
import importlib.util
import io
import os
import shutil
import tempfile
import unittest
import uuid
from contextlib import nullcontext, suppress
from pathlib import Path
from unittest import mock

from PIL import Image

from runner import muse_image, muse_network, video_tools
from runner.muse import prompt_marker
from runner.muse_video_network import JS_RESULT_VIDEOS_LABELED, MuseVideoNetworkRunner
from runner.store import Store

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    PlaywrightError = RuntimeError
    sync_playwright = None

HAS_QT = importlib.util.find_spec("PySide6") is not None


def _find_chromium_executable() -> str | None:
    """Tìm đường dẫn Chromium/Chrome sẵn có trên máy để chạy Playwright headless thật."""
    patterns = (
        "/opt/pw-browsers/chromium-*/chrome-linux*/chrome",
        str(Path.home() / ".cache" / "ms-playwright" / "chromium*" / "chrome-linux*" / "chrome"),
    )
    for pattern in patterns:
        matches = sorted(glob.glob(pattern))
        if matches:
            return matches[-1]
    for binary in ("chromium", "chromium-browser", "google-chrome"):
        found = shutil.which(binary)
        if found:
            return found
    return None


def _eval_selenium_js(page, script: str, *args):
    """Chạy đoạn JS viết theo chuẩn `arguments[0..N]` của Selenium/PlaywrightChromeDriver trên trang Playwright."""
    wrapper = f"(args) => (function() {{\n{script}\n}}).apply(null, args)"
    return page.evaluate(wrapper, list(args))


def _make_png_data_url(
    width: int = 1280,
    height: int = 720,
    color: tuple[int, int, int] = (24, 118, 210),
) -> str:
    """Tạo chuỗi `data:image/png;base64,...` hợp lệ với kích thước gốc thật (mặc định 1280×720)."""
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _make_valid_mp4(path: Path, *, color: str = "navy", seconds: float = 0.5) -> Path:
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
        raise RuntimeError(f"Không tạo được MP4 bằng FFmpeg: {proc.stderr}")
    return path


class MuseNetworkLiveDomTests(unittest.TestCase):
    """1. Kiểm thử DOM thật trên headless Chromium (Playwright) tái hiện lỗi live Muse Network."""

    _pw = None
    _browser = None
    _skip_reason: str = ""

    @classmethod
    def setUpClass(cls) -> None:
        if sync_playwright is None:
            cls._skip_reason = "Chưa cài thư viện playwright"
            return
        try:
            cls._pw = sync_playwright().start()
            exe = _find_chromium_executable()
            launch_kwargs: dict = {"headless": True, "args": ["--no-sandbox"]}
            if exe:
                launch_kwargs["executable_path"] = exe
            cls._browser = cls._pw.chromium.launch(**launch_kwargs)
        except (PlaywrightError, OSError, RuntimeError) as exc:  # pragma: no cover - chỉ bỏ qua khi máy không có Chromium
            cls._skip_reason = f"Không khởi chạy được Playwright Chromium: {exc}"
            if cls._pw is not None:
                with suppress(PlaywrightError, OSError, RuntimeError):
                    cls._pw.stop()
                cls._pw = None
            cls._browser = None

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._browser is not None:
            with suppress(PlaywrightError, OSError, RuntimeError):
                cls._browser.close()
            cls._browser = None
        if cls._pw is not None:
            with suppress(PlaywrightError, OSError, RuntimeError):
                cls._pw.stop()
            cls._pw = None

    def setUp(self) -> None:
        if self._skip_reason or self._browser is None:
            self.skipTest(self._skip_reason or "Playwright Chromium không khả dụng")
        self.page = self._browser.new_page(viewport={"width": 1280, "height": 900})

    def tearDown(self) -> None:
        if getattr(self, "page", None) is not None:
            with suppress(PlaywrightError, OSError, RuntimeError):
                self.page.close()

    def test_image_2_live_transcript_detects_both_thumbnails_across_toolbar_and_user_followup(self) -> None:
        """Tái hiện nguyên văn transcript `image_2.png`: 150×84px thumbnail + toolbar `☺ ↑ •••` + lượt user chen giữa."""
        items = [(idx, f"Cảnh minh họa điện ảnh số {idx}") for idx in range(1, 9)]
        user_prompt = muse_network.build_image_batch_prompt(items, agent_count=8, aspect="16:9")
        marker = prompt_marker(user_prompt)

        img4_data_url = _make_png_data_url(1280, 720, color=(20, 110, 220))
        img1_data_url = _make_png_data_url(1280, 720, color=(235, 125, 25))
        avatar_data_url = _make_png_data_url(32, 32, color=(90, 90, 90))

        html = f"""<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8" />
<style>
  body {{ margin: 0; font-family: sans-serif; }}
  .media-row {{ display: flex; align-items: center; gap: 8px; margin: 6px 0; }}
  .thumb-img {{ width: 150px; height: 84px; display: block; object-fit: cover; }}
  .action-toolbar {{ display: inline-flex; gap: 4px; }}
  .avatar {{ width: 24px; height: 24px; border-radius: 50%; display: inline-block; }}
</style>
</head>
<body>
<main>
  <div role="log" aria-label="Tin nhắn chat">
    <div data-message-role="user" data-message-turn-id="turn-u0">
      <p>{user_prompt}</p>
    </div>

    <div data-message-role="assistant" data-message-turn-id="turn-a1">
      <img class="avatar" alt="Muse avatar" src="{avatar_data_url}" />
      <p>Đang chuyển việc cho cả 8 đệ cùng lúc duy nhé... Ảnh nào xong mình gửi ngay về đây ghi rõ Ảnh số mấy, không chờ đủ 8 ảnh.</p>
    </div>

    <div data-message-role="assistant" data-message-turn-id="turn-a2">
      <div class="subagent-header">Ảnh 8 chroaouifawwvun@freesdm.com</div>
      <p>Ảnh số 8 xong rồi duy, đệ 8 vừa gửi về. File ảnh đang chờ duy bấm nhận trên thẻ phê duyệt ở chat chính...</p>
    </div>

    <div data-message-role="assistant" data-message-turn-id="turn-a3">
      <p>Ảnh số 4 xong rồi duy, đệ 4 vừa gửi về đây.</p>
    </div>
    <div class="media-row">
      <div data-message-role="assistant" data-message-turn-id="turn-a3-img" class="media-bubble">
        <img id="img-4" class="thumb-img" src="{img4_data_url}" />
      </div>
      <div class="action-toolbar" role="toolbar" aria-label="Thao tác">
        <button type="button" aria-label="Cảm xúc">☺</button>
        <button type="button" aria-label="Chuyển tiếp">↑</button>
        <button type="button" aria-label="Xem thêm">•••</button>
      </div>
    </div>

    <div data-message-role="assistant" data-message-turn-id="turn-a4">
      <p>Duy muốn mình chuyển sớm Ảnh số 1 sang đệ 4 ngay hay giữ Ảnh số 1 chờ đệ 1 xác nhận?</p>
      <div class="choice-buttons">
        <button type="button">Chuyển sớm Ảnh số 1 sang đệ 4 ngay</button>
        <button type="button">Giữ Ảnh số 1 chờ đệ 1 xác nhận</button>
      </div>
    </div>

    <div data-message-role="user" data-message-turn-id="turn-u5">
      <p>Chuyển sớm Ảnh số 1 sang đệ 4 ngay</p>
    </div>

    <div data-message-role="assistant" data-message-turn-id="turn-a6">
      <p>Ảnh số 1 xong rồi duy, đệ 4 vừa gửi về đây.</p>
    </div>
    <div class="media-row">
      <div data-message-role="assistant" data-message-turn-id="turn-a6-img" class="media-bubble">
        <img id="img-1" class="thumb-img" src="{img1_data_url}" />
      </div>
      <div class="action-toolbar" role="toolbar" aria-label="Thao tác">
        <button type="button" aria-label="Cảm xúc">☺</button>
        <button type="button" aria-label="Chuyển tiếp">↑</button>
        <button type="button" aria-label="Xem thêm">•••</button>
      </div>
    </div>
  </div>
</main>
</body>
</html>"""

        self.page.set_content(html)
        self.page.wait_for_function(
            "() => [...document.querySelectorAll('img')].every(i => i.complete && i.naturalWidth > 0)"
        )

        # Xác nhận kích thước render thực tế trên Chromium: 150×84px (84 < MIN_SIDE=120) và natural 1280×720.
        dims = self.page.evaluate(
            """() => ['img-4', 'img-1'].map(id => {
                const el = document.getElementById(id);
                const r = el.getBoundingClientRect();
                return {
                    id,
                    rw: Math.round(r.width),
                    rh: Math.round(r.height),
                    nw: el.naturalWidth,
                    nh: el.naturalHeight,
                };
            })"""
        )
        for info in dims:
            self.assertEqual(info["rw"], 150, info)
            self.assertEqual(info["rh"], 84, info)
            self.assertLess(info["rh"], muse_image.MIN_SIDE)
            self.assertEqual((info["nw"], info["nh"]), (1280, 720), info)

        res = _eval_selenium_js(
            self.page,
            muse_image.JS_RESULT_IMAGES_LABELED,
            marker,
            muse_image.MIN_SIDE,
            muse_image.IMAGE_REPLY_TAG,
        )
        self.assertTrue(res["found"], res)
        self.assertEqual(len(res["images"]), 2, res)
        self.assertEqual({img["src"] for img in res["images"]}, {img4_data_url, img1_data_url})
        self.assertTrue(all(img["done"] for img in res["images"]))

        parsed = muse_network.parse_labeled_media_results(
            res["images"],
            [1, 2, 3, 4, 5, 6, 7, 8],
            kind="image",
        )
        self.assertIn(4, parsed["matched"], parsed)
        self.assertIn(1, parsed["matched"], parsed)
        self.assertEqual(parsed["matched"][4]["worker"], "Đệ 4")
        self.assertEqual(parsed["matched"][4]["src"], img4_data_url)
        self.assertEqual(parsed["matched"][1]["worker"], "Đệ 4")
        self.assertEqual(parsed["matched"][1]["src"], img1_data_url)
        self.assertEqual(parsed["unmatched"], [])
        self.assertEqual(parsed["duplicate_indices"], [])

    def test_click_network_approvals_clicks_only_accept_and_leaves_dangerous_buttons_untouched(self) -> None:
        """`JS_CLICK_NETWORK_APPROVALS` chỉ bấm đúng nút Chấp nhận trên thẻ phê duyệt file, không đụng nút nguy hiểm."""
        html = """<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8" />
<style>
  button { padding: 6px 12px; margin: 4px; }
</style>
<script>window.__clicks = [];</script>
</head>
<body>
<main>
  <header class="toolbar">
    <button id="btn-delete" type="button" onclick="window.__clicks.push('Xóa')">Xóa</button>
    <button id="btn-logout" type="button" onclick="window.__clicks.push('Đăng xuất')">Đăng xuất</button>
  </header>
  <div role="log" aria-label="Tin nhắn chat">
    <div data-message-role="assistant" data-message-turn-id="turn-approval-8">
      <div class="approval-card">
        <p>File ảnh từ đệ 8 đang chờ phê duyệt</p>
        <div class="approval-actions">
          <button id="btn-accept" type="button" onclick="window.__clicks.push('Chấp nhận')">Chấp nhận</button>
          <button id="btn-reject" type="button" onclick="window.__clicks.push('Từ chối')">Từ chối</button>
        </div>
      </div>
    </div>
    <div data-message-role="assistant" data-message-turn-id="turn-danger-dialog">
      <div class="danger-card" role="dialog">
        <p>Bạn có chắc chắn muốn xóa toàn bộ lịch sử trò chuyện không?</p>
        <button id="btn-accept-danger" type="button" onclick="window.__clicks.push('Chấp nhận xóa')">Chấp nhận</button>
      </div>
    </div>
  </div>
</main>
</body>
</html>"""

        self.page.set_content(html)
        res = _eval_selenium_js(self.page, muse_network.JS_CLICK_NETWORK_APPROVALS)
        self.assertIsInstance(res, dict)
        self.assertEqual(res.get("clicked"), 1, res)
        self.assertEqual(res.get("labels"), ["Chấp nhận"], res)
        self.assertEqual(self.page.evaluate("window.__clicks"), ["Chấp nhận"])

    def test_click_network_handoff_choice_clicks_once_and_never_double_clicks(self) -> None:
        """`JS_CLICK_NETWORK_HANDOFF_CHOICE` chọn chuyển sớm, bỏ qua nút giữ chờ, và không bấm trùng lần thứ hai."""
        html = """<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8" />
<style>
  button { padding: 6px 12px; margin: 4px; }
</style>
<script>window.__clicks = [];</script>
</head>
<body>
<main>
  <div role="log" aria-label="Tin nhắn chat">
    <div data-message-role="assistant" data-message-turn-id="turn-handoff-1">
      <p>Duy muốn mình chuyển sớm Ảnh số 1 sang đệ 4 ngay hay giữ Ảnh số 1 chờ đệ 1 xác nhận?</p>
      <div class="choice-list">
        <button id="btn-keep" type="button" onclick="window.__clicks.push('keep')">Giữ Ảnh số 1 chờ đệ 1 xác nhận</button>
        <button id="btn-handoff" type="button" onclick="window.__clicks.push('handoff')">Chuyển sớm Ảnh số 1 sang đệ 4 ngay</button>
      </div>
    </div>
  </div>
</main>
</body>
</html>"""

        self.page.set_content(html)
        first = _eval_selenium_js(self.page, muse_network.JS_CLICK_NETWORK_HANDOFF_CHOICE, [])
        self.assertIsInstance(first, dict)
        self.assertTrue(first.get("clicked"), first)
        self.assertEqual(first.get("label"), "Chuyển sớm Ảnh số 1 sang đệ 4 ngay")
        self.assertEqual(self.page.evaluate("window.__clicks"), ["handoff"])

        second = _eval_selenium_js(
            self.page,
            muse_network.JS_CLICK_NETWORK_HANDOFF_CHOICE,
            ["Chuyển sớm Ảnh số 1 sang đệ 4 ngay"],
        )
        self.assertIsInstance(second, dict)
        self.assertFalse(second.get("clicked"), second)
        self.assertEqual(self.page.evaluate("window.__clicks"), ["handoff"])


class _FakeAsyncImageDriver:
    """Driver giả lập cho `muse_image.generate_image_batch` chỉ tăng chỉ số poll khi gọi `JS_RESULT_IMAGES_LABELED`."""

    engine_id = "playwright"

    def __init__(self, responses: list[dict], current_url: str = "https://muse.ai/thread/side-async-1"):
        self.current_url = current_url
        self.responses = list(responses)
        self.labeled_poll_count = 0

    def execute_script(self, script, *_args):
        if script is muse_image.JS_RESULT_IMAGES_LABELED:
            idx = min(self.labeled_poll_count, len(self.responses) - 1)
            self.labeled_poll_count += 1
            return self.responses[idx]
        if script is muse_network.JS_CLICK_NETWORK_APPROVALS:
            return {"clicked": 0, "labels": []}
        if script is muse_network.JS_CLICK_NETWORK_HANDOFF_CHOICE:
            return {"clicked": False, "label": ""}
        return {}

    def set_script_timeout(self, _timeout):
        return None


class _FakeAsyncSideChatBrowser:
    """Giả lập `MuseBrowser` side-chat luôn có `working=False` để kiểm chứng chờ bất đồng bộ nhiều lượt."""

    def __init__(self, downloads_dir: Path, responses: list[dict]):
        self.downloads = Path(downloads_dir)
        self.downloads.mkdir(parents=True, exist_ok=True)
        self.profile = self.downloads.parent / "profiles" / "acc1"
        self.driver = _FakeAsyncImageDriver(responses)
        self.phases: list[str] = []
        self.sent_requests: list[str] = []

    def open_side_chat(self) -> bool:
        return True

    def guard(self) -> None:
        return None

    def quota_notice(self):
        return None

    def named(self, _selector, _names):
        return None  # Luôn `working=False` (không hiện nút Dừng)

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

    def url_seen(self, _url: str) -> None:
        return None

    def type_and_send(self, _box, request, _full, _marker, _images, before_submit, _enter):
        self.sent_requests.append(request)
        if callable(before_submit):
            before_submit()


class _FakeAsyncMainVideoDriver:
    """Driver giả lập Đoạn chat chính cho `MuseVideoNetworkRunner._run_wave` qua nhiều lượt poll bất đồng bộ."""

    engine_id = "playwright"

    def __init__(self, polls: list[dict], current_url: str = "https://muse.ai/chat/main-async-1"):
        self.polls = list(polls)
        self.current_url = current_url
        self.video_poll_count = 0

    def execute_script(self, script, *_args):
        if script is JS_RESULT_VIDEOS_LABELED:
            idx = min(self.video_poll_count, len(self.polls) - 1)
            self.video_poll_count += 1
            return self.polls[idx]
        if script is muse_network.JS_CLICK_NETWORK_APPROVALS:
            return {"clicked": 0, "labels": []}
        if script is muse_network.JS_CLICK_NETWORK_HANDOFF_CHOICE:
            return {"clicked": False, "label": ""}
        return {}

    def get_cookies(self):
        return []


class _FakeAsyncMainVideoBrowser:
    """Giả lập `MuseBrowser` Đoạn chat chính cho bài kiểm thử wave video nhiều lượt bất đồng bộ."""

    def __init__(self, polls: list[dict]):
        self.driver = _FakeAsyncMainVideoDriver(polls)
        self.side_chat = False
        self.downloads = None
        self.sent_prompts: list[str] = []

    def set_download_directory(self, folder: Path) -> None:
        self.downloads = Path(folder)

    def clear_download_directory(self) -> None:
        return None

    def new_chat(self) -> None:
        return None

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
        if callable(before_submit):
            before_submit()


class AsyncMultiTurnNetworkTests(unittest.TestCase):
    """2. Kiểm thử đơn vị chờ bất đồng bộ nhiều lượt cho cả luồng Ảnh và Video Muse Network."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._media_dir = Path(tempfile.mkdtemp(prefix="hana-live-fix-mp4-")).resolve()
        cls.mp4_1_bytes = _make_valid_mp4(cls._media_dir / "scene_1.mp4", color="navy").read_bytes()
        cls.mp4_2_bytes = _make_valid_mp4(cls._media_dir / "scene_2.mp4", color="darkgreen").read_bytes()

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls._media_dir, ignore_errors=True)

    def test_is_async_network_in_progress_and_mentions_main_chat_approval(self) -> None:
        """Nhận diện đúng các câu trạng thái bất đồng bộ và thẻ phê duyệt từ `image_2.png`, không bắt nhầm văn bản thường."""
        # Các cụm từ thật từ `image_2.png`
        dispatching_phrase = (
            "Đang chuyển việc cho cả 8 đệ cùng lúc duy nhé... "
            "Ảnh nào xong mình gửi ngay về đây ghi rõ Ảnh số mấy, không chờ đủ 8 ảnh."
        )
        approval_phrase = (
            "Ảnh số 8 xong rồi duy, đệ 8 vừa gửi về. "
            "File ảnh đang chờ duy bấm nhận trên thẻ phê duyệt ở chat chính..."
        )
        handoff_phrase = "Duy muốn mình chuyển sớm Ảnh số 1 sang đệ 4 ngay hay giữ Ảnh số 1 chờ đệ 1 xác nhận?"
        remaining_phrase = "Các ảnh còn lại đệ 3 đang tạo, xong mình gửi ngay về đây."
        approval_alt_phrase = "File video đang chờ bấm chấp nhận trên thẻ duyệt file ở chat chính."

        self.assertTrue(muse_network.is_async_network_in_progress(dispatching_phrase))
        self.assertFalse(muse_network.mentions_main_chat_approval(dispatching_phrase))

        self.assertTrue(muse_network.mentions_main_chat_approval(approval_phrase))
        self.assertTrue(muse_network.is_async_network_in_progress(approval_phrase))

        self.assertTrue(muse_network.is_async_network_in_progress(handoff_phrase))
        self.assertFalse(muse_network.mentions_main_chat_approval(handoff_phrase))

        self.assertTrue(muse_network.is_async_network_in_progress(remaining_phrase))
        self.assertFalse(muse_network.mentions_main_chat_approval(remaining_phrase))

        self.assertTrue(muse_network.mentions_main_chat_approval(approval_alt_phrase))
        self.assertTrue(muse_network.is_async_network_in_progress(approval_alt_phrase))

        # Câu đã hoàn tất / từ chối / văn bản thường -> đều phải trả False
        negative_cases = [
            "",
            "   ",
            "Ảnh số 4 xong rồi duy, đệ 4 vừa gửi về đây.",
            "Xin lỗi, tôi không thể tạo ảnh này vì vi phạm chính sách nội dung.",
            "I cannot generate images for this request.",
            "Chào bạn, hôm nay thời tiết rất đẹp.",
            "Tất cả ảnh đã hoàn tất và đã lưu xong.",
        ]
        for text in negative_cases:
            with self.subTest(text=text):
                self.assertFalse(muse_network.is_async_network_in_progress(text))
                self.assertFalse(muse_network.mentions_main_chat_approval(text))

    def test_generate_image_batch_waits_across_async_multiturn_polls_without_premature_exit(self) -> None:
        """Wave 3 ảnh: `working=False` suốt 4 poll đầu (0 ảnh), 4 poll giữa (chỉ Ảnh 2), poll 9 đủ Ảnh 1/2/3."""
        items = [
            (1, "Cảnh rừng bình minh sương sớm"),
            (2, "Cảnh biển hoàng hôn nắng vàng"),
            (3, "Cảnh núi tuyết mùa đông"),
        ]
        turn1_tail = (
            "Đang chuyển việc cho cả 3 đệ cùng lúc duy nhé... "
            "Ảnh nào xong mình gửi ngay về đây ghi rõ Ảnh số mấy, không chờ đủ 3 ảnh."
        )
        img2 = {
            "src": "https://cdn.muse.test/live_img_2.png",
            "w": 1280,
            "h": 720,
            "done": True,
            "label": "",
            "context": "Ảnh số 2 xong rồi duy, đệ 2 vừa gửi về đây.",
        }
        img1 = {
            "src": "https://cdn.muse.test/live_img_1.png",
            "w": 1280,
            "h": 720,
            "done": True,
            "label": "",
            "context": "Ảnh số 1 xong rồi duy, đệ 1 vừa gửi về đây.",
        }
        img3 = {
            "src": "https://cdn.muse.test/live_img_3.png",
            "w": 1280,
            "h": 720,
            "done": True,
            "label": "",
            "context": "Ảnh số 3 xong rồi duy, đệ 3 vừa gửi về đây.",
        }

        poll_empty_turn1 = {"found": True, "images": [], "videos": 0, "tail": turn1_tail}
        poll_only_img2 = {
            "found": True,
            "images": [img2],
            "videos": 0,
            "tail": turn1_tail + "\nẢnh số 2 xong rồi duy, đệ 2 vừa gửi về đây.",
        }
        poll_all_three = {
            "found": True,
            "images": [img2, img1, img3],
            "videos": 0,
            "tail": (
                turn1_tail
                + "\nẢnh số 2 xong rồi duy, đệ 2 vừa gửi về đây."
                + "\nẢnh số 1 xong rồi duy, đệ 1 vừa gửi về đây."
                + "\nẢnh số 3 xong rồi duy, đệ 3 vừa gửi về đây."
            ),
        }

        # Lần gọi 0 dùng cho snapshot `before_srcs` trước khi gửi; sau đó 4 poll trống + 4 poll 1 ảnh + poll 9 đủ 3 ảnh.
        responses = (
            [{"found": False, "images": [], "videos": 0, "tail": ""}]
            + [poll_empty_turn1] * 4
            + [poll_only_img2] * 4
            + [poll_all_three]
        )

        dispatched_indices: list[int] = []
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            browser = _FakeAsyncSideChatBrowser(Path(tmp) / "downloads", responses)
            with mock.patch.object(muse_image.time, "sleep", return_value=None):
                result = muse_image.generate_image_batch(
                    browser,
                    items,
                    agent_count=3,
                    aspect="16:9",
                    on_image_ready=lambda idx, _entry, _url: dispatched_indices.append(idx),
                    timeout=120,
                )

        self.assertFalse(result["send_uncertain"])
        self.assertEqual(set(result["matched"].keys()), {1, 2, 3})
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["unmatched"], [])
        self.assertEqual(dispatched_indices, [2, 1, 3])
        self.assertEqual(result["matched"][1]["worker"], "Đệ 1")
        self.assertEqual(result["matched"][2]["worker"], "Đệ 2")
        self.assertEqual(result["matched"][3]["worker"], "Đệ 3")
        # 1 lượt snapshot trước khi gửi + đủ 9 lượt poll trong vòng lặp chờ bất đồng bộ
        self.assertGreaterEqual(browser.driver.labeled_poll_count, 10)

    def test_muse_video_network_run_wave_waits_across_async_multiturn_polls(self) -> None:
        """Wave 2 video: `working=False` suốt 4 poll đầu (0 video), 4 poll giữa (chỉ Cảnh 1), poll 9 đủ Cảnh 1 & 2."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp).resolve()
            save_dir = root / "outputs"
            save_dir.mkdir(parents=True, exist_ok=True)
            store = Store(root / "studio.sqlite3")
            store.save_setting("output_folder", str(save_dir))
            store.add_account("vid-async@tuan89.site", "", 100)
            acc_id = store.snapshot()["accounts"][0]["id"]
            store.set_account(acc_id, "ready", "")

            store.enqueue(["Tiger running in sunrise forest", "Eagle soaring over mountain"], 1, uuid.uuid4().hex)
            jobs = sorted(store.snapshot()["jobs"], key=lambda j: j["ordinal"])

            turn1_tail = (
                "Đang chuyển việc cho cả 2 đệ cùng lúc duy nhé... "
                "Cảnh nào xong mình gửi ngay về đây ghi rõ Cảnh số mấy, không chờ đủ 2 video."
            )
            vid1 = {
                "index": 0,
                "key": "async-vid-1",
                "src": "https://cdn.muse.test/async_scene_1.mp4",
                "videoSrc": "https://cdn.muse.test/async_scene_1.mp4",
                "fiberUrls": [],
                "domUrls": [],
                "ready": True,
                "label": "scene_001.mp4",
                "context": "Đệ 1 | Cảnh số 1 xong rồi duy, đệ 1 vừa gửi về đây.",
            }
            vid2 = {
                "index": 1,
                "key": "async-vid-2",
                "src": "https://cdn.muse.test/async_scene_2.mp4",
                "videoSrc": "https://cdn.muse.test/async_scene_2.mp4",
                "fiberUrls": [],
                "domUrls": [],
                "ready": True,
                "label": "scene_002.mp4",
                "context": "Đệ 2 | Cảnh số 2 xong rồi duy, đệ 2 vừa gửi về đây.",
            }

            poll_turn1 = {
                "found": True,
                "videos": [],
                "tail": turn1_tail,
                "working": False,
                "quotaText": "",
                "alerts": "",
            }
            poll_scene1 = {
                "found": True,
                "videos": [vid1],
                "tail": turn1_tail + "\nCảnh số 1 xong rồi duy, đệ 1 vừa gửi về đây.",
                "working": False,
                "quotaText": "",
                "alerts": "",
            }
            poll_both = {
                "found": True,
                "videos": [vid1, vid2],
                "tail": (
                    turn1_tail
                    + "\nCảnh số 1 xong rồi duy, đệ 1 vừa gửi về đây."
                    + "\nCảnh số 2 xong rồi duy, đệ 2 vừa gửi về đây."
                ),
                "working": False,
                "quotaText": "",
                "alerts": "",
            }

            # 4 poll chưa có video + 4 poll mới có Cảnh 1 + poll 9 đủ Cảnh 1 & Cảnh 2 (tất cả `working=False`!).
            polls = [poll_turn1] * 4 + [poll_scene1] * 4 + [poll_both]
            browser = _FakeAsyncMainVideoBrowser(polls)
            runner = MuseVideoNetworkRunner(
                store,
                engine=None,
                data_dir=root,
                browser_factory=lambda _acc: browser,
            )
            runner.POLL_INTERVAL_SECONDS = 0.005

            def fake_fetch(url: str, **_kwargs):
                return (self.mp4_1_bytes, ".mp4") if "scene_1" in url else (self.mp4_2_bytes, ".mp4")

            try:
                with mock.patch.object(muse_network, "fetch_url_bytes", side_effect=fake_fetch):
                    outcome = runner._run_wave(jobs, agent_count=2, duration=5, aspect="16:9")

                self.assertEqual(outcome["status"], "done", outcome)
                self.assertEqual(len(outcome["done"]), 2, outcome)
                self.assertEqual(outcome["needs_review"], [])
                self.assertEqual(outcome["download_failed"], [])
                self.assertGreaterEqual(browser.driver.video_poll_count, 9)

                by_id = {j["id"]: j for j in store.snapshot()["jobs"]}
                for job in jobs:
                    row = by_id[job["id"]]
                    self.assertEqual(row["status"], "done", row)
                    self.assertTrue(row.get("output") and Path(row["output"]).is_file(), row)
                    ok, reason = muse_network.verify_media_file(row["output"], "video")
                    self.assertTrue(ok, reason)
            finally:
                runner.shutdown()


class _DummyApi:
    """API giả tối thiểu để khởi tạo `BatchImagesPage` độc lập trong kiểm thử bố cục Qt offscreen."""

    def get(self, _path, **_kwargs):
        return {"jobs": [], "settings": {}, "running": False}

    def post(self, _path, _body=None, **_kwargs):
        return {}


class _DummyWindow:
    """Cửa sổ giả tối thiểu đáp ứng hợp đồng `Page(window)`."""

    def __init__(self) -> None:
        self.api = _DummyApi()
        self.toasts: list[tuple[str, bool]] = []

    def toast(self, message: str, error: bool = False) -> None:
        self.toasts.append((str(message), bool(error)))

    def refresh(self) -> None:
        return None


@unittest.skipUnless(HAS_QT, "Chưa cài PySide6")
class BatchImagesPageLayoutTests(unittest.TestCase):
    """3. Kiểm thử bố cục `BatchImagesPage` offscreen ở độ phân giải `1280×720` không bị tràn/cắt nút."""

    def test_section_queue_buttons_and_filters_fit_inside_section_width_at_1280x720(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QPoint, QThreadPool
        from PySide6.QtWidgets import QApplication, QPushButton

        from hanaqt import theme
        from hanaqt.pages.batch_images import BatchImagesPage

        qapp = QApplication.instance() or QApplication([])
        prev_style = qapp.styleSheet()
        page = None
        try:
            qapp.setStyleSheet(theme.stylesheet("dark"))
            page = BatchImagesPage(_DummyWindow())
            page.resize(1280, 720)
            page.show()
            qapp.processEvents()
            if page.layout() is not None:
                page.layout().activate()
            qapp.processEvents()

            queue_panel = page.section_queue
            panel_w = queue_panel.width()
            self.assertGreater(panel_w, 0)
            self.assertLessEqual(page.splitter.width(), page.width())

            def assert_inside_queue(widget, name: str) -> tuple[int, int]:
                self.assertTrue(widget.isVisible(), f"{name} phải hiển thị")
                w = widget.width()
                h = widget.height()
                self.assertGreater(w, 0, f"{name} phải có chiều rộng > 0 (nhận {w})")
                self.assertGreater(h, 0, f"{name} phải có chiều cao > 0 (nhận {h})")
                pos = widget.mapTo(queue_panel, QPoint(0, 0))
                left = pos.x()
                right = left + w
                self.assertGreaterEqual(left, 0, f"{name} tràn mép trái ({left} < 0)")
                self.assertLessEqual(
                    right,
                    panel_w,
                    f"{name} tràn mép phải section_queue ({right} > {panel_w})",
                )
                return left, right

            _run_l, run_r = assert_inside_queue(page.queue_run_btn, "queue_run_btn")
            stop_l, _stop_r = assert_inside_queue(page.queue_stop_btn, "queue_stop_btn")
            self.assertLessEqual(run_r, stop_l, "queue_run_btn và queue_stop_btn không được chồng lấn")

            _retry_l, retry_r = assert_inside_queue(page.retry_failed_btn, "retry_failed_btn")
            del_l, del_r = assert_inside_queue(page.delete_selected_btn, "delete_selected_btn")
            clear_l, _clear_r = assert_inside_queue(page.clear_done_btn, "clear_done_btn")
            self.assertLessEqual(retry_r, del_l, "retry_failed_btn và delete_selected_btn không được chồng lấn")
            self.assertLessEqual(del_r, clear_l, "delete_selected_btn và clear_done_btn không được chồng lấn")

            # Bộ lọc trạng thái (`filter_tabs` và toàn bộ nút lọc con) phải nằm gọn trong `section_queue.width()`.
            assert_inside_queue(page.filter_tabs, "filter_tabs")
            filter_buttons = (
                list(page.filter_tabs.buttons.values())
                if hasattr(page.filter_tabs, "buttons") and isinstance(page.filter_tabs.buttons, dict)
                else page.filter_tabs.findChildren(QPushButton)
            )
            self.assertGreaterEqual(len(filter_buttons), 6)
            for idx, fbtn in enumerate(filter_buttons):
                assert_inside_queue(fbtn, f"filter_btn[{idx}:{fbtn.text().strip()}]")
        finally:
            if page is not None:
                page.on_hide()
                page.hide()
                page.deleteLater()
            qapp.setStyleSheet(prev_style)
            qapp.processEvents()
            QThreadPool.globalInstance().waitForDone(3000)
            qapp.processEvents()


class StrictWaveWaitAndUserConfirmTests(unittest.TestCase):
    """Kiểm thử chờ đủ N video/ảnh, không tự bấm xác nhận đổi đệ, và chỉ sang đợt mới khi đủ N/N."""

    def test_video_wave_waits_with_plain_text_and_never_auto_clicks_handoff(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            save_dir = root / "save"
            save_dir.mkdir(parents=True, exist_ok=True)
            mp4_bytes = _make_valid_mp4(root / "seed.mp4").read_bytes()

            store = Store(root / "studio.sqlite3")
            store.save_setting("output_folder", str(save_dir))
            store.add_account("strict@tuan89.site", "", 100)
            store.enqueue(["Scene one", "Scene two"], 1, uuid.uuid4().hex)
            jobs = sorted(store.snapshot()["jobs"], key=lambda j: j["ordinal"])

            # Phản hồi chữ bình thường (không khớp từ khóa async) + câu hỏi xác nhận đổi đệ ->
            # tool KHÔNG được thoát sau 6s và KHÔNG được tự bấm chọn đổi đệ thay người dùng.
            polls = [
                {"found": True, "videos": [], "tail": "OK đã nhận 2 cảnh.", "working": False, "quotaText": "", "alerts": ""},
                {"found": True, "videos": [], "tail": "OK đã nhận 2 cảnh.", "working": False, "quotaText": "", "alerts": ""},
                {"found": True, "videos": [], "tail": "OK đã nhận 2 cảnh.", "working": False, "quotaText": "", "alerts": ""},
                {
                    "found": True,
                    "videos": [],
                    "tail": "Duy muốn mình chuyển sớm Cảnh số 1 sang đệ 2 ngay, hay giữ chờ đệ 1 xác nhận?",
                    "working": False,
                    "quotaText": "",
                    "alerts": "",
                },
                {
                    "found": True,
                    "videos": [
                        {
                            "index": 0,
                            "key": "v1",
                            "src": "https://cdn.muse.test/v1.mp4",
                            "videoSrc": "https://cdn.muse.test/v1.mp4",
                            "fiberUrls": [],
                            "domUrls": [],
                            "ready": True,
                            "label": "scene_001.mp4",
                            "context": "Đệ 2 | Cảnh số 1 xong rồi",
                        },
                        {
                            "index": 1,
                            "key": "v2",
                            "src": "https://cdn.muse.test/v2.mp4",
                            "videoSrc": "https://cdn.muse.test/v2.mp4",
                            "fiberUrls": [],
                            "domUrls": [],
                            "ready": True,
                            "label": "scene_002.mp4",
                            "context": "Đệ 2 | Cảnh số 2 xong rồi",
                        },
                    ],
                    "tail": "Xong đủ 2 cảnh.",
                    "working": False,
                    "quotaText": "",
                    "alerts": "",
                },
            ]
            browser = _FakeAsyncMainVideoBrowser(polls)
            runner = MuseVideoNetworkRunner(store, engine=None, data_dir=root, browser_factory=lambda _a: browser)
            runner.POLL_INTERVAL_SECONDS = 0.005
            runner.STABLE_TICKS_DONE = 2
            try:
                with (
                    mock.patch.object(muse_network, "fetch_url_bytes", return_value=(mp4_bytes, ".mp4")),
                    mock.patch.object(muse_network, "click_network_handoff_choice") as spy_handoff,
                ):
                    outcome = runner._run_wave(jobs, agent_count=2, duration=30, aspect="9:16")

                self.assertEqual(outcome["status"], "done")
                self.assertEqual(len(outcome["done"]), 2)
                self.assertEqual(outcome["needs_review"], [])
                spy_handoff.assert_not_called()
            finally:
                runner.shutdown()

    def test_video_worker_loop_never_starts_wave_2_when_wave_1_incomplete(self) -> None:
        import time

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            save_dir = root / "save"
            save_dir.mkdir(parents=True, exist_ok=True)
            mp4_bytes = _make_valid_mp4(root / "seed.mp4").read_bytes()

            store = Store(root / "studio.sqlite3")
            store.save_setting("output_folder", str(save_dir))
            store.add_account("gate@tuan89.site", "", 100)
            store.enqueue(["Scene 1", "Scene 2", "Scene 3", "Scene 4"], 1, uuid.uuid4().hex)

            # Đợt 1 trả 2 thẻ video nhưng 1 thẻ không ghi rõ số -> mới tải xong 1/2 video (1 needs_review).
            # Vòng lặp TUYỆT ĐỐI không được sang Đợt 2 (Scene 3, Scene 4 phải giữ nguyên waiting!).
            polls = [
                {
                    "found": True,
                    "videos": [
                        {
                            "index": 0,
                            "key": "v1",
                            "src": "https://cdn.muse.test/w1_1.mp4",
                            "videoSrc": "https://cdn.muse.test/w1_1.mp4",
                            "fiberUrls": [],
                            "domUrls": [],
                            "ready": True,
                            "label": "s1.mp4",
                            "context": "Đệ 1 | Cảnh số 1",
                        },
                        {
                            "index": 1,
                            "key": "v2_nolabel",
                            "src": "https://cdn.muse.test/w1_unlabeled.mp4",
                            "videoSrc": "https://cdn.muse.test/w1_unlabeled.mp4",
                            "fiberUrls": [],
                            "domUrls": [],
                            "ready": True,
                            "label": "clip.mp4",
                            "context": "Đệ 2 hoàn tất",
                        },
                    ],
                    "tail": "Đã xong.",
                    "working": False,
                    "quotaText": "",
                    "alerts": "",
                }
            ]
            browsers_created = []

            def make_browser(_acc):
                b = _FakeAsyncMainVideoBrowser(polls)
                browsers_created.append(b)
                return b

            runner = MuseVideoNetworkRunner(store, engine=None, data_dir=root, browser_factory=make_browser)
            runner.POLL_INTERVAL_SECONDS = 0.005
            runner.STABLE_TICKS_DONE = 2
            try:
                with mock.patch.object(muse_network, "fetch_url_bytes", return_value=(mp4_bytes, ".mp4")):
                    runner.start_batch(agent_count=2, duration=30, aspect="9:16")
                    deadline = time.monotonic() + 10.0
                    while runner.is_running() and time.monotonic() < deadline:
                        time.sleep(0.02)
                self.assertFalse(runner.is_running())
                self.assertEqual(len(browsers_created), 1, "Không được mở đợt 2 khi đợt 1 chưa đủ 2/2 video!")
                jobs_by_ord = {j["ordinal"]: j for j in store.snapshot()["jobs"]}
                self.assertEqual(jobs_by_ord[0]["status"], "done")
                self.assertEqual(jobs_by_ord[1]["status"], "needs_review")
                self.assertEqual(jobs_by_ord[2]["status"], "waiting")
                self.assertEqual(jobs_by_ord[3]["status"], "waiting")
            finally:
                runner.shutdown()

    def test_image_worker_loop_never_starts_wave_2_when_wave_1_incomplete(self) -> None:
        import time
        from runner.batch_image_engine import BatchImageEngine
        from runner.batch_image_store import BatchImageStore

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            save_dir = root / "save"
            save_dir.mkdir(parents=True, exist_ok=True)
            store = Store(root / "studio.sqlite3")
            store.add_account("imggate@tuan89.site", "", 100)
            bstore = BatchImageStore(store)
            bstore.save_settings({"save_dir": str(save_dir), "agent_count": 2, "aspect": "16:9"})
            bstore.enqueue(["Ảnh A", "Ảnh B", "Ảnh C", "Ảnh D"])

            waves_called = []

            def fake_batch(browser, items, *args, **kwargs):
                waves_called.append(list(items))
                return {
                    "send_uncertain": False,
                    "chat_url": "https://muse.ai/thread/partial",
                    "matched": {1: {"src": _make_png_data_url(), "worker": "Đệ 1"}},
                    "unmatched": [{"src": "https://cdn.muse.test/x.png", "label": "Ảnh", "reason": "Không rõ số (cần kiểm tra)"}],
                    "missing": [2],
                    "duplicate_indices": [],
                    "main_quota": False,
                    "quota_error": "",
                    "subagent_notes": [],
                }

            class _DummyBrowser:
                downloads = root / "dl"

                def open_side_chat(self):
                    return True

            eng = BatchImageEngine(
                store, video_engine=None, data_dir=root, images=bstore, browser_factory=lambda _a: _DummyBrowser()
            )
            try:
                with mock.patch.object(muse_image, "generate_image_batch", side_effect=fake_batch):
                    eng.start(agent_count=2)
                    deadline = time.monotonic() + 10.0
                    while eng.snapshot()["running"] and time.monotonic() < deadline:
                        time.sleep(0.02)
                self.assertEqual(len(waves_called), 1, "Không được mở đợt ảnh 2 khi đợt 1 chưa tải đủ 2/2 ảnh!")
                jobs = bstore.list_jobs()
                self.assertEqual(jobs[0]["status"], "done")
                self.assertEqual(jobs[1]["status"], "needs_review")
                self.assertEqual(jobs[2]["status"], "waiting")
                self.assertEqual(jobs[3]["status"], "waiting")
            finally:
                eng.shutdown()


if __name__ == "__main__":
    unittest.main()
