"""Unit, Integration, Live Browser, UI & Benchmark tests for Smart Media Download Engine V2 and Muse Auto-Send."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from runner.automation import is_playwright_available
from runner.engine import Engine
from runner.muse import MuseBrowser
from runner.playwright_driver import (
    _extract_mp4_urls_from_text,
    _looks_like_mp4_url,
    chrome_executable,
)
from runner.smart_download import (
    GoogleFlowMediaAdapter,
    GoogleVeoApiMediaAdapter,
    MediaDetectionEngine,
    MuseMediaAdapter,
    SmartDownloadRequest,
    SmartMediaDownloadEngine,
    probe_and_verify_video,
)
from runner.store import Store
from runner.video_tools import ffmpeg


def _playwright_chrome_ready() -> bool:
    try:
        return bool(is_playwright_available() and chrome_executable())
    except Exception:
        return False


def _generate_valid_mp4(path: Path, *, duration_s: float = 1.2, min_bytes: int = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            ffmpeg(),
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=640x360:rate=24:duration={duration_s}",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100",
            "-shortest",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(path),
        ],
        capture_output=True,
        timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg sample generation failed: {proc.stderr.decode('utf-8', 'ignore')}")
    if min_bytes > 0 and path.stat().st_size < min_bytes:
        # Append a valid ISO-BMFF `free` padding box so Range parallel downloader (>1 MB) exercises multi-stream chunks!
        cur = path.stat().st_size
        pad_payload = max(16, min_bytes - cur)
        box_total = 8 + pad_payload
        free_box = box_total.to_bytes(4, "big") + b"free" + (os.urandom(min(4096, pad_payload)) * ((pad_payload // 4096) + 1))[:pad_payload]
        with path.open("ab") as fh:
            fh.write(free_box)
    return path


def _generate_valid_webm(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            ffmpeg(),
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=darkslateblue:s=320x180:d=0.8:r=15",
            "-c:v",
            "libvpx",
            "-b:v",
            "256k",
            str(path),
        ],
        capture_output=True,
        timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg webm generation failed: {proc.stderr.decode('utf-8', 'ignore')}")
    return path


class SmartDownloadUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hana-smart-dl-unit-"))
        self.mp4 = _generate_valid_mp4(self.tmp / "sample.mp4", duration_s=1.0)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_media_detection_engine_formats_scoring_ssrf_and_redaction(self) -> None:
        # 1. MP4, WEBM, HLS, Blob classification
        c_mp4 = MediaDetectionEngine.build_candidate(
            "https://video.xx.fbcdn.net/v/t42.1790-2/hd_1080p_clip.mp4?access_token=SECRET123&oe=abc",
            source="react_fiber",
            task_id="job-1",
            base_score=180,
        )
        self.assertIsNotNone(c_mp4)
        assert c_mp4 is not None
        self.assertEqual(c_mp4.media_format, "mp4")
        self.assertEqual(c_mp4.mime_type, "video/mp4")
        self.assertNotIn("SECRET123", c_mp4.redacted_url)

        c_webm = MediaDetectionEngine.build_candidate(
            "https://cdn.example.com/renders/clip_99.webm",
            source="network_cdp",
        )
        self.assertIsNotNone(c_webm)
        assert c_webm is not None
        self.assertEqual(c_webm.media_format, "webm")
        self.assertEqual(c_webm.mime_type, "video/webm")

        c_hls = MediaDetectionEngine.build_candidate(
            "https://cdn.example.com/streams/master.m3u8?token=xyz",
            source="network_cdp",
        )
        self.assertIsNotNone(c_hls)
        assert c_hls is not None
        self.assertEqual(c_hls.media_format, "hls")

        c_blob = MediaDetectionEngine.build_candidate(
            "blob:https://www.muse.ai/82b71f32-1122-3344-5566-778899aabbcc",
            source="blob",
        )
        self.assertIsNotNone(c_blob)
        assert c_blob is not None
        self.assertEqual(c_blob.media_format, "blob")

        # 2. SSRF & Decorative UI video rejection
        self.assertIsNone(MediaDetectionEngine.build_candidate("http://169.254.169.254/latest/meta-data/video.mp4"))
        self.assertIsNone(MediaDetectionEngine.build_candidate("http://127.0.0.1:9999/internal.mp4", page_url="https://www.muse.ai/"))
        self.assertIsNone(MediaDetectionEngine.build_candidate("https://www.muse.ai/assets/onboarding_tutorial_intro.mp4"))

        # 3. GraphQL / WebSocket extensionless CDN URL detection (HD placed last so LIFO ring buffer pops HD first!)
        ws_payload = json.dumps(
            {
                "data": {
                    "xfb_genai_video_ready": {
                        "task_id": "t_8899",
                        "browser_native_hd_url": "https://scontent.xx.fbcdn.net/o1/v/t2/f2/m69/AQN1234567890?efg=eyJ2ZW5jb2RlX3RhZyI6Inhwdl9wcm9ncmVzc2l2ZSJ9",
                        "playable_url": "https://scontent.xx.fbcdn.net/o1/v/t2/f2/m39/AQN_SD_999",
                    }
                }
            }
        )
        extracted = _extract_mp4_urls_from_text(ws_payload)
        self.assertEqual(len(extracted), 2)
        self.assertIn("AQN1234567890", extracted[-1])
        self.assertTrue(_looks_like_mp4_url("https://cdn.muse.ai/stream?mime_type=video%2Fmp4"))

    def test_provider_adapters_rank_candidates_accurately(self) -> None:
        muse_adapter = MuseMediaAdapter()
        cands = muse_adapter.collect_candidates(
            {
                "page_url": "https://www.muse.ai/",
                "task_id": "job-42",
                "expected_stem": "muse_video_hd_42",
                "total_cards": 2,
                "fiber_urls": ["https://video.xx.fbcdn.net/v/muse_video_hd_42_1080p.mp4"],
                "dom_urls": ["https://video.xx.fbcdn.net/v/muse_video_hd_42_720p.mp4"],
                "video_src": "blob:https://www.muse.ai/uuid-blob-1",
                "intercepted_urls": [
                    "https://video.xx.fbcdn.net/v/other_tab_clip.mp4",
                    "https://video.xx.fbcdn.net/v/muse_video_hd_42_stream.mp4",
                ],
            }
        )
        self.assertGreaterEqual(len(cands), 3)
        # React Fiber HD link must rank #1, and other_tab_clip.mp4 must NOT leak when total_cards == 2!
        self.assertEqual(cands[0].source, "react_fiber")
        self.assertTrue(all("other_tab_clip" not in c.url for c in cands))

        flow_adapter = GoogleFlowMediaAdapter()
        flow_cands = flow_adapter.collect_candidates(
            {
                "page_url": "https://labs.google/fx/tools/flow",
                "task_id": "flow-1",
                "media_id": "flow_abc123",
                "video_src": "https://storage.googleapis.com/flow/flow_abc123_preview.mp4",
                "intercepted_urls": ["https://storage.googleapis.com/flow/flow_abc123_1080p.mp4"],
            }
        )
        self.assertEqual(len(flow_cands), 2)
        self.assertIn("1080p", flow_cands[0].url)

        veo_adapter = GoogleVeoApiMediaAdapter()
        veo_cands = veo_adapter.collect_candidates(
            {"uri": "https://generativelanguage.googleapis.com/v1beta/files/v1:download?alt=media", "task_id": "op-1"}
        )
        self.assertEqual(len(veo_cands), 1)
        self.assertEqual(veo_cands[0].source, "official_api")

    def test_ffprobe_verification_rejects_corrupt_and_html_and_accepts_valid_video(self) -> None:
        info = probe_and_verify_video(self.mp4, require_ffprobe=True)
        self.assertTrue(info["ok"], info)
        self.assertGreater(info["duration"], 0.5)
        self.assertEqual((info["width"], info["height"]), (640, 360))

        fake_html = self.tmp / "error.mp4"
        fake_html.write_text("<!DOCTYPE html><html><body>" + ("403 Forbidden " * 80) + "</body></html>", encoding="utf-8")
        bad_info = probe_and_verify_video(fake_html, require_ffprobe=True)
        self.assertFalse(bad_info["ok"])
        self.assertEqual(bad_info["error"], "html_or_json_error_payload")

        corrupt = self.tmp / "corrupt.mp4"
        corrupt.write_bytes(os.urandom(4096))
        self.assertFalse(probe_and_verify_video(corrupt, require_ffprobe=True)["ok"])

    def test_store_repairs_forced_three_tabs_once_and_preserves_later_custom_tabs(self) -> None:
        db_path = self.tmp / "repair_tabs.sqlite3"
        store1 = Store(db_path)
        store1.add_account("acc@example.com", "", 20)
        acc_id = store1.snapshot()["accounts"][0]["id"]
        # Simulate pre-1.1.491 DB that had threads=3 forced without repair_forced_tabs_v1 flag
        with store1.connect() as db:
            db.execute("UPDATE accounts SET threads=3 WHERE id=?", (acc_id,))
            db.execute("DELETE FROM settings WHERE key='repair_forced_tabs_v1'")
        store2 = Store(db_path)
        self.assertEqual(store2.snapshot()["accounts"][0]["threads"], 1)
        # If user later explicitly configures threads=3 in Tài khoản page, reopening Store must NOT overwrite it again
        store2.configure_account(acc_id, True, 20, threads=3)
        store3 = Store(db_path)
        self.assertEqual(store3.snapshot()["accounts"][0]["threads"], 3)


class SmartDownloadIntegrationAndBenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="hana-smart-dl-int-"))
        # Build a realistic ~4.5 MB valid H.264/AAC MP4 so Adaptive Parallel Range (`>= 4 MB`) splits into 5 parallel chunks
        cls.large_mp4 = _generate_valid_mp4(cls.tmp / "master_4_5mb.mp4", duration_s=1.2, min_bytes=4_500_000)
        cls.large_bytes = cls.large_mp4.read_bytes()
        cls.large_sha256 = hashlib.sha256(cls.large_bytes).hexdigest()
        cls.webm_file = _generate_valid_webm(cls.tmp / "clip.webm")
        cls.webm_bytes = cls.webm_file.read_bytes()

        # Build HLS (.m3u8 + .ts segments) fixture using FFmpeg
        cls.hls_dir = cls.tmp / "hls"
        cls.hls_dir.mkdir(parents=True, exist_ok=True)
        small_hls_src = _generate_valid_mp4(cls.tmp / "hls_src.mp4", duration_s=1.2)
        hls_proc = subprocess.run(
            [
                ffmpeg(),
                "-hide_banner",
                "-y",
                "-i",
                str(small_hls_src),
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-c:a",
                "aac",
                "-f",
                "hls",
                "-hls_time",
                "1",
                "-hls_playlist_type",
                "vod",
                str(cls.hls_dir / "master.m3u8"),
            ],
            capture_output=True,
            timeout=45,
        )
        if hls_proc.returncode != 0:
            raise RuntimeError("Failed to build HLS fixture")

        cls.server_stats = {
            "range_requests": 0,
            "resume_requests": 0,
            "expired_hits": 0,
            "rate_limit_hits": 0,
            "chunk_delay_s": 0.0,
        }
        stats_lock = threading.Lock()

        class RangeMediaHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: object) -> None:
                return

            def _send_sliced(self, payload: bytes, mime: str, *, allow_range: bool = True) -> None:
                total = len(payload)
                rng = self.headers.get("Range")
                start, end = 0, total - 1
                status = 200
                if allow_range and rng and rng.startswith("bytes="):
                    spec = rng.split("=", 1)[1].strip()
                    p0, p1 = spec.split("-", 1)
                    start = int(p0) if p0 else 0
                    end = int(p1) if p1 else (total - 1)
                    end = min(end, total - 1)
                    if start > end or start >= total:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{total}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    status = 206
                    with stats_lock:
                        cls.server_stats["range_requests"] += 1
                        if start > 0 and p1 == "":
                            cls.server_stats["resume_requests"] += 1

                view = payload[start : end + 1]
                self.send_response(status)
                self.send_header("Content-Type", mime)
                if allow_range:
                    self.send_header("Accept-Ranges", "bytes")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Content-Length", str(len(view)))
                self.end_headers()

                delay = cls.server_stats["chunk_delay_s"]
                step = 256 * 1024
                offset = 0
                while offset < len(view):
                    if delay > 0:
                        time.sleep(delay)
                    piece = view[offset : offset + step]
                    self.wfile.write(piece)
                    offset += len(piece)

            def do_GET(self) -> None:  # noqa: N802
                path_only = self.path.split("?", 1)[0]
                if path_only.startswith("/range/") and path_only.endswith(".mp4"):
                    self._send_sliced(cls.large_bytes, "video/mp4", allow_range=True)
                    return
                if path_only == "/norange/video.mp4":
                    self._send_sliced(cls.large_bytes, "video/mp4", allow_range=False)
                    return
                if path_only == "/webm/clip.webm":
                    self._send_sliced(cls.webm_bytes, "video/webm", allow_range=True)
                    return
                if path_only == "/expired/video.mp4":
                    if "fresh=1" not in self.path:
                        with stats_lock:
                            cls.server_stats["expired_hits"] += 1
                        body = b"expired signature"
                        self.send_response(403)
                        self.send_header("Content-Type", "text/plain")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self._send_sliced(cls.large_bytes, "video/mp4", allow_range=True)
                    return
                if path_only == "/flaky429/video.mp4":
                    with stats_lock:
                        cls.server_stats["rate_limit_hits"] += 1
                        hit_no = cls.server_stats["rate_limit_hits"]
                    if hit_no == 1:
                        body = b"too many requests"
                        self.send_response(429)
                        self.send_header("Content-Type", "text/plain")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self._send_sliced(cls.large_bytes, "video/mp4", allow_range=True)
                    return
                if path_only.startswith("/hls/"):
                    rel = path_only[len("/hls/") :]
                    f = (cls.hls_dir / rel).resolve()
                    if cls.hls_dir.resolve() in f.parents and f.is_file():
                        data = f.read_bytes()
                        mime = "application/vnd.apple.mpegurl" if f.suffix == ".m3u8" else "video/mp2t"
                        self.send_response(200)
                        self.send_header("Content-Type", mime)
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        class HighBacklogHTTPServer(ThreadingHTTPServer):
            request_queue_size = 128
            daemon_threads = True

        cls.httpd = HighBacklogHTTPServer(("127.0.0.1", 0), RangeMediaHandler)
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.server_thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.server_thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self) -> None:
        self.out_dir = Path(tempfile.mkdtemp(prefix="hana-smart-dl-out-"))
        self.engine = SmartMediaDownloadEngine(max_concurrent_tasks=8, max_range_streams=8)
        self.server_stats["chunk_delay_s"] = 0.0

    def tearDown(self) -> None:
        self.engine.close()
        shutil.rmtree(self.out_dir, ignore_errors=True)

    def test_adaptive_parallel_range_atomic_part_and_deduplication(self) -> None:
        url = f"{self.base_url}/range/shot_alpha.mp4"
        cand = MediaDetectionEngine.build_candidate(url, page_url=self.base_url, source="react_fiber", task_id="t1", media_id="m1")
        assert cand is not None

        progress_events: list[tuple[int, int, float]] = []
        res1 = self.engine.download_sync(
            SmartDownloadRequest(
                candidates=[cand],
                destination_dir=self.out_dir,
                filename_stem="shot_alpha",
                task_id="t1",
                media_id="m1",
                provider="muse",
                page_url=self.base_url,
                require_ffprobe=True,
                detection_latency_ms=8.5,
                on_progress=lambda done, total, bps: progress_events.append((done, total, bps)),
            )
        )
        self.assertTrue(res1.ok, res1.error)
        self.assertEqual(res1.strategy, "parallel_range")
        self.assertGreaterEqual(res1.streams_used, 5)
        self.assertEqual(res1.sha256, self.large_sha256)
        self.assertTrue(res1.path and res1.path.is_file())
        self.assertEqual(list(self.out_dir.glob("*.part")), [], "No leftover .part files allowed after atomic rename")
        self.assertGreater(len(progress_events), 0)

        # Second request with same (task_id, media_id) hits instant deduplication cache
        res2 = self.engine.download_sync(
            SmartDownloadRequest(
                candidates=[cand],
                destination_dir=self.out_dir,
                filename_stem="shot_alpha_copy",
                task_id="t1",
                media_id="m1",
                provider="muse",
                page_url=self.base_url,
            )
        )
        self.assertTrue(res2.ok)
        self.assertTrue(res2.deduplicated)
        self.assertEqual(res2.strategy, "dedup_cache")
        self.assertEqual(res2.sha256, self.large_sha256)

    def test_webm_auto_conversion_and_hls_m3u8_remux(self) -> None:
        # 1. WebM -> validated H.264 MP4 when require_mp4_output=True
        webm_url = f"{self.base_url}/webm/clip.webm"
        c_webm = MediaDetectionEngine.build_candidate(webm_url, page_url=self.base_url, source="network_cdp")
        assert c_webm is not None
        r_webm = self.engine.download_sync(
            SmartDownloadRequest(
                candidates=[c_webm],
                destination_dir=self.out_dir,
                filename_stem="from_webm",
                page_url=self.base_url,
                require_mp4_output=True,
                require_ffprobe=True,
            )
        )
        self.assertTrue(r_webm.ok, r_webm.error)
        assert r_webm.path is not None
        self.assertEqual(r_webm.path.suffix, ".mp4")
        self.assertEqual(r_webm.media_info.get("vcodec"), "h264")

        # 2. HLS (.m3u8) -> lossless remuxed MP4
        hls_url = f"{self.base_url}/hls/master.m3u8"
        c_hls = MediaDetectionEngine.build_candidate(hls_url, page_url=self.base_url, source="network_cdp")
        assert c_hls is not None
        r_hls = self.engine.download_sync(
            SmartDownloadRequest(
                candidates=[c_hls],
                destination_dir=self.out_dir,
                filename_stem="from_hls",
                page_url=self.base_url,
                require_mp4_output=True,
                require_ffprobe=True,
            )
        )
        self.assertTrue(r_hls.ok, r_hls.error)
        self.assertEqual(r_hls.strategy, "hls_remux")
        self.assertGreater(r_hls.media_info.get("duration", 0), 0.5)

    def test_expired_url_refresh_429_backpressure_and_part_resume(self) -> None:
        # 1. Expired 403 signed URL -> automatic on_url_expired refresh -> 206 download
        stale_url = f"{self.base_url}/expired/video.mp4?sig=old"
        fresh_url = f"{self.base_url}/expired/video.mp4?fresh=1"
        c_stale = MediaDetectionEngine.build_candidate(stale_url, page_url=self.base_url)
        c_fresh = MediaDetectionEngine.build_candidate(fresh_url, page_url=self.base_url)
        assert c_stale is not None and c_fresh is not None

        res_exp = self.engine.download_sync(
            SmartDownloadRequest(
                candidates=[c_stale],
                destination_dir=self.out_dir,
                filename_stem="refreshed_clip",
                page_url=self.base_url,
                max_retries=2,
                on_url_expired=lambda: [c_fresh],
            )
        )
        self.assertTrue(res_exp.ok, res_exp.error)
        self.assertGreaterEqual(res_exp.retries, 1)

        # 2. 429 Too Many Requests -> exponential backoff + backpressure adjustment -> clean recovery
        url_429 = f"{self.base_url}/flaky429/video.mp4"
        c_429 = MediaDetectionEngine.build_candidate(url_429, page_url=self.base_url)
        assert c_429 is not None
        res_429 = self.engine.download_sync(
            SmartDownloadRequest(
                candidates=[c_429],
                destination_dir=self.out_dir,
                filename_stem="recovered_429",
                page_url=self.base_url,
                max_retries=2,
            )
        )
        self.assertTrue(res_429.ok, res_429.error)
        self.assertEqual(res_429.sha256, self.large_sha256)

        # 3. Direct `.part` byte-offset resume verification via _stream_single_http
        part_resume = self.out_dir / ".resume_test.part"
        half = len(self.large_bytes) // 2
        part_resume.write_bytes(self.large_bytes[:half])
        before_resumes = self.server_stats["resume_requests"]

        import asyncio

        resume_url = f"{self.base_url}/range/resume_clip.mp4"
        c_res = MediaDetectionEngine.build_candidate(resume_url, page_url=self.base_url)
        assert c_res is not None
        dummy_req = SmartDownloadRequest(candidates=[c_res], destination_dir=self.out_dir, page_url=self.base_url)

        assert self.engine._loop is not None
        ok_res, _ttfb, status_res, err_res = asyncio.run_coroutine_threadsafe(
            self.engine._stream_single_http(
                resume_url,
                headers={},
                part_path=part_resume,
                resume_from=half,
                req=dummy_req,
            ),
            self.engine._loop,
        ).result(timeout=15)
        self.assertTrue(ok_res, err_res)
        self.assertEqual(status_res, 206)
        self.assertGreater(self.server_stats["resume_requests"], before_resumes)
        self.assertEqual(hashlib.sha256(part_resume.read_bytes()).hexdigest(), self.large_sha256)
        part_resume.unlink(missing_ok=True)

    def test_benchmark_smart_download_v2_vs_legacy_sequential(self) -> None:
        """Benchmark 12 x 4.3 MB video downloads under simulated WAN chunk latency (18 ms per 256 KB chunk)."""
        self.server_stats["chunk_delay_s"] = 0.018
        batch_count = 12
        legacy_dir = self.out_dir / "legacy"
        smart_dir = self.out_dir / "smart_v2"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        smart_dir.mkdir(parents=True, exist_ok=True)

        # --- Baseline: Legacy Sequential Single-Stream urllib Download ---
        legacy_latencies_ms: list[float] = []
        legacy_ttfb_ms: list[float] = []
        t_leg_0 = time.monotonic()
        legacy_bytes = 0
        for i in range(batch_count):
            url = f"{self.base_url}/range/bench_{i}.mp4"
            t_item = time.monotonic()
            with urllib.request.urlopen(url, timeout=30) as resp:
                first_chunk = resp.read(256 * 1024)
                legacy_ttfb_ms.append((time.monotonic() - t_item) * 1000.0)
                dest = legacy_dir / f"bench_{i}.mp4"
                with dest.open("wb") as fh:
                    fh.write(first_chunk)
                    legacy_bytes += len(first_chunk)
                    while True:
                        buf = resp.read(256 * 1024)
                        if not buf:
                            break
                        fh.write(buf)
                        legacy_bytes += len(buf)
            legacy_latencies_ms.append((time.monotonic() - t_item) * 1000.0)
        legacy_total_s = time.monotonic() - t_leg_0
        legacy_throughput_mbps = round((legacy_bytes * 8.0) / legacy_total_s / 1_000_000.0, 2)

        # --- Upgrade: Smart Media Download Engine V2 (Priority Queue + 8 Workers + Adaptive 5-Stream Parallel Range) ---
        requests: list[SmartDownloadRequest] = []
        for i in range(batch_count):
            url = f"{self.base_url}/range/bench_v2_{i}.mp4"
            cand = MediaDetectionEngine.build_candidate(
                url,
                page_url=self.base_url,
                source="react_fiber",
                task_id=f"bench-{i}",
                media_id=f"media-v2-{i}",
            )
            assert cand is not None
            requests.append(
                SmartDownloadRequest(
                    candidates=[cand],
                    destination_dir=smart_dir,
                    filename_stem=f"bench_v2_{i}",
                    task_id=f"bench-{i}",
                    media_id=f"media-v2-{i}",
                    provider="muse",
                    page_url=self.base_url,
                    priority=i % 3,
                    detection_latency_ms=4.2 + (i % 4) * 1.1,
                )
            )

        t_v2_0 = time.monotonic()
        results = self.engine.download_batch_sync(requests, timeout_s=60.0)
        v2_total_s = time.monotonic() - t_v2_0
        self.assertTrue(all(r.ok for r in results), [r.error for r in results])
        v2_bytes = sum(r.bytes_downloaded for r in results)
        v2_aggregate_mbps = round((v2_bytes * 8.0) / v2_total_s / 1_000_000.0, 2)
        speedup = round(legacy_total_s / max(0.001, v2_total_s), 2)
        snap = self.engine.telemetry.snapshot()

        leg_sorted = sorted(legacy_latencies_ms)
        report = {
            "batch_files": batch_count,
            "file_size_mb": round(len(self.large_bytes) / (1024 * 1024), 2),
            "legacy_total_time_ms": round(legacy_total_s * 1000.0, 1),
            "legacy_ttfb_avg_ms": round(sum(legacy_ttfb_ms) / len(legacy_ttfb_ms), 2),
            "legacy_throughput_mbps": legacy_throughput_mbps,
            "legacy_p50_ms": round(leg_sorted[int(0.5 * (batch_count - 1))], 2),
            "legacy_p95_ms": round(leg_sorted[int(0.95 * (batch_count - 1))], 2),
            "legacy_p99_ms": round(leg_sorted[-1], 2),
            "v2_total_time_ms": round(v2_total_s * 1000.0, 1),
            "v2_aggregate_throughput_mbps": v2_aggregate_mbps,
            "speedup_factor": speedup,
            "telemetry": snap,
        }
        if os.environ.get("HANA_PRINT_BENCHMARK") == "1":
            print("\n=== SMART_DOWNLOAD_V2_BENCHMARK_JSON ===")
            print(json.dumps(report, indent=2))

        self.assertEqual(snap["success_rate"], 100.0)
        self.assertGreater(speedup, 2.5, f"Expected >2.5x speedup over legacy sequential downloader, got {speedup}x")


@unittest.skipUnless(_playwright_chrome_ready(), "Playwright + Google Chrome required for live Muse Lexical & 0-click tests")
class LiveMuseLexicalAutoSendAndZeroClickDownloadTests(unittest.TestCase):
    """End-to-end headless Google Chrome regression test proving:
    1. Lexical `contenteditable` auto-send works reliably on BOTH 1 tab and 3 concurrent tabs (`lexP.isConnected === true`),
       including Send (`Gửi`) button fallback when Enter is swallowed.
    2. Smart Media Download Engine V2 immediately extracts the React Fiber / `<video>` direct URL (`0-click`)
       and downloads the valid MP4 the instant the video card appears.
    3. When direct URL is `blob:`-only, Blob extraction / Comet `[role="log"]` `··· → Lưu` succeeds immediately.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="hana-live-muse-v2-"))
        cls.sample_mp4 = _generate_valid_mp4(cls.tmp / "muse_gen.mp4", duration_s=1.0, min_bytes=1_200_000)
        cls.mp4_bytes = cls.sample_mp4.read_bytes()

        class MockMuseLexicalHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                path_only = self.path.split("?", 1)[0]
                if path_only in ("/", "/chat") or path_only.startswith("/t/"):
                    swallow_enter = "swallow_enter=1" in self.path
                    blob_only = "blob_only=1" in self.path
                    context_only = "context_only=1" in self.path
                    unloaded_spinner = "unloaded_spinner=1" in self.path
                    html = cls._build_muse_page_html(
                        swallow_enter=swallow_enter,
                        blob_only=blob_only,
                        context_only=context_only,
                        unloaded_spinner=unloaded_spinner,
                    )
                    body = html.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path_only.startswith("/cdn/") and path_only.endswith(".mp4"):
                    total = len(cls.mp4_bytes)
                    rng = self.headers.get("Range")
                    start, end, code = 0, total - 1, 200
                    if rng and rng.startswith("bytes="):
                        p0, p1 = rng.split("=", 1)[1].split("-", 1)
                        start = int(p0) if p0 else 0
                        end = min(int(p1) if p1 else total - 1, total - 1)
                        code = 206
                    view = cls.mp4_bytes[start : end + 1]
                    self.send_response(code)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Accept-Ranges", "bytes")
                    if code == 206:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                    self.send_header("Content-Length", str(len(view)))
                    if "dl=1" in self.path:
                        fname = Path(path_only).name
                        self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                    self.end_headers()
                    self.wfile.write(view)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        class DaemonMuseHTTPServer(ThreadingHTTPServer):
            request_queue_size = 64
            daemon_threads = True

        cls.httpd = DaemonMuseHTTPServer(("127.0.0.1", 0), MockMuseLexicalHandler)
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def _build_muse_page_html(
        cls,
        *,
        swallow_enter: bool,
        blob_only: bool,
        context_only: bool = False,
        unloaded_spinner: bool = False,
    ) -> str:
        return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Muse</title></head>
<body>
  <aside><a href="/chat">Đoạn chat mới</a></aside>
  <main>
    <div id="log" role="log" style="min-height:400px"></div>
    <form onsubmit="return false;">
      <div id="composer" contenteditable="true" role="textbox" aria-label="Nhập yêu cầu tạo video"
           style="width:520px;min-height:48px;border:1px solid #444"><p id="lex_p"><br></p></div>
      <div id="send_btn" role="button" aria-label="Gửi" style="display:inline-block;padding:8px 14px;cursor:pointer">Gửi</div>
    </form>
  </main>
  <script>
    const SWALLOW_ENTER = {'true' if swallow_enter else 'false'};
    const BLOB_ONLY = {'true' if blob_only else 'false'};
    const CONTEXT_ONLY = {'true' if context_only else 'false'};
    const UNLOADED_SPINNER = {'true' if unloaded_spinner else 'false'};
    const comp = document.getElementById('composer');
    const lexP = document.getElementById('lex_p');
    const log = document.getElementById('log');
    let lexicalState = '';
    let seq = 0;

    // Strict Lexical invariant: if innerHTML='' detaches lexP, beforeinput stops updating lexicalState!
    comp.addEventListener('beforeinput', () => {{
      if (!lexP.isConnected) return;
      setTimeout(() => {{
        if (lexP.isConnected) lexicalState = (comp.innerText || '').trim();
      }}, 0);
    }});

    function submitLexicalPrompt() {{
      if (!lexP.isConnected || !lexicalState) return false;
      const text = lexicalState;
      lexicalState = '';
      lexP.innerHTML = '<br>';
      seq += 1;
      const cardId = 'muse_clip_' + Date.now() + '_' + seq;
      const mp4Url = location.origin + '/cdn/' + cardId + '.mp4';

      const userRow = document.createElement('div');
      userRow.className = 'user-msg';
      // Render multi-line prompts with <br> across lines to test multi-line segment matching!
      userRow.innerHTML = '<div class="bubble">' + text.split('\\n').join('<br>') + '</div>';
      log.appendChild(userRow);

      setTimeout(async () => {{
        const replyRow = document.createElement('div');
        replyRow.className = 'assistant-row';
        const playerBox = document.createElement('div');
        if (!BLOB_ONLY && !CONTEXT_ONLY) {{
          playerBox.__reactProps$hana = {{
            videoData: {{ browser_native_hd_url: mp4Url }}
          }};
        }}
        const playOverlay = document.createElement('div');
        playOverlay.setAttribute('role', 'button');
        playOverlay.setAttribute('aria-label', 'Phát');
        playOverlay.textContent = '▶';
        playerBox.appendChild(playOverlay);

        const vid = document.createElement('video');
        vid.style.width = '360px';
        vid.style.height = '202px';
        if (UNLOADED_SPINNER) {{
          const spin = document.createElement('div');
          spin.setAttribute('role', 'progressbar');
          spin.textContent = 'Đang tải video...';
          playerBox.appendChild(spin);
        }} else if (BLOB_ONLY) {{
          const resp = await fetch(mp4Url);
          const blob = await resp.blob();
          vid.src = URL.createObjectURL(blob);
        }} else {{
          vid.src = mp4Url;
        }}
        playerBox.appendChild(vid);

        // Chuột phải trực tiếp lên khung video (giống UI Muse mới: Trả lời / Chia sẻ / Tải xuống)
        playerBox.addEventListener('contextmenu', (ev) => {{
          ev.preventDefault();
          document.querySelectorAll('.muse-ctx-menu').forEach(n => n.remove());
          const menu = document.createElement('div');
          menu.className = 'muse-ctx-menu';
          menu.style.position = 'fixed';
          menu.style.left = Math.max(20, ev.clientX) + 'px';
          menu.style.top = Math.max(20, ev.clientY) + 'px';
          menu.style.zIndex = '9999';
          menu.style.width = '180px';
          menu.style.background = '#242526';
          menu.style.color = '#fff';

          const reactStrip = document.createElement('div');
          reactStrip.textContent = '👍 ❤️ 😂 😮 😢 🙏 +';
          menu.appendChild(reactStrip);

          const itemsBox = document.createElement('div');
          const mkRow = (label, onClick) => {{
            const row = document.createElement('div');
            row.setAttribute('tabindex', '0');
            row.style.height = '32px';
            row.style.cursor = 'pointer';
            row.textContent = label;
            row.onclick = onClick;
            return row;
          }};
          itemsBox.appendChild(mkRow('Trả lời', () => menu.remove()));
          itemsBox.appendChild(mkRow('Chia sẻ', () => menu.remove()));
          itemsBox.appendChild(mkRow('Tải xuống', () => {{
            const a = document.createElement('a');
            a.href = mp4Url + '?dl=1';
            a.download = cardId + '.mp4';
            document.body.appendChild(a);
            a.click();
            menu.remove();
          }}));
          menu.appendChild(itemsBox);
          document.body.appendChild(menu);
        }});

        // Deeply nested (11 levels) toolbar with [☺] [···] and Comet popover mounted INSIDE [role="log"]
        let wrap = playerBox;
        for (let d = 0; d < 10; d++) {{
          const outer = document.createElement('div');
          outer.appendChild(wrap);
          wrap = outer;
        }}
        replyRow.appendChild(wrap);
        if (!CONTEXT_ONLY) {{
          const bar = document.createElement('div');
          const reactBtn = document.createElement('div');
          reactBtn.setAttribute('role', 'button');
          reactBtn.setAttribute('aria-label', 'Bày tỏ cảm xúc');
          reactBtn.textContent = '☺';
          const moreBtn = document.createElement('div');
          moreBtn.setAttribute('role', 'button');
          moreBtn.innerHTML = '<svg aria-label="Xem thêm" width="18" height="18"></svg>';
          moreBtn.onclick = () => {{
            const pop = document.createElement('div');
            pop.id = 'comet_pop_' + seq;
            const saveItem = document.createElement('div');
            saveItem.setAttribute('role', 'menuitem');
            saveItem.textContent = 'Lưu';
            saveItem.style.padding = '8px 16px';
            saveItem.onclick = () => {{
              const a = document.createElement('a');
              a.href = mp4Url + '?dl=1';
              a.download = cardId + '.mp4';
              document.body.appendChild(a);
              a.click();
              pop.remove();
            }};
            pop.appendChild(saveItem);
            log.appendChild(pop);
          }};
          bar.appendChild(reactBtn);
          bar.appendChild(moreBtn);
          replyRow.appendChild(bar);
        }}
        log.appendChild(replyRow);
      }}, 150);
      return true;
    }}

    comp.addEventListener('keydown', (ev) => {{
      if (ev.key === 'Enter' && !ev.shiftKey) {{
        ev.preventDefault();
        if (!SWALLOW_ENTER) submitLexicalPrompt();
      }}
    }});
    document.getElementById('send_btn').addEventListener('click', () => {{
      submitLexicalPrompt();
    }});
  </script>
</body></html>"""

    @classmethod
    def tearDownClass(cls) -> None:
        from runner.smart_download import _shutdown_global_engine

        _shutdown_global_engine()
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_1_tab_and_3_tab_lexical_autosend_send_button_fallback_and_0click_download(self) -> None:
        profile = self.tmp / "pw_profile"
        dl_dir = self.tmp / "downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)

        browser = MuseBrowser(profile=profile, downloads=dl_dir, headless=True)
        try:
            self.assertTrue(Engine.attach_router(browser))

            # 1. Single-Tab with multi-line prompt AND Enter swallowed -> proves Lexical stays connected + Send ('Gửi') button fallback + 0-click Fiber download!
            browser.driver.get(f"{self.base_url}/chat?swallow_enter=1")
            submitted_1: list[int] = []
            out_1 = browser.generate(
                "Cảnh 1: Đại bàng tung cánh trên đỉnh núi tuyết.\nAspect ratio 16:9, duration 8 seconds.",
                "job_single_1",
                lambda: submitted_1.append(1),
                automatic=True,
                timeout=15,
            )
            self.assertEqual(submitted_1, [1])
            self.assertTrue(Path(out_1).is_file(), out_1)
            self.assertTrue(probe_and_verify_video(out_1, require_ffprobe=True)["ok"])

            # 2. Single-Tab with Blob-only `<video>` -> proves Blob extraction / Comet [role="log"] `··· → Lưu` works!
            browser.driver.get(f"{self.base_url}/chat?blob_only=1")
            submitted_blob: list[int] = []
            out_blob = browser.generate(
                "Cảnh Blob: Sóng biển vỗ bờ đá lúc bình minh. Aspect ratio 16:9, duration 6 seconds.",
                "job_blob_1",
                lambda: submitted_blob.append(1),
                automatic=True,
                timeout=15,
            )
            self.assertEqual(submitted_blob, [1])
            self.assertTrue(Path(out_blob).is_file(), out_blob)
            self.assertTrue(probe_and_verify_video(out_blob, require_ffprobe=True)["ok"])

            # 3. 3-Tab Concurrent Batch on the same Chrome session via TabRouter -> proves all 3 tabs auto-send & instant-download without interference!
            shared_out = self.tmp / "shared_3tab_out"
            shared_out.mkdir(parents=True, exist_ok=True)
            results_3tab: dict[int, Path] = {}
            errors_3tab: list[str] = []

            def _worker(slot_idx: int) -> None:
                browser.router.acquire()
                try:
                    tab = copy.copy(browser)
                    tab.phase = lambda _m: None
                    tab.set_download_directory(shared_out)
                    tab.driver.get(f"{self.base_url}/t/slot_{slot_idx}")
                    p = tab.generate(
                        f"3-Tab Concurrent Shot #{slot_idx + 1}: Chiến thuyền vượt bão đêm.\nAspect ratio 16:9, duration 10 seconds.",
                        f"job_3tab_{slot_idx}",
                        lambda: None,
                        automatic=True,
                        timeout=25,
                    )
                    results_3tab[slot_idx] = Path(p)
                except Exception as exc:  # noqa: BLE001
                    errors_3tab.append(f"slot {slot_idx}: {exc}")
                finally:
                    browser.router.release()

            threads = [threading.Thread(target=_worker, args=(i,)) for i in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=45)

            self.assertEqual(errors_3tab, [], f"3-tab concurrent Muse generation failed: {errors_3tab}")
            self.assertEqual(set(results_3tab.keys()), {0, 1, 2})
            self.assertEqual(len({p.resolve() for p in results_3tab.values()}), 3)
            for p in results_3tab.values():
                self.assertTrue(p.is_file())
                self.assertTrue(probe_and_verify_video(p, require_ffprobe=True)["ok"])
        finally:
            browser.close()

    def test_right_click_video_context_menu_and_unregistered_blob_download(self) -> None:
        from unittest import mock

        from runner.smart_download import MuseMediaAdapter

        profile = self.tmp / "pw_profile_ctx"
        dl_dir = self.tmp / "dl_ctx"
        dl_dir.mkdir(parents=True, exist_ok=True)

        # 1. Verify MuseMediaAdapter still collects blob: candidates even when blob_readable=False
        cands = MuseMediaAdapter().collect_candidates(
            {
                "page_url": "https://muse.ai/",
                "video_src": "blob:https://muse.ai/bc9ec227-9dca-4414-8657-1cb043d966db",
                "blob_readable": False,
                "total_cards": 1,
            }
        )
        self.assertTrue(any(c.url.startswith("blob:https://muse.ai/") and c.media_format == "blob" for c in cands))

        browser = MuseBrowser(profile=profile, downloads=dl_dir, headless=True)
        try:
            self.assertTrue(Engine.attach_router(browser))

            # 2. Unregistered blob: URL (clear __hanaBlobRegistry) -> Tier 1 fetch_blob_to_file() still extracts MP4!
            browser.driver.get(f"{self.base_url}/chat?blob_only=1")
            browser.driver.execute_script("if (window.__hanaBlobRegistry) window.__hanaBlobRegistry.clear();")
            out_unreg = browser.generate(
                "Canh blob khong nam trong registry. Aspect ratio 16:9, duration 5 seconds.",
                "job_unreg_blob",
                lambda: None,
                automatic=True,
                timeout=15,
            )
            self.assertTrue(Path(out_unreg).is_file(), out_unreg)
            self.assertTrue(probe_and_verify_video(out_unreg, require_ffprobe=True)["ok"])

            # 3. Context-only page (NO '···' button; Tier 1 disabled via patch so Tier 2A right-click -> 'Tải xuống' runs):
            with mock.patch.object(MuseBrowser, "_run_smart_direct_download", return_value=None):
                browser.driver.get(f"{self.base_url}/chat?context_only=1")
                out_ctx_1 = browser.generate(
                    "Chuot phai tren video de tai ve (1 tab). Aspect ratio 16:9, duration 6 seconds.",
                    "job_ctx_single",
                    lambda: None,
                    automatic=True,
                    timeout=20,
                )
                self.assertTrue(Path(out_ctx_1).is_file(), out_ctx_1)
                self.assertTrue(probe_and_verify_video(out_ctx_1, require_ffprobe=True)["ok"])

                # 4. 3 concurrent tabs using right-click '<video>' -> 'Tải xuống' without '···' button
                ctx_3tab_out = self.tmp / "dl_ctx_3tab"
                ctx_3tab_out.mkdir(parents=True, exist_ok=True)
                res_3: dict[int, Path] = {}
                err_3: list[str] = []

                def _ctx_worker(idx: int) -> None:
                    browser.router.acquire()
                    try:
                        tab = copy.copy(browser)
                        tab.phase = lambda _m: None
                        tab.set_download_directory(ctx_3tab_out)
                        tab.driver.get(f"{self.base_url}/t/ctx_{idx}?context_only=1")
                        p = tab.generate(
                            f"Chuot phai 3 tab song song #{idx + 1}: Voi chay qua thao nguyen. Aspect ratio 16:9, duration 8 seconds.",
                            f"job_ctx_3tab_{idx}",
                            lambda: None,
                            automatic=True,
                            timeout=30,
                        )
                        res_3[idx] = Path(p)
                    except Exception as exc:  # noqa: BLE001
                        err_3.append(f"slot {idx}: {exc}")
                    finally:
                        browser.router.release()

                threads = [threading.Thread(target=_ctx_worker, args=(i,)) for i in range(3)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=50)

                self.assertEqual(err_3, [], f"3-tab right-click download failed: {err_3}")
                self.assertEqual(set(res_3.keys()), {0, 1, 2})
                self.assertEqual(len({p.resolve() for p in res_3.values()}), 3)
                for p in res_3.values():
                    self.assertTrue(p.is_file())
                    self.assertTrue(probe_and_verify_video(p, require_ffprobe=True)["ok"])

            # 5. Unloaded <video> (src="" + spinning [role="progressbar"]) whose React Fiber holds CDN URL -> downloads immediately without waiting for browser playback buffer!
            browser.driver.get(f"{self.base_url}/chat?unloaded_spinner=1")
            out_unloaded = browser.generate(
                "Video chua kip load trong trinh duyet van tai ngay. Aspect ratio 16:9, duration 5 seconds.",
                "job_unloaded_spinner",
                lambda: None,
                automatic=True,
                timeout=15,
            )
            self.assertTrue(Path(out_unloaded).is_file(), out_unloaded)
            self.assertTrue(probe_and_verify_video(out_unloaded, require_ffprobe=True)["ok"])
        finally:
            browser.close()

    def test_manual_download_respects_chrome_preferences_directory(self) -> None:
        from runner.playwright_driver import _read_chrome_prefs_download_dir

        profile = self.tmp / "pw_profile_chrome_pref"
        default_dir = profile / "Default"
        default_dir.mkdir(parents=True, exist_ok=True)
        chrome_user_dl = self.tmp / "user_chrome_downloads"
        chrome_user_dl.mkdir(parents=True, exist_ok=True)
        login_dl = self.tmp / "login-downloads" / "acc_manual"
        login_dl.mkdir(parents=True, exist_ok=True)
        job_dl = self.tmp / "downloads" / "job_manual_restore"
        job_dl.mkdir(parents=True, exist_ok=True)

        (default_dir / "Preferences").write_text(
            json.dumps({"download": {"default_directory": str(chrome_user_dl)}}),
            encoding="utf-8",
        )
        self.assertEqual(_read_chrome_prefs_download_dir(profile), chrome_user_dl.resolve())

        browser = MuseBrowser(profile=profile, downloads=login_dl, headless=True)
        try:
            # 1. Manual click on <a download> in login/review mode (no active job override) -> saves to chrome_user_dl!
            browser.driver.get(f"{self.base_url}/chat")
            browser.driver.clear_page_downloads()
            browser.driver.execute_script(
                f"""
                const a = document.createElement('a');
                a.href = '{self.base_url}/cdn/manual_pref_clip.mp4?dl=1';
                a.download = 'manual_pref_clip.mp4';
                document.body.appendChild(a);
                a.click();
                """
            )
            dl_path = None
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline and dl_path is None:
                dl_path = browser.driver.wait_for_page_download(timeout_s=0.2)
            self.assertIsNotNone(dl_path)
            self.assertEqual(Path(dl_path).parent.resolve(), chrome_user_dl.resolve())
            self.assertEqual(list(login_dl.iterdir()), [])

            # 2. Automated job overrides per-tab folder to job_dl -> download goes to job_dl
            browser.set_download_directory(job_dl)
            browser.driver.clear_page_downloads()
            browser.driver.execute_script(
                f"""
                const a = document.createElement('a');
                a.href = '{self.base_url}/cdn/job_override_clip.mp4?dl=1';
                a.download = 'job_override_clip.mp4';
                document.body.appendChild(a);
                a.click();
                """
            )
            dl_job = None
            deadline2 = time.monotonic() + 8.0
            while time.monotonic() < deadline2 and dl_job is None:
                dl_job = browser.driver.wait_for_page_download(timeout_s=0.2)
            self.assertIsNotNone(dl_job)
            self.assertEqual(Path(dl_job).parent.resolve(), job_dl.resolve())

            # 3. After clear_download_directory() (release_tab / review mode) -> manual click goes back to chrome_user_dl!
            browser.clear_download_directory()
            browser.driver.clear_page_downloads()
            browser.driver.execute_script(
                f"""
                const a = document.createElement('a');
                a.href = '{self.base_url}/cdn/manual_after_release.mp4?dl=1';
                a.download = 'manual_after_release.mp4';
                document.body.appendChild(a);
                a.click();
                """
            )
            dl_after = None
            deadline3 = time.monotonic() + 8.0
            while time.monotonic() < deadline3 and dl_after is None:
                dl_after = browser.driver.wait_for_page_download(timeout_s=0.2)
            self.assertIsNotNone(dl_after)
            self.assertEqual(Path(dl_after).parent.resolve(), chrome_user_dl.resolve())
        finally:
            browser.close()


class StudioUiCleanupTests(unittest.TestCase):
    def test_removed_hybrid_banner_and_tab_count_controls_from_studio_and_image_pages(self) -> None:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        assert app is not None

        studio_src = (Path(__file__).resolve().parents[1] / "hanaqt" / "pages" / "studio.py").read_text(encoding="utf-8")
        image_src = (Path(__file__).resolve().parents[1] / "hanaqt" / "pages" / "image_studio_tab.py").read_text(encoding="utf-8")

        self.assertNotIn("AutomationEnginePanel", studio_src)
        self.assertNotIn("AutomationEnginePanel", image_src)
        self.assertNotIn("Số nick chạy", studio_src)
        self.assertNotIn("Số tab / nick", studio_src)
        self.assertNotIn("tabs_per_account", studio_src)


if __name__ == "__main__":
    unittest.main()
