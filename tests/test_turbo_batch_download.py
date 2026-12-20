"""Regression & performance tests for Turbo Batch Video Generation & Instant Download (Playwright + Engine)."""
from __future__ import annotations

import copy
import os
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from runner.automation import is_playwright_available
from runner.engine import Engine
from runner.muse import MuseBrowser, valid_mp4
from runner.playwright_driver import chrome_executable, ensure_playwright_driver
from runner.store import Store
from runner.video_tools import ffmpeg
from runner.video_tools import run as run_ffmpeg


def _synthesize_mp4(target: Path, *, color: str = "navy") -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    proc = run_ffmpeg(
        [
            ffmpeg(),
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=320x180:d=0.6:r=12",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(target),
        ],
        timeout=30,
    )
    if proc.returncode != 0 or not target.is_file():
        raise RuntimeError(f"Failed to synthesize MP4: {proc.stderr}")
    return target


class _MuseCardFixtureServer:
    """Loopback HTTP server mimicking a Muse chat card with preload=none (duration=NaN) and overflow menu."""

    def __init__(self, mp4_a: bytes, mp4_b: bytes):
        self.mp4_a = mp4_a
        self.mp4_b = mp4_b
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_GET(self):
                if self.path.startswith("/media_a.mp4"):
                    self._serve_mp4(outer.mp4_a, "muse_scene_a.mp4")
                    return
                if self.path.startswith("/media_b.mp4"):
                    self._serve_mp4(outer.mp4_b, "muse_scene_b.mp4")
                    return
                slot = "b" if "slot=b" in self.path else "a"
                popup = "1" if "popup=1" in self.path else "0"
                html = f"""<!DOCTYPE html>
<html lang="vi">
<head><meta charset="utf-8"><title>Muse Fixture {slot}</title></head>
<body>
  <div role="log" aria-label="Tin nhắn chat">
    <div class="turn-wrap" data-message-turn-id="turn-{slot}">
      <div class="card-host">
        <div data-testid="hatch-chat-attachment-presentation-video" id="card-{slot}">
          <video id="vid-{slot}" preload="none" poster="data:image/gif;base64,R0lGODlhAQABAAAAACw="></video>
        </div>
        <button type="button" id="menu-btn" aria-label="Tùy chọn khác">···</button>
      </div>
    </div>
  </div>
  <div id="menu-portal"></div>
  <script>
    const vid = document.getElementById('vid-{slot}');
    // Simulate background-tab / preload=none <video> whose duration remains NaN indefinitely:
    Object.defineProperty(vid, 'duration', {{ get: () => NaN }});
    document.getElementById('menu-btn').addEventListener('click', () => {{
      const portal = document.getElementById('menu-portal');
      portal.innerHTML = '';
      const item = document.createElement('a');
      item.setAttribute('role', 'menuitem');
      item.setAttribute('aria-label', 'Tải xuống');
      item.href = '/media_{slot}.mp4';
      item.setAttribute('download', 'muse_scene_{slot}.mp4');
      if ('{popup}' === '1') item.setAttribute('target', '_blank');
      item.textContent = 'Tải xuống';
      portal.appendChild(item);
    }});
  </script>
</body>
</html>""".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)

            def _serve_mp4(self, payload: bytes, filename: str):
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def _playwright_chrome_ready() -> bool:
    return bool(is_playwright_available() and ensure_playwright_driver() and chrome_executable())


class TurboBatchDownloadUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.sample_mp4 = _synthesize_mp4(self.root / "fixture_a.mp4", color="navy")

    def tearDown(self):
        self.tmp.cleanup()

    def test_playwright_new_chat_reuses_spa_without_full_reload(self):
        b = MuseBrowser.__new__(MuseBrowser)
        b.phase = lambda _msg: None
        b.side_chat = False

        class FakeBox:
            def is_displayed(self):
                return True

        class FakePlaywrightDriver:
            engine_id = "playwright"

            def __init__(self, has_turns: bool):
                self.current_url = "https://muse.ai/t/existing"
                self.has_turns = has_turns
                self.visited: list[str] = []
                self.new_chat_clicks = 0

            def get(self, url: str):
                self.visited.append(url)
                self.current_url = url

            def execute_script(self, script: str, *args):
                if "data-message-turn-id" in script:
                    return int(self.has_turns)
                if "want = new Set" in script and args:
                    sel = str(args[0])
                    if "textbox" in sel:
                        return FakeBox()
                    return None
                if "cuộc trò chuyện mới" in script.lower() or "new chat" in script.lower():
                    self.new_chat_clicks += 1
                    self.has_turns = False
                    return True
                return None

        # Case 1: Already on an empty Muse chat -> 0 driver.get reloads, 0 clicks
        drv_empty = FakePlaywrightDriver(has_turns=False)
        b.driver = drv_empty
        b.new_chat()
        self.assertEqual(drv_empty.visited, [])
        self.assertEqual(drv_empty.new_chat_clicks, 0)

        # Case 2: Existing conversation turns -> clicks JS_NEW_CHAT in-place with 0 driver.get reloads
        drv_turns = FakePlaywrightDriver(has_turns=True)
        b.driver = drv_turns
        b.new_chat()
        self.assertEqual(drv_turns.visited, [])
        self.assertEqual(drv_turns.new_chat_clicks, 1)

    def test_direct_https_video_fetch_fallback_when_menu_missing(self):
        b = MuseBrowser.__new__(MuseBrowser)
        b.phase = lambda _msg: None
        b.downloads = self.root / "dl_direct"
        b.downloads.mkdir(parents=True, exist_ok=True)
        b.router = None
        mp4_bytes = self.sample_mp4.read_bytes()

        class FakeCard:
            tag_name = "video"

            def get_attribute(self, name):
                if name == "currentSrc":
                    return "https://cdn.muse.ai/videos/clip_fast.mp4?token=xyz"
                return ""

            def find_elements(self, *_args):
                return []

            def find_element(self, *_args):
                raise LookupError("no parent menu")

        class FakeDriver:
            engine_id = "playwright"

            def __init__(self):
                self.fetched_urls: list[str] = []

            def execute_cdp_cmd(self, *_args, **_kwargs):
                return {}

            def execute_script(self, script: str, *_args):
                if "hasMenu" in script:
                    return {
                        "hasMenu": False,
                        "videoSrc": "https://cdn.muse.ai/videos/clip_fast.mp4?token=xyz",
                        "durationOk": False,
                    }
                if "c.querySelector" in script:
                    return "https://cdn.muse.ai/videos/clip_fast.mp4?token=xyz"
                return None

            def fetch_url_to_file(self, url: str, dest: Path, **_kwargs) -> bool:
                if not str(url).startswith("https://"):
                    return False
                self.fetched_urls.append(url)
                Path(dest).write_bytes(mp4_bytes)
                return True

        b.driver = FakeDriver()
        # Non-https URLs must always be ignored by _try_direct_video_fetch
        self.assertIsNone(b._try_direct_video_fetch("http://insecure.example/video.mp4"))
        self.assertIsNone(b._try_direct_video_fetch("blob:https://muse.ai/1234"))

        started = time.monotonic()
        out = b.download_card(FakeCard(), set(), automatic=True)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.0)
        self.assertTrue(valid_mp4(out))
        self.assertEqual(len(b.driver.fetched_urls), 1)

    def test_engine_supervise_burst_dispatches_multiple_accounts_simultaneously(self):
        store = Store(self.root / "burst.sqlite3")
        for idx in range(3):
            store.add_account(f"acc{idx}@example.com", "", 10)
        for acc in store.snapshot()["accounts"]:
            store.set_account(acc["id"], "ready")
        out_dir = self.root / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        store.save_setting("output_folder", str(out_dir))
        store.enqueue([f"Cinematic shot {idx}" for idx in range(3)], 1, uuid.uuid4().hex)

        engine = Engine(store, self.root / "data")
        engine.max_parallel = max(engine.max_parallel, 3)
        start_times: list[float] = []
        lock = threading.Lock()
        all_started = threading.Event()

        def fast_work(job, account, headless, target, automatic):
            with lock:
                start_times.append(time.monotonic())
                if len(start_times) == 3:
                    all_started.set()
            time.sleep(0.05)
            out_file = self.root / "out" / f"{job['id']}.mp4"
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_bytes(self.sample_mp4.read_bytes())
            store.finish(job["id"], output=str(out_file))
            engine.changed.set()

        engine.work = fast_work
        try:
            engine.start(3, False)
            self.assertTrue(all_started.wait(timeout=2.0), "All 3 accounts should burst-start immediately")
            spread = max(start_times) - min(start_times)
            self.assertLess(spread, 0.35, f"Expected burst parallel dispatch, got spread={spread:.3f}s")
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if all(j["status"] == "done" for j in store.snapshot()["jobs"]):
                    break
                time.sleep(0.05)
            self.assertTrue(all(j["status"] == "done" for j in store.snapshot()["jobs"]))
        finally:
            engine.shutdown()

    def test_set_all_account_threads_scales_single_account_to_parallel_tabs_and_fast_stitch(self):
        from runner.video_tools import probe, stitch

        store = Store(self.root / "tabs_scale.sqlite3")
        store.add_account("solo@example.com", "", 50)
        acc = store.snapshot()["accounts"][0]
        store.set_account(acc["id"], "ready")
        store.enqueue(["Shot 1", "Shot 2", "Shot 3"], 1, uuid.uuid4().hex)

        # Studio /api/start applies tabs_per_account=3 so even 1 single Muse account runs 3 parallel tabs!
        self.assertEqual(store.set_all_account_threads(3), 1)
        with self.assertRaises(ValueError):
            store.set_all_account_threads(6)

        j1, _ = store.claim(1)
        store.submitting(j1["id"])
        j2, _ = store.claim(1)
        self.assertIsNotNone(j2)
        store.submitting(j2["id"])
        j3, _ = store.claim(1)
        self.assertIsNotNone(j3)
        store.submitting(j3["id"])
        self.assertEqual(store.snapshot()["accounts"][0]["jobs_running"], 3)

        # Verify fast lossless stream-copy stitch on two uniform H.264 + AAC clips
        clip1 = self.root / "u1.mp4"
        clip2 = self.root / "u2.mp4"
        for target, col in ((clip1, "navy"), (clip2, "darkgreen")):
            proc = run_ffmpeg(
                [
                    ffmpeg(), "-hide_banner", "-y",
                    "-f", "lavfi", "-i", f"color=c={col}:s=320x180:d=1.0:r=15",
                    "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                    "-shortest", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "128k", str(target),
                ],
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0)
        joined = stitch([clip1, clip2], self.root / "joined_fast.mp4", size=(320, 180))
        info = probe(joined)
        self.assertEqual((info["width"], info["height"], info["audio"]), (320, 180, True))
        self.assertAlmostEqual(info["duration"], 2.0, delta=0.35)


@unittest.skipUnless(_playwright_chrome_ready(), "Playwright + Chrome required for live browser download tests")
class TurboPlaywrightBrowserDownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.mp4_a = _synthesize_mp4(self.root / "src_a.mp4", color="navy").read_bytes()
        self.mp4_b = _synthesize_mp4(self.root / "src_b.mp4", color="darkred").read_bytes()

    def tearDown(self):
        self.tmp.cleanup()

    def test_download_card_with_nan_duration_completes_under_4_seconds_and_supports_parallel_tabs(self):
        with _MuseCardFixtureServer(self.mp4_a, self.mp4_b) as srv:
            browser = MuseBrowser(
                profile=self.root / "pw_profile",
                downloads=self.root / "dl_default",
                headless=True,
            )
            try:
                self.assertEqual(browser.engine_name, "playwright")
                # 1. Single-tab download_card with video.duration === NaN AND another account's .crdownload in same folder!
                dl_single = self.root / "dl_single"
                dl_single.mkdir(parents=True, exist_ok=True)
                # Simulate another parallel account still downloading in the shared output_folder:
                decoy_partial = dl_single / "other_account_inflight.mp4.crdownload"
                decoy_partial.write_bytes(b"partial-inflight")
                browser.set_download_directory(dl_single)
                browser.driver.get(f"{srv.base_url}/?slot=a")
                cards = browser.video_cards()
                self.assertEqual(len(cards), 1)
                t0 = time.monotonic()
                saved = browser.download_card(cards[0], set(), automatic=True)
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 4.0, f"download_card took {elapsed:.2f}s (must not block on other tab's .crdownload)")
                self.assertEqual(saved.parent.resolve(), dl_single.resolve())
                self.assertTrue(valid_mp4(saved))
                self.assertEqual(saved.read_bytes(), self.mp4_a)

                # 1b. Verify single-IPC fill_multiline_fast on contenteditable composer (<0.5s for 6-line prompt)
                browser.driver.execute_script(
                    "const d=document.createElement('div'); d.id='ce-box'; d.contentEditable='true'; "
                    "d.setAttribute('role','textbox'); d.setAttribute('aria-label','Nhắn tin'); document.body.appendChild(d);"
                )
                ce_box = browser.composer()
                self.assertIsNotNone(ce_box)
                multi_prompt = "\n".join([f"{i}. Shot beat {i} over misty mountain ridge." for i in range(1, 7)])
                t_fill = time.monotonic()
                self.assertTrue(browser.driver.fill_multiline_fast(ce_box, multi_prompt))
                self.assertLess(time.monotonic() - t_fill, 1.0)
                entered = browser.driver.execute_script("return arguments[0].innerText || arguments[0].textContent", ce_box)
                for i in range(1, 7):
                    self.assertIn(f"Shot beat {i}", entered)

                # 2. Multi-tab parallel downloads into isolated per-tab folders (including popup target=_blank)
                self.assertTrue(Engine.attach_router(browser))
                dir_a = self.root / "job_tab_a"
                dir_b = self.root / "job_tab_b"
                results: dict[str, Path] = {}
                errors: list[Exception] = []
                barrier = threading.Barrier(2)

                def run_tab(key: str, slot: str, popup: int, folder: Path):
                    browser.router.acquire()
                    try:
                        view = copy.copy(browser)
                        view.phase = lambda _m: None
                        view.driver.get(f"{srv.base_url}/?slot={slot}&popup={popup}")
                        found = view.video_cards()
                        assert len(found) == 1
                        view.set_download_directory(folder)
                        barrier.wait(timeout=10.0)
                        results[key] = view.download_card(found[0], set(), automatic=True)
                    except Exception as exc:  # noqa: BLE001
                        errors.append(exc)
                    finally:
                        browser.router.release()

                t_a = threading.Thread(target=run_tab, args=("a", "a", 0, dir_a))
                t_b = threading.Thread(target=run_tab, args=("b", "b", 1, dir_b))
                t_a.start()
                t_b.start()
                t_a.join(timeout=15.0)
                t_b.join(timeout=15.0)

                self.assertEqual(errors, [])
                self.assertIn("a", results)
                self.assertIn("b", results)
                self.assertEqual(results["a"].parent.resolve(), dir_a.resolve())
                self.assertEqual(results["b"].parent.resolve(), dir_b.resolve())
                self.assertEqual(results["a"].read_bytes(), self.mp4_a)
                self.assertEqual(results["b"].read_bytes(), self.mp4_b)
            finally:
                browser.close()

    def test_event_driven_push_and_network_mp4_interception_zero_click_generate(self):
        from runner.playwright_driver import _extract_mp4_urls_from_text, _is_safe_direct_media_url

        # 1. Verify secure MP4 URL extraction, HD priority, and SSRF protection
        self.assertTrue(_is_safe_direct_media_url("https://scontent.xx.fbcdn.net/v/clip.mp4?token=1", "https://muse.ai/"))
        self.assertFalse(_is_safe_direct_media_url("http://insecure.example/clip.mp4", "https://muse.ai/"))
        self.assertFalse(_is_safe_direct_media_url("https://169.254.169.254/latest/clip.mp4", "https://muse.ai/"))
        self.assertFalse(_is_safe_direct_media_url("https://127.0.0.1/clip.mp4", "https://muse.ai/"))
        self.assertFalse(_is_safe_direct_media_url("http://127.0.0.1:9999/clip.mp4", "https://muse.ai/"))
        self.assertTrue(_is_safe_direct_media_url("http://127.0.0.1:9999/clip.mp4", "http://127.0.0.1:9999/chat"))

        sample_graphql = (
            r'{"data":{"sticker":"https:\/\/cdn.muse.ai\/sticker\/fun.mp4",'
            r'"sd_src":"https:\/\/cdn.muse.ai\/video\/low_360p.mp4?a=1\u0026b=2",'
            r'"browser_native_hd_url":"https:\/\/cdn.muse.ai\/video\/master_1080p.mp4?a=1\u0026hd=1"}}'
        )
        extracted = _extract_mp4_urls_from_text(sample_graphql, "https://muse.ai/")
        self.assertEqual(
            extracted,
            [
                "https://cdn.muse.ai/video/low_360p.mp4?a=1&b=2",
                "https://cdn.muse.ai/video/master_1080p.mp4?a=1&hd=1",
            ],
        )

        # 2. Live Chrome end-to-end test: MutationObserver 0ms wakeup + GraphQL MP4 interception + 0-click direct stream download
        mp4_sd = self.mp4_a
        mp4_hd = self.mp4_b

        class PushSpaHandler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_GET(self):
                if self.path.startswith("/preview_sd.mp4"):
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Length", str(len(mp4_sd)))
                    self.end_headers()
                    self.wfile.write(mp4_sd)
                    return
                if self.path.startswith("/generated_hd.mp4"):
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Length", str(len(mp4_hd)))
                    self.end_headers()
                    self.wfile.write(mp4_hd)
                    return
                if self.path.startswith("/api/graphql_render"):
                    origin = f"http://127.0.0.1:{self.server.server_address[1]}".replace("/", r"\/")
                    payload = (
                        '{"data":{"video_attachment":{'
                        f'"sd_src":"{origin}\\/preview_sd.mp4?q=sd",'
                        f'"browser_native_hd_url":"{origin}\\/generated_hd.mp4?q=hd\\u0026ok=1"'
                        "}}}"
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                # Note: NO overflow menu button (···) at all and <video> has NO src attribute!
                # Only Network Response MP4 Interception + MutationObserver push can complete 0-click download.
                page = b"""<!DOCTYPE html>
<html lang="vi">
<head><meta charset="utf-8"><title>Muse Push SPA</title></head>
<body>
  <div role="log" aria-label="Tin nh\xe1\xba\xafn chat" id="chat-log"></div>
  <form id="chat-form">
    <textarea aria-label="Nh\xe1\xba\xafn tin" id="composer"></textarea>
  </form>
  <script>
    const box = document.getElementById('composer');
    const log = document.getElementById('chat-log');
    let seq = 0;
    box.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' && !ev.shiftKey) {
        ev.preventDefault();
        const promptText = box.value;
        box.value = '';
        seq += 1;
        const userTurn = document.createElement('div');
        userTurn.setAttribute('data-message-turn-id', 'u-' + seq);
        userTurn.setAttribute('data-message-role', 'user');
        const p = document.createElement('p');
        p.textContent = promptText;
        userTurn.appendChild(p);
        log.appendChild(userTurn);
        setTimeout(async () => {
          await fetch('/api/graphql_render?turn=' + seq);
          const botTurn = document.createElement('div');
          botTurn.setAttribute('data-message-turn-id', 'a-' + seq);
          botTurn.setAttribute('data-message-role', 'assistant');
          const card = document.createElement('div');
          card.setAttribute('data-testid', 'hatch-chat-attachment-presentation-video');
          const vid = document.createElement('video');
          vid.setAttribute('preload', 'none');
          Object.defineProperty(vid, 'duration', { get: () => NaN });
          card.appendChild(vid);
          botTurn.appendChild(card);
          log.appendChild(botTurn);
        }, 90);
      }
    });
  </script>
</body>
</html>"""
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), PushSpaHandler)
        srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_thread.start()
        base_url = f"http://127.0.0.1:{httpd.server_address[1]}"
        browser = MuseBrowser(
            profile=self.root / "pw_push_profile",
            downloads=self.root / "dl_push",
            headless=True,
        )
        try:
            self.assertTrue(Engine.attach_router(browser))
            browser.driver.get(f"{base_url}/")
            # Verify MutationObserver wakes wait_for_page_push in <0.6s (instead of waiting full 3.0s timeout)
            browser.driver.clear_page_push()
            browser.driver.execute_script(
                "setTimeout(() => { const s = document.createElement('span'); s.textContent = 'mut'; document.body.appendChild(s); }, 60);"
            )
            t_mut = time.monotonic()
            self.assertTrue(browser.driver.wait_for_page_push(timeout_s=3.0))
            self.assertLess(time.monotonic() - t_mut, 0.6)

            # End-to-end fallback generate() via GraphQL MP4 interception + MutationObserver wakeup when ··· menu is absent
            submitted_marks: list[int] = []
            t_gen = time.monotonic()
            out_video = browser.generate(
                "Golden eagle soaring over dramatic misty canyon at sunrise. Aspect ratio 16:9, duration 8 seconds.",
                "job_push_1",
                lambda: submitted_marks.append(1),
                automatic=True,
                timeout=10,
            )
            gen_elapsed = time.monotonic() - t_gen
            self.assertEqual(submitted_marks, [1])
            self.assertLess(gen_elapsed, 3.0, f"Expected fast fallback generate+download, took {gen_elapsed:.2f}s")
            self.assertTrue(valid_mp4(out_video))
            self.assertEqual(out_video.read_bytes(), mp4_hd, "Should prioritize HD stream URL from GraphQL response")
        finally:
            browser.close()
            httpd.shutdown()
            httpd.server_close()

    def test_three_tabs_concurrent_luu_button_in_shared_folder_without_stealing(self):
        mp4_c = _synthesize_mp4(self.root / "src_c.mp4", color="darkgreen").read_bytes()
        payloads = {"0": self.mp4_a, "1": self.mp4_b, "2": mp4_c}

        class CometLuuServerHandler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_GET(self):
                for slot, data in payloads.items():
                    if self.path.startswith(f"/dl_{slot}.mp4"):
                        self.send_response(200)
                        self.send_header("Content-Type", "video/mp4")
                        # All 3 tabs intentionally download with the EXACT SAME suggested filename "muse_video.mp4"
                        self.send_header("Content-Disposition", 'attachment; filename="muse_video.mp4"')
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                slot = "0"
                for k in ("0", "1", "2"):
                    if f"slot={k}" in self.path:
                        slot = k
                html = f"""<!DOCTYPE html>
<html lang="vi">
<head><meta charset="utf-8"><title>Muse New Lưu UI {slot}</title></head>
<body>
  <div role="log" aria-label="Tin nhắn chat">
    <div class="msg-row" id="row-{slot}" data-message-turn-id="turn-{slot}">
      <div class="card-wrap">
        <div data-testid="hatch-chat-attachment-presentation-video" id="card-{slot}">
          <video preload="none"></video>
        </div>
        <div id="hover-toolbar" style="display:inline-block"></div>
      </div>
    </div>
  </div>
  <div id="comet-portal"></div>
  <script>
    const row = document.getElementById('row-{slot}');
    const toolbar = document.getElementById('hover-toolbar');
    const portal = document.getElementById('comet-portal');
    let mounted = false;
    const showToolbar = () => {{
      if (mounted) return;
      mounted = true;
      toolbar.innerHTML = `
        <button type="button" aria-label="Bày tỏ cảm xúc">☺</button>
        <button type="button" aria-label="Chia sẻ">📤</button>
        <button type="button" id="more-dots" aria-label="Tuỳ chọn khác">···</button>
      `;
      document.getElementById('more-dots').addEventListener('click', () => {{
        portal.innerHTML = `
          <div style="position:fixed; top:120px; left:180px; z-index:999; background:#fff; padding:10px; border-radius:12px;">
            <div>Hôm nay lúc 20:58</div>
            <div role="button" tabindex="0" id="reply-btn">Trả lời</div>
            <div role="button" tabindex="0" id="save-luu-btn">Lưu</div>
          </div>
        `;
        document.getElementById('save-luu-btn').addEventListener('click', () => {{
          const a = document.createElement('a');
          a.href = '/dl_{slot}.mp4';
          a.download = 'muse_video.mp4';
          document.body.appendChild(a);
          a.click();
          a.remove();
        }});
      }});
    }};
    row.addEventListener('mouseenter', showToolbar);
    row.addEventListener('mouseover', showToolbar);
    row.addEventListener('pointerenter', showToolbar);
  </script>
</body>
</html>""".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), CometLuuServerHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base_url = f"http://127.0.0.1:{httpd.server_address[1]}"
        shared_out = self.root / "shared_3tab_out"
        shared_out.mkdir(parents=True, exist_ok=True)
        browser = MuseBrowser(
            profile=self.root / "pw_3tab_luu_profile",
            downloads=shared_out,
            headless=True,
        )
        try:
            self.assertTrue(Engine.attach_router(browser))
            results: dict[int, Path] = {}
            errors: list[Exception] = []
            ready_barrier = threading.Barrier(3)
            tab0_done = threading.Event()

            def worker(idx: int):
                browser.router.acquire()
                try:
                    tab = copy.copy(browser)
                    tab.phase = lambda _m: None
                    tab.set_download_directory(shared_out)
                    tab.driver.get(f"{base_url}/?slot={idx}")
                    files_before = set(shared_out.iterdir())
                    ready_barrier.wait(timeout=10.0)
                    # Tab 0 finishes first and writes into shared_out BEFORE Tabs 1 & 2 enter download_card!
                    # Previously Tabs 1 & 2 saw Tab 0's file not in files_before, skipped clicking Lưu, and stole Tab 0's file!
                    if idx > 0:
                        tab0_done.wait(timeout=10.0)
                    cards = tab.video_cards()
                    assert len(cards) == 1
                    saved = tab.download_card(cards[0], files_before, automatic=True)
                    results[idx] = saved
                    if idx == 0:
                        tab0_done.set()
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)
                    if idx == 0:
                        tab0_done.set()
                finally:
                    browser.router.release()

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=20.0)

            self.assertEqual(errors, [])
            self.assertEqual(set(results.keys()), {0, 1, 2})
            self.assertEqual(len({results[0].resolve(), results[1].resolve(), results[2].resolve()}), 3)
            for i in range(3):
                self.assertTrue(results[i].is_file())
                self.assertTrue(valid_mp4(results[i]))
            self.assertEqual(results[0].read_bytes(), self.mp4_a)
            self.assertEqual(results[1].read_bytes(), self.mp4_b)
            self.assertEqual(results[2].read_bytes(), mp4_c)
        finally:
            browser.close()
            httpd.shutdown()
            httpd.server_close()


class DownloadRetryAndReloadTests(unittest.TestCase):
    def test_defaults_use_10s_retry_and_reload_until_downloaded(self):
        from runner.muse import MuseFailure

        self.assertEqual(MuseBrowser.DOWNLOAD_RETRY_WAIT, 10.0)
        self.assertEqual(Engine.chase_wait, 10)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dl_dir = root / "dl"
            sample = _synthesize_mp4(root / "sample.mp4")

            b = MuseBrowser.__new__(MuseBrowser)
            b.downloads = dl_dir
            dl_dir.mkdir(parents=True, exist_ok=True)
            b.phase = lambda _msg: None
            b.headless = True
            b.DOWNLOAD_RETRY_WAIT = 0.02
            b.DOWNLOAD_MAX_CYCLES = 5

            events: list[str] = []
            card1, card2, card3 = object(), object(), object()

            class ReloadDriver:
                engine_id = "playwright"

                def refresh(self):
                    events.append("refresh")

                def clear_page_media_urls(self):
                    events.append("clear_media")

                def mark_page_media_baseline(self):
                    events.append("mark_baseline")

                def execute_script(self, script, *args):
                    return True

            b.driver = ReloadDriver()
            b.video_cards = lambda: [card1] if events.count("refresh") == 0 else ([card2] if events.count("refresh") == 1 else [card3])

            attempts: list[object] = []

            def fake_once(card, files_before, automatic=True, marker=None, wait_timeout=10.0, retry=False):
                attempts.append(card)
                if len(attempts) < 3:
                    raise MuseFailure("Chưa tải xong video.", pending=True)
                out = dl_dir / "done.mp4"
                out.write_bytes(sample.read_bytes())
                return out

            b._download_card_once = fake_once
            result = b.download_card(card1, set(), automatic=True, marker="scene 1")
            self.assertEqual(result.name, "done.mp4")
            self.assertEqual(attempts, [card1, card2, card3])
            self.assertEqual(events.count("refresh"), 2)  # reloaded twice on failures, stopped immediately when done


if __name__ == "__main__":
    unittest.main()
