"""Comprehensive Unit, Integration, Headless Chrome Fixture (Selenium & Playwright), Recovery & PySide6 UI Tests
for HANAMEDIA HYBRID AUTOMATION ENGINE V2.0 (Section XXVII).

Zero mocked pass-cheats, zero external internet dependency, zero user-credit expenditure.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image

from runner.automation import (
    ActionValidator,
    BatchGenerationOrchestrator,
    BrowserLaunchConfig,
    ExtensionEngine,
    InvalidStateTransitionError,
    JobState,
    LocatorSpec,
    MediaValidator,
    MidFlightEngineSwitchError,
    NativeMessagingProtocol,
    NativeMessagingSecurityError,
    PlaywrightEngine,
    ProfileConflictError,
    SeleniumEngine,
    VisualStateDetector,
    generate_native_host_manifest,
    is_playwright_available,
    validate_loopback_cdp_endpoint,
)
from runner.store import Store
from runner.video_tools import ffmpeg
from runner.video_tools import run as run_ffmpeg


def _create_sample_mp4(target: Path, *, duration_s: float = 1.0, width: int = 320, height: int = 180) -> Path:
    """Generate a real valid H.264 MP4 test clip via bundled imageio-ffmpeg."""
    target.parent.mkdir(parents=True, exist_ok=True)
    proc = run_ffmpeg(
        [
            ffmpeg(),
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=navy:s={width}x{height}:d={duration_s}:r=15",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(target),
        ],
        timeout=30,
    )
    if proc.returncode != 0 or not target.is_file():
        raise RuntimeError(f"Failed to synthesize test MP4: {proc.stderr}")
    return target


def _create_sample_png(target: Path, *, width: int = 256, height: int = 144, color=(2, 102, 235)) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (width, height), color=color)
    img.save(target, format="PNG")
    return target


def _create_minimal_xlsx(target: Path, rows: list[tuple[str, str]]) -> Path:
    """Build a real OpenXML `.xlsx` file using stdlib `zipfile`."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    row_xml = []
    all_rows = [("prompt", "references"), *rows]
    for r_idx, (col_a, col_b) in enumerate(all_rows, start=1):
        row_xml.append(
            f'<row r="{r_idx}">'
            f'<c r="A{r_idx}" t="inlineStr"><is><t>{col_a}</t></is></c>'
            f'<c r="B{r_idx}" t="inlineStr"><is><t>{col_b}</t></is></c>'
            f"</row>"
        )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(row_xml)}</sheetData></worksheet>"
    )
    with zipfile.ZipFile(target, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)
    return target


class _FixtureStudioServer:
    """Local loopback HTTP fixture simulating Google Flow / Muse DOM, Shadow DOM, model discovery, upload & MP4 download."""

    HTML_PAGE = """<!DOCTYPE html>
<html lang="vi">
<head><meta charset="utf-8"><title>Fixture AI Studio</title></head>
<body>
  <main>
    <select id="model-select" aria-label="Chọn nhóm mô hình" name="model">
      <option value="Veo 3.1 - Fast" selected>Veo 3.1 - Fast (10 credits)</option>
      <option value="Veo 3.1 - Quality">Veo 3.1 - Quality (50 credits)</option>
      <option value="Imagen 4">Imagen 4 (2 credits)</option>
    </select>
    <div id="aspect-chips">
      <button type="button" role="radio">16:9</button>
      <button type="button" role="radio">9:16</button>
    </div>
    <div id="duration-chips">
      <button type="button" role="radio">5s</button>
      <button type="button" role="radio">8s</button>
    </div>
    <input id="ref-upload" type="file" accept="image/png,image/jpeg" />
    <span id="upload-badge">0 files</span>

    <!-- Broken primary selector simulation: prompt box uses fallback .ProseMirror contenteditable -->
    <div class="ProseMirror" role="textbox" contenteditable="true" placeholder="Nhắn tin"></div>

    <!-- Shadow DOM test widget -->
    <div id="shadow-host"></div>

    <button id="gen-btn" type="submit" aria-label="Bắt đầu tạo">Tạo</button>
    <div id="output-zone"></div>
  </main>
  <script>
    const host = document.getElementById('shadow-host');
    const sr = host.attachShadow({mode: 'open'});
    const badge = document.createElement('span');
    badge.id = 'shadow-ready';
    badge.textContent = 'ShadowDOM_OK';
    sr.appendChild(badge);

    document.getElementById('ref-upload').addEventListener('change', (e) => {
      document.getElementById('upload-badge').textContent = (e.target.files ? e.target.files.length : 0) + ' files';
    });

    document.getElementById('gen-btn').addEventListener('click', () => {
      const zone = document.getElementById('output-zone');
      zone.setAttribute('aria-busy', 'true');
      setTimeout(() => {
        zone.removeAttribute('aria-busy');
        const v = document.createElement('video');
        v.src = '/fixture.mp4';
        zone.appendChild(v);
        const dl = document.createElement('a');
        dl.id = 'dl-link';
        dl.href = '/fixture.mp4';
        dl.setAttribute('download', 'fixture_result.mp4');
        dl.setAttribute('aria-label', 'Tải xuống');
        dl.textContent = 'Download MP4';
        zone.appendChild(dl);
      }, 120);
    });
  </script>
</body>
</html>
"""

    def __init__(self, mp4_bytes: bytes):
        self.mp4_bytes = mp4_bytes
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_GET(self):
                if self.path.startswith("/fixture.mp4"):
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Disposition", 'attachment; filename="fixture_result.mp4"')
                    self.send_header("Content-Length", str(len(outer.mp4_bytes)))
                    self.end_headers()
                    self.wfile.write(outer.mp4_bytes)
                    return
                raw = outer.HTML_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class HybridAutomationCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.store = Store(self.data_dir / "studio.sqlite3")
        self.orch = BatchGenerationOrchestrator(self.store, self.data_dir)

    def tearDown(self):
        self.orch.shutdown()
        self.tmp.cleanup()

    def test_32_states_and_strict_transitions(self):
        self.assertEqual(len(JobState), 32)
        enq = self.orch.enqueue_job(prompt="Cinematic eagle flight over misty mountains", provider="muse")
        self.assertTrue(enq["ok"])
        jid = enq["job_id"]
        self.assertEqual(self.orch.get_job(jid)["state"], "QUEUED")

        # Move to SUBMITTING -> point of no return: cannot jump directly back to QUEUED!
        self.orch.state_machine.transition(jid, JobState.OPENING_BROWSER)
        self.orch.state_machine.transition(jid, JobState.CHECKING_AUTH)
        self.orch.state_machine.transition(jid, JobState.READY_TO_SUBMIT)
        self.orch.state_machine.transition(jid, JobState.SUBMITTING)
        with self.assertRaises(InvalidStateTransitionError):
            self.orch.state_machine.transition(jid, JobState.QUEUED)

        # Ambiguous crash/timeout transitions to SUBMISSION_UNKNOWN -> retry_job must refuse blind re-submit!
        self.orch.state_machine.transition(jid, JobState.SUBMISSION_UNKNOWN, error_code="SUBMIT_TIMEOUT")
        refused = self.orch.retry_job(jid)
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["error_code"], "SUBMISSION_UNKNOWN_GUARD")

        # Explicit user resolution unlocks safely
        resolved = self.orch.resolve_submission_unknown(jid, "not_submitted")
        self.assertTrue(resolved["ok"])
        self.assertEqual(resolved["job"]["state"], "QUEUED")

    def test_crash_recovery_reconciles_all_inflight_categories_safely(self):
        j_pre = self.orch.enqueue_job(prompt="Pre-submit job", provider="muse")["job_id"]
        j_sub = self.orch.enqueue_job(prompt="Submitting job at crash moment", provider="muse")["job_id"]
        j_gen = self.orch.enqueue_job(prompt="Generating job at crash moment", provider="muse")["job_id"]
        j_dl = self.orch.enqueue_job(prompt="Downloading job at crash moment", provider="muse")["job_id"]

        self.orch.state_machine.transition(j_pre, JobState.OPENING_BROWSER)
        for jid in (j_sub, j_gen, j_dl):
            self.orch.state_machine.transition(jid, JobState.SUBMITTING)
        self.orch.state_machine.transition(j_gen, JobState.GENERATING)
        self.orch.state_machine.transition(j_dl, JobState.OUTPUT_READY)
        self.orch.state_machine.transition(j_dl, JobState.DOWNLOADING)

        orphan_part = self.orch.downloads.outputs_root / "orphan.mp4.part"
        orphan_part.parent.mkdir(parents=True, exist_ok=True)
        orphan_part.write_bytes(b"partial")

        summary = self.orch.recover_after_crash()
        self.assertEqual(summary["requeued"], 1)
        self.assertEqual(summary["submission_unknown"], 1)
        self.assertEqual(summary["browser_disconnected"], 1)
        self.assertEqual(summary["download_failed"], 1)
        self.assertFalse(orphan_part.exists())
        self.assertEqual(self.orch.get_job(j_pre)["state"], "QUEUED")
        self.assertEqual(self.orch.get_job(j_sub)["state"], "SUBMISSION_UNKNOWN")
        self.assertEqual(self.orch.get_job(j_gen)["state"], "BROWSER_DISCONNECTED")
        self.assertEqual(self.orch.get_job(j_dl)["state"], "DOWNLOAD_FAILED")

    def test_profile_isolation_blocks_concurrent_selenium_and_playwright_collision(self):
        sel_dir = self.orch.sessions.resolve_profile_dir("google_flow", "acc1", "selenium")
        pw_dir = self.orch.sessions.resolve_profile_dir("google_flow", "acc1", "playwright")
        self.assertNotEqual(sel_dir, pw_dir)

        shared_target = self.data_dir / "profiles" / "manual-shared"
        sid = self.orch.sessions.acquire_profile(shared_target, engine="selenium", provider="muse", account_id="acc1")
        with self.assertRaises(ProfileConflictError):
            self.orch.sessions.acquire_profile(shared_target, engine="playwright", provider="muse", account_id="acc1")
        self.orch.sessions.release_session(sid, close_engine=False)
        # Once Selenium releases ownership, Playwright may safely acquire
        sid2 = self.orch.sessions.acquire_profile(shared_target, engine="playwright", provider="muse", account_id="acc1")
        self.assertTrue(sid2.startswith("bs_"))
        self.orch.sessions.release_session(sid2, close_engine=False)

    def test_cdp_loopback_enforcement_and_diagnostics_redaction(self):
        self.assertEqual(validate_loopback_cdp_endpoint("127.0.0.1:9222"), "http://127.0.0.1:9222")
        self.assertEqual(validate_loopback_cdp_endpoint("ws://[::1]:9333/devtools"), "ws://[::1]:9333/devtools")
        for bad in ("http://0.0.0.0:9222", "http://192.168.1.50:9222", "http://user:pass@127.0.0.1:9222", "127.0.0.1:80"):
            with self.assertRaises(ValueError):
                validate_loopback_cdp_endpoint(bad)

        from runner.automation.cdp_diagnostics import CDPSessionService

        with self.assertRaises(PermissionError):
            CDPSessionService.validate_command("Network.getAllCookies")

        self.orch.diagnostics.record_event(
            "network",
            "api_call user@example.com code 482910",
            {
                "url": "https://generativelanguage.googleapis.com/v1beta/models?key=AIzaSySecretKeyValue1234567890",
                "authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.secret",
                "note": "sk-proj1234567890abcdef and OTP 918273",
            },
            severity="error",
        )
        bundle = self.orch.diagnostics.export_redacted_report(self.data_dir / "diag.json")
        serialized = json.dumps(bundle["report"])
        for leaked in ("AIzaSySecretKey", "eyJhbGciOi", "sk-proj1234", "user@example.com", "482910", "918273"):
            self.assertNotIn(leaked, serialized)

    def test_selector_self_healing_requires_postcondition_before_promotion(self):
        self.orch.selectors.register(
            "test_prov",
            "action_btn",
            primary={"type": "id", "value": "old-broken-id"},
            fallbacks=[{"type": "testid", "value": "working-fallback"}],
        )

        class DummyEngine(SeleniumEngine):
            def find_element(self, locator, *, timeout_ms=None):
                spec = locator if isinstance(locator, LocatorSpec) else LocatorSpec.from_dict(locator)
                return {"ok": spec.value == "working-fallback"}

        dummy = DummyEngine()
        # Case 1: Action runs on fallback, but business postcondition returns False -> MUST NOT promote selector_version!
        res_fail = self.orch.discovery.act_and_heal(
            dummy,
            "test_prov",
            "action_btn",
            action_fn=lambda _loc: {"ok": True},
            verify_postcondition=lambda: False,
        )
        self.assertFalse(res_fail["ok"])
        self.assertTrue(res_fail["postcondition_failed"])
        rec1 = self.orch.selectors.get("test_prov", "action_btn")
        self.assertEqual(rec1["selector_version"], 1)
        self.assertEqual(rec1["primary_locator"]["value"], "old-broken-id")
        self.assertEqual(rec1["proposed_locator"]["value"], "working-fallback")

        # Case 2: Business postcondition returns True -> promotes fallback to primary and increments selector_version!
        res_ok = self.orch.discovery.act_and_heal(
            dummy,
            "test_prov",
            "action_btn",
            action_fn=lambda _loc: {"ok": True},
            verify_postcondition=lambda: True,
        )
        self.assertTrue(res_ok["ok"])
        self.assertTrue(res_ok["promoted_selector"])
        rec2 = self.orch.selectors.get("test_prov", "action_btn")
        self.assertEqual(rec2["selector_version"], 2)
        self.assertEqual(rec2["primary_locator"]["value"], "working-fallback")

    def test_dynamic_model_discovery_honesty_and_no_silent_model_switch(self):
        muse_disc = self.orch.model_discovery.discover("muse")
        self.assertFalse(muse_disc["model_selector_supported"])
        fake_muse = self.orch.enqueue_job(prompt="Test", provider="muse", model="Sora-Ultra-99")
        self.assertFalse(fake_muse["ok"])
        self.assertEqual(fake_muse["error_code"], "MODEL_SELECTOR_UNSUPPORTED")

        muse_adapter = self.orch.providers.get("muse")
        self.assertEqual(muse_adapter.select_model("Veo 3.1")["status"], "unsupported")

        unavail_flow = self.orch.enqueue_job(prompt="Test", provider="google_flow", model="Veo-99-NonExistent-Pro")
        self.assertFalse(unavail_flow["ok"])
        self.assertEqual(unavail_flow["error_code"], "MODEL_UNAVAILABLE")

        with self.assertRaises(MidFlightEngineSwitchError):
            self.orch.router.select_engine(
                "google_flow",
                "selenium",
                current_job_state=JobState.GENERATING.value,
                locked_engine="playwright",
            )

    def test_media_validator_and_download_only_retry_with_real_ffmpeg_and_pillow(self):
        validator = MediaValidator(self.store)
        good_mp4 = _create_sample_mp4(self.data_dir / "src" / "clip.mp4", duration_s=1.2, width=320, height=180)
        good_png = _create_sample_png(self.data_dir / "src" / "frame.png", width=320, height=180)

        v_meta = validator.validate_video(good_mp4, requested_duration=1.2)
        self.assertTrue(v_meta["ok"])
        self.assertEqual(v_meta["width"], 320)
        self.assertEqual(v_meta["height"], 180)
        self.assertEqual(v_meta["aspect_ratio"], "16:9")
        self.assertTrue(v_meta["decode_ok"])

        # Strict duration mismatch check
        v_mismatch = validator.validate_video(good_mp4, requested_duration=8.0, duration_tolerance_s=1.0, strict_duration=True)
        self.assertFalse(v_mismatch["ok"])
        self.assertEqual(v_mismatch["error_code"], "DURATION_MISMATCH")

        i_meta = validator.validate_image(good_png)
        self.assertTrue(i_meta["ok"])
        self.assertEqual(i_meta["format"], "PNG")

        # Reject 0-byte, HTML error page, and corrupt MP4
        empty_f = self.data_dir / "src" / "zero.mp4"
        empty_f.write_bytes(b"")
        self.assertEqual(validator.validate_video(empty_f)["error_code"], "EMPTY_FILE")

        html_f = self.data_dir / "src" / "err.mp4"
        html_f.write_bytes(b"<!DOCTYPE html><html><body>502 Bad Gateway</body></html>" * 10)
        self.assertEqual(validator.validate_video(html_f)["error_code"], "HTML_ERROR_PAGE")

        corrupt_f = self.data_dir / "src" / "corrupt.mp4"
        corrupt_f.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\xff" * 600)
        self.assertFalse(validator.validate_video(corrupt_f)["ok"])

        # Collision-free destination naming (never overwrites existing completed outputs)
        ing1 = self.orch.downloads.ingest_bytes(good_png.read_bytes(), job_id="aj_1", media_type="image", filename_stem="hero")
        ing2 = self.orch.downloads.ingest_bytes(good_png.read_bytes(), job_id="aj_2", media_type="image", filename_stem="hero")
        self.assertTrue(ing1["ok"] and ing2["ok"])
        self.assertNotEqual(ing1["path"], ing2["path"])
        self.assertTrue(Path(ing1["path"]).is_file() and Path(ing2["path"]).is_file())

        # Download-Only Retry on a DOWNLOAD_FAILED job (zero prompt re-submission!)
        jid = self.orch.enqueue_job(prompt="Ocean sunrise timelapse", provider="muse")["job_id"]
        self.orch.state_machine.transition(jid, JobState.SUBMITTING)
        self.orch.state_machine.transition(jid, JobState.GENERATING)
        self.orch.state_machine.transition(jid, JobState.OUTPUT_READY)
        self.orch.state_machine.transition(jid, JobState.DOWNLOADING)
        self.orch.state_machine.transition(jid, JobState.DOWNLOAD_FAILED, error_code="NET_DROP")
        attempt_before = self.orch.get_job(jid)["attempt_count"]

        retried = self.orch.retry_job_download(
            jid,
            fetcher=lambda tmp_dest: (tmp_dest.write_bytes(good_mp4.read_bytes()), {"ok": True})[1],
        )
        self.assertTrue(retried["ok"])
        after_job = self.orch.get_job(jid)
        self.assertEqual(after_job["state"], "COMPLETED")
        self.assertEqual(after_job["attempt_count"], attempt_before)  # Generation attempt_count did NOT increment!
        self.assertTrue(Path(after_job["output_path"]).is_file())

    def test_vision_action_validator_and_extension_native_messaging_security(self):
        av = ActionValidator(min_confidence=0.80, max_steps_per_job=3)
        self.assertFalse(av.validate({"action": "click", "coordinates": [1500, 200], "confidence": 0.95}, viewport_width=1280, viewport_height=720)["ok"])
        self.assertTrue(av.validate({"action": "click", "target": "solve recaptcha checkbox", "coordinates": [100, 100], "confidence": 0.99}, viewport_width=1280, viewport_height=720)["captcha_blocked"])
        self.assertTrue(av.validate({"action": "click", "target": "Upgrade billing plan", "coordinates": [100, 100], "confidence": 0.99}, viewport_width=1280, viewport_height=720)["financial_blocked"])
        self.assertFalse(av.validate({"action": "click", "target": "Menu", "coordinates": [100, 100], "confidence": 0.95}, viewport_width=1280, viewport_height=720, step_index=3)["ok"])

        p1 = _create_sample_png(self.data_dir / "f1.png", color=(10, 10, 10)).read_bytes()
        p2 = _create_sample_png(self.data_dir / "f2.png", color=(240, 240, 240)).read_bytes()
        self.assertGreater(VisualStateDetector.frame_motion_ratio(p1, p2), 0.9)

        # Native Messaging round-trip & security blocks
        frame = NativeMessagingProtocol.encode_frame({"type": "ping", "request_id": "r1"})
        decoded = NativeMessagingProtocol.decode_frame(io.BytesIO(frame))
        self.assertEqual(decoded["type"], "ping")

        with self.assertRaises(NativeMessagingSecurityError):
            NativeMessagingProtocol.encode_frame({"type": "run_shell", "cmd": "whoami"})

        evil_body = json.dumps({"protocol": "hanamedia.ext.v2", "type": "pong", "origin": "https://evil.example.com"}).encode()
        import struct
        evil_frame = struct.pack("<I", len(evil_body)) + evil_body
        with self.assertRaises(NativeMessagingSecurityError):
            NativeMessagingProtocol.decode_frame(io.BytesIO(evil_frame))

        manifest = generate_native_host_manifest("/usr/bin/hanamedia-host", "a" * 32)
        self.assertEqual(manifest["allowed_origins"], [f"chrome-extension://{'a' * 32}/"])

        ext_eng = ExtensionEngine()
        with self.assertRaises(NativeMessagingSecurityError):
            ext_eng.evaluate_js("document.cookie")

    def test_idempotency_regenerate_batch_xlsx_and_script_studio_locked_scenes(self):
        j1 = self.orch.enqueue_job(prompt="Golden retriever running on beach", provider="muse")
        j2 = self.orch.enqueue_job(prompt="Golden   retriever running on beach", provider="muse")
        self.assertTrue(j2["deduplicated"])
        self.assertEqual(j1["job_id"], j2["job_id"])

        regen = self.orch.regenerate_job(j1["job_id"])
        self.assertFalse(regen["deduplicated"])
        self.assertNotEqual(regen["job_id"], j1["job_id"])
        self.assertEqual(regen["job"]["regenerate_of_job_id"], j1["job_id"])

        xlsx_path = _create_minimal_xlsx(
            self.data_dir / "batch.xlsx",
            [("Scene A macro raindrop", ""), ("Scene B neon street", "")],
        )
        imp = self.orch.import_batch_file(xlsx_path, provider="muse", kind="video")
        self.assertEqual(imp["created_count"], 2)

        # Native CLI workflow project & scenes batch handoff
        pid = "a" * 32
        sid = "b" * 32
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO projects(id, name, created, updated) VALUES(?, 'Test CLI Project', 1.0, 1.0)",
                (pid,),
            )
            db.execute(
                "INSERT INTO scenes(id, project_id, ordinal, prompt, created, updated) VALUES(?, ?, 1, 'NATIVE_WORKFLOW_SCENE_PROMPT', 1.0, 1.0)",
                (sid, pid),
            )

        pushed = self.orch.enqueue_script_scenes(pid, provider="google_flow", model="Veo 3.1 - Fast")
        self.assertTrue(pushed["ok"])
        self.assertEqual(pushed["created_count"], 1)
        self.assertEqual(pushed["jobs"][0]["prompt"], "NATIVE_WORKFLOW_SCENE_PROMPT")


from runner.automation.selenium_engine import _resolve_chrome_binary


@unittest.skipUnless(_resolve_chrome_binary(), "Google Chrome binary required for live headless browser fixture tests")
class HeadlessBrowserFixtureEndToEndTests(unittest.TestCase):
    """Runs BOTH real `SeleniumEngine` and real `PlaywrightEngine` headless against installed Google Chrome."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        cls.sample_mp4 = _create_sample_mp4(cls.base / "fixture.mp4", duration_s=5.0, width=320, height=180)
        cls.sample_ref = _create_sample_png(cls.base / "ref.png", width=128, height=128)
        cls.fixture = _FixtureStudioServer(cls.sample_mp4.read_bytes())
        cls.fixture.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.fixture.__exit__(None, None, None)
        cls.tmp.cleanup()

    def setUp(self):
        self.run_tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.run_tmp.name)
        self.store = Store(self.data_dir / "studio.sqlite3")
        self.orch = BatchGenerationOrchestrator(self.store, self.data_dir)

    def tearDown(self):
        self.orch.shutdown()
        self.run_tmp.cleanup()

    def _run_full_e2e_on_engine(self, engine_name: str):
        enq = self.orch.enqueue_job(
            prompt=f"End-to-end {engine_name} camera tracking shot through bamboo forest",
            kind="video",
            provider="google_flow",
            model="Veo 3.1 - Quality",
            engine=engine_name,
            references=[str(self.sample_ref)],
            settings={"aspect_ratio": "16:9", "duration": 5},
        )
        self.assertTrue(enq["ok"], enq)
        jid = enq["job_id"]

        res = self.orch.execute_job(
            jid,
            headless=True,
            target_url_override=self.fixture.url,
            poll_interval_s=0.08,
            generation_timeout_s=15.0,
        )
        self.assertTrue(res["ok"], f"{engine_name} E2E failed: {res}")
        self.assertEqual(res["state"], "COMPLETED")
        out_file = Path(res["output_path"])
        self.assertTrue(out_file.is_file())
        self.assertEqual(res["metadata"]["width"], 320)
        self.assertTrue(res["metadata"]["decode_ok"])
        self.assertGreater(res["timings_ms"]["automation_ms"], 0.0)

        # Verify self-healing promoted fallback `.ProseMirror` selector on `google_flow::prompt_box`!
        sel_rec = self.orch.selectors.get("google_flow", "prompt_box")
        self.assertGreaterEqual(sel_rec["selector_version"], 2)

    def test_selenium_engine_full_pipeline_and_shadow_dom(self):
        eng = SeleniumEngine(diagnostics=self.orch.diagnostics)
        try:
            cfg = BrowserLaunchConfig(
                provider="google_flow",
                engine="selenium",
                profile_dir=self.data_dir / "profiles" / "sel-test",
                download_dir=self.data_dir / "dl-sel",
                headless=True,
            )
            self.assertTrue(eng.launch_browser(cfg)["ok"])
            self.assertTrue(eng.navigate(self.fixture.url)["ok"])
            # Pierce Shadow DOM via `>>>`
            shadow_hit = eng.find_element(LocatorSpec(type="css", value="#shadow-host >>> #shadow-ready"))
            self.assertTrue(shadow_hit["ok"])
            self.assertEqual(shadow_hit["text"], "ShadowDOM_OK")
        finally:
            eng.close()

        self._run_full_e2e_on_engine("selenium")

    @unittest.skipUnless(is_playwright_available(), "playwright not installed")
    def test_playwright_engine_full_pipeline_and_shadow_dom(self):
        eng = PlaywrightEngine(diagnostics=self.orch.diagnostics)
        try:
            cfg = BrowserLaunchConfig(
                provider="google_flow",
                engine="playwright",
                profile_dir=self.data_dir / "profiles" / "pw-test",
                download_dir=self.data_dir / "dl-pw",
                headless=True,
            )
            self.assertTrue(eng.launch_browser(cfg)["ok"])
            self.assertTrue(eng.navigate(self.fixture.url)["ok"])
            shadow_hit = eng.find_element(LocatorSpec(type="css", value="#shadow-host >>> #shadow-ready"))
            self.assertTrue(shadow_hit["ok"])
            self.assertEqual(shadow_hit["text"], "ShadowDOM_OK")
        finally:
            eng.close()

        self._run_full_e2e_on_engine("playwright")

    def test_muse_browser_and_multitab_router_run_on_playwright_by_default(self):
        import time

        from runner.engine import Engine
        from runner.muse import MuseBrowser, valid_mp4
        from runner.playwright_driver import PlaywrightChromeDriver, PlaywrightTabRouter, action_chains

        # 1. Both Muse and Google Flow Auto Router default to Playwright across all machines
        self.assertEqual(self.orch.router.select_engine("muse", "auto")["engine"], "playwright")
        self.assertEqual(self.orch.router.select_engine("google_flow", "auto")["engine"], "playwright")

        # 2. Main MuseBrowser launches PlaywrightChromeDriver by default (preserving existing profile dir)
        dl_dir = self.data_dir / "dl-muse-pw"
        browser = MuseBrowser(self.data_dir / "profiles" / "muse-acc1", dl_dir, True)
        try:
            self.assertEqual(browser.engine_name, "playwright")
            self.assertIsInstance(browser.driver, PlaywrightChromeDriver)
            self.assertTrue(Engine.attach_router(browser))
            self.assertIsInstance(browser.router, PlaywrightTabRouter)

            # 3. Multi-tab thread isolation via PlaywrightTabRouter
            tab_urls: dict[str, str] = {}
            barrier = threading.Barrier(2)

            def _tab_worker(idx: int):
                _handle, _fresh = browser.router.acquire()
                try:
                    browser.driver.get(f"{self.fixture.url}/?tab={idx}")
                    barrier.wait(timeout=10)
                    tab_urls[f"w{idx}"] = browser.driver.current_url
                finally:
                    browser.router.release()

            threads = [threading.Thread(target=_tab_worker, args=(i,)) for i in (1, 2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)
            self.assertIn("tab=1", tab_urls["w1"])
            self.assertIn("tab=2", tab_urls["w2"])

            # 4. DOM elements, accessible_name, xpath=.., async script, file input, and real MP4 download
            browser.driver.get(self.fixture.url)
            async_val = browser.driver.execute_async_script(
                "const cb = arguments[arguments.length - 1]; setTimeout(() => cb({ok: true, n: arguments[0] + 5}), 20);",
                37,
            )
            self.assertEqual(async_val, {"ok": True, "n": 42})

            file_inp = browser.driver.find_element("css selector", "input[type='file']")
            file_inp.send_keys(str(self.sample_ref))
            uploaded_count = browser.driver.execute_script("return arguments[0].files.length;", file_inp)
            self.assertEqual(uploaded_count, 1)

            parent_el = file_inp.find_element("xpath", "..")
            self.assertTrue(parent_el.tag_name)
            action_chains(browser.driver).move_to_element(file_inp).perform()

            # Trigger real download via dynamically configured download directory
            custom_dl = self.data_dir / "dl-muse-custom"
            browser.set_download_directory(custom_dl)
            browser.driver.execute_script(
                """
                const a = document.createElement('a');
                a.id = 'pw-dl-test';
                a.href = '/fixture.mp4';
                a.download = 'muse_pw_out.mp4';
                a.setAttribute('aria-label', 'Tải xuống video');
                a.textContent = 'Download';
                document.body.appendChild(a);
                """
            )
            dl_link = browser.named("a", {"Tải xuống video"})
            self.assertIsNotNone(dl_link)
            dl_link.click()

            deadline = time.time() + 10.0
            out_mp4 = custom_dl / "fixture_result.mp4"
            while time.time() < deadline:
                partials = [p for p in custom_dl.iterdir() if p.suffix == ".crdownload"]
                if out_mp4.is_file() and not partials and valid_mp4(out_mp4):
                    break
                time.sleep(0.1)
            self.assertTrue(out_mp4.is_file() and valid_mp4(out_mp4))
        finally:
            browser.close()


class BilingualQtAutomationPanelAndHttpApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.store = Store(self.data_dir / "studio.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_qt_automation_panel_bilingual_and_indeterminate_progress(self):
        from PySide6.QtWidgets import QApplication

        from hanaqt.i18n import i18n
        from hanaqt.pages.automation_panel import AutomationEnginePanel

        _app = QApplication.instance() or QApplication([])

        class DummyWindow:
            def toast(self, *_a, **_kw):
                pass

        class DummyPage( AutomationEnginePanel.__bases__[0] ):
            def __init__(self):
                super().__init__()
                self.api = None
                self.window = DummyWindow()

            def call(self, *_a, **_kw):
                pass

        page = DummyPage()
        panel = AutomationEnginePanel(page, kind="video", collapsed_by_default=False)

        # Muse disables model selector (no fake model dropdown!)
        self.assertFalse(panel.model_cb.isEnabled())

        # Bilingual live switch VI <-> EN (including Setup Extension / Cài Extension button)
        i18n.set_locale("en_US", persist=False)
        self.assertIn("Discover", panel.btn_discover.text())
        self.assertIn("Extension", panel.btn_install_ext.text())
        i18n.set_locale("vi_VN", persist=False)
        self.assertIn("Quét", panel.btn_discover.text())
        self.assertIn("Cài Extension", panel.btn_install_ext.text())

        # Honest indeterminate progress bar (0, 0) on GENERATING job
        panel._on_jobs({
            "jobs": [
                {
                    "job_id": "aj_test1234",
                    "state": "GENERATING",
                    "provider": "google_flow",
                    "engine": "playwright",
                    "resolved_engine": "playwright",
                    "prompt": "Test generating job",
                    "indeterminate_progress": True,
                }
            ]
        })
        self.assertEqual(panel.progress_bar.minimum(), 0)
        self.assertEqual(panel.progress_bar.maximum(), 0)

    def test_extension_one_click_installer_and_live_stdio_bridge(self):
        import time

        import desktop
        from runner.automation import (
            clean_extension_id,
            ensure_playwright_driver,
            run_stdio_native_host,
        )

        # 1. Bundled Playwright driver resolves and is ready
        drv = ensure_playwright_driver()
        self.assertIsNotNone(drv)
        self.assertTrue(os.path.isfile(drv[0]))
        self.assertTrue(os.path.isfile(drv[1]))

        # 2. Chrome Native Messaging argv detection in desktop.py
        ext_32 = "a" * 32
        self.assertTrue(desktop._is_native_messaging_invocation(["HanaMedia.exe", f"chrome-extension://{ext_32}/"]))
        self.assertTrue(desktop._is_native_messaging_invocation(["python", "desktop.py", "--native-messaging-host"]))
        self.assertFalse(desktop._is_native_messaging_invocation(["HanaMedia.exe"]))
        self.assertEqual(clean_extension_id(f"chrome-extension://{ext_32}/"), ext_32)

        # 3. 1-click install_extension creates deterministic manifest key + Native Host JSON + loopback bridge
        orch = BatchGenerationOrchestrator(self.store, self.data_dir)
        try:
            self.assertFalse(orch.router.available_engines()["extension"]["available"])
            inst1 = orch.install_extension(skip_os_registration=True)
            self.assertTrue(inst1["ok"])
            derived_id = inst1["extension_id"]
            self.assertEqual(len(derived_id), 32)
            self.assertTrue(all("a" <= c <= "p" for c in derived_id))
            self.assertTrue(Path(inst1["manifest_path"]).is_file())
            self.assertTrue((Path(inst1["extension_dir"]) / "manifest.json").is_file())
            self.assertGreater(inst1["bridge_port"], 0)

            # Re-installing preserves identical per-install Extension ID across updates
            inst2 = orch.install_extension(skip_os_registration=True)
            self.assertEqual(inst2["extension_id"], derived_id)
            self.assertTrue(orch.router.available_engines()["extension"]["registered"])

            # 4. Simulate Chrome launching stdio Native Host and exchanging real RPC frames with ExtensionEngine
            ext_to_host_r, ext_to_host_w = os.pipe()
            host_to_ext_r, host_to_ext_w = os.pipe()
            host_in = os.fdopen(ext_to_host_r, "rb", buffering=0)
            ext_out = os.fdopen(ext_to_host_w, "wb", buffering=0)
            ext_in = os.fdopen(host_to_ext_r, "rb", buffering=0)
            host_out = os.fdopen(host_to_ext_w, "wb", buffering=0)

            host_thread = threading.Thread(
                target=run_stdio_native_host,
                args=(self.data_dir,),
                kwargs={"stdin_stream": host_in, "stdout_stream": host_out},
                daemon=True,
            )
            host_thread.start()

            def _simulated_chrome_service_worker():
                while True:
                    req = NativeMessagingProtocol.decode_frame(ext_in)
                    if req is None:
                        break
                    if req.get("type") == "ping":
                        pong = NativeMessagingProtocol.encode_frame({
                            "request_id": req.get("request_id", ""),
                            "type": "pong",
                            "ok": True,
                            "origin": "https://flow.google.com",
                        })
                        ext_out.write(pong)
                        ext_out.flush()

            sw_thread = threading.Thread(target=_simulated_chrome_service_worker, daemon=True)
            sw_thread.start()

            try:
                # Wait briefly for loopback handshake to complete
                deadline = time.time() + 3.0
                while time.time() < deadline and not orch.extension_engine.is_connected():
                    time.sleep(0.02)
                self.assertTrue(orch.extension_engine.is_connected())
                self.assertTrue(orch.router.available_engines()["extension"]["available"])
                hc = orch.extension_engine.health_check()
                self.assertTrue(hc["ok"], hc)
                self.assertTrue(hc["connected"])
            finally:
                for stream in (ext_out, host_in, host_out, ext_in):
                    try:
                        stream.close()
                    except OSError:
                        pass
                host_thread.join(timeout=2.0)
                sw_thread.join(timeout=2.0)
        finally:
            orch.shutdown()

    def test_loopback_http_automation_endpoints(self):
        import urllib.error
        import urllib.request

        import app as app_mod
        from runner.engine import Engine

        eng = Engine(self.store, self.data_dir)
        srv = app_mod.AppServer(0, self.store, eng)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # 1. Missing Origin / license must be rejected with 403 Forbidden
            bad_req = urllib.request.Request(
                f"{srv.origin}/api/automation/enqueue",
                data=b'{"prompt":"unauth"}',
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_req, timeout=10)
            self.assertEqual(ctx.exception.code, 403)
            ctx.exception.close()

            # 2. Authorized loopback client with valid Origin + X-Runner-Key + active license succeeds
            srv.license.check = lambda *_a, **_kw: True
            headers = {
                "Origin": srv.origin,
                "X-Runner-Key": srv.secret,
                "Content-Type": "application/json",
            }
            req_st = urllib.request.Request(f"{srv.origin}/api/automation/status", headers=headers)
            with urllib.request.urlopen(req_st, timeout=10) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            self.assertIn("health", st)
            self.assertIn("queue", st)

            body = json.dumps({"prompt": "API enqueue test shot", "provider": "muse", "kind": "video"}).encode("utf-8")
            req_enq = urllib.request.Request(f"{srv.origin}/api/automation/enqueue", data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req_enq, timeout=10) as resp:
                enq = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(enq["ok"])
            self.assertTrue(enq["job_id"].startswith("aj_"))

            # 3. 1-click Extension installer HTTP endpoint
            req_ext = urllib.request.Request(
                f"{srv.origin}/api/automation/install-extension",
                data=b'{"skip_os_registration": true}',
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req_ext, timeout=10) as resp:
                ext_res = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(ext_res["ok"])
            self.assertEqual(len(ext_res["extension_id"]), 32)
            self.assertTrue(ext_res["registered"])
        finally:
            srv.automation.shutdown()
            eng.shutdown()
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
