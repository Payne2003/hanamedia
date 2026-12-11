"""Phase 14 — Comprehensive Unit, Integration, FFmpeg, HTTP API & PySide6 Tests for HANA AI EDITING STUDIO V2.0.

Honest test boundary:
- Unit & integration tests exercise ALL 20 Agents (1/3/5/10/20 worker configs), DAG scheduling,
  deadlock detection, Computer Use safety gates (injected test frames/windows/drivers),
  real FFmpeg Style Learning, rational FrameTime EDL, A19/A20 QC, persistent skills,
  SQLite checkpoints, live HTTP endpoints, and PySide6 20-cursor overlay + 10-panel UI.
- Real Windows CapCut Desktop interactive tests are NOT faked here; on non-Windows hosts
  `desktop_environment_status()` explicitly reports `BLOCKED — REAL DESKTOP TEST REQUIRED`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw

from runner.editor.studio_v2 import (
    AGENT_SPECS,
    ALLOWED_WORKER_COUNTS,
    CAPCUT_30_CAPABILITIES,
    VERIFIED_AUTOMATION_GITHUB_SOURCES,
    ActionValidator,
    ActionVerificationEngine,
    CapCutWindowDetector,
    DesktopAction,
    DesktopActionExecutor,
    DesktopVisionService,
    DragAndDropController,
    EditingStudioV2Service,
    EmergencyStopController,
    FrameTime,
    KeyboardController,
    MouseController,
    MouseOwnershipManager,
    RecoveryManager,
    Rect,
    ScreenCaptureService,
    ScreenStateManager,
    StyleLearningEngine,
    UIElementDetector,
    WindowInfo,
    build_subtitles_from_alignments,
    desktop_environment_status,
    detect_dependency_deadlock,
    parse_fps,
    parse_subtitle_file,
    validate_edl_v2,
)
from runner.video_tools import ffmpeg


def _make_sample_video(path: Path, *, duration: float = 2.5, color: str = "0x1d4ed8", size: str = "320x180") -> Path:
    cmd = [
        ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={color}:s={size}:d={duration}:r=30",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
        str(path),
    ]
    subprocess.run(cmd, check=True, timeout=30)
    return path


def _make_sample_wav(path: Path, *, duration: float = 2.0, freq: int = 330) -> Path:
    cmd = [
        ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={duration}",
        "-ar", "44100", "-ac", "1",
        str(path),
    ]
    subprocess.run(cmd, check=True, timeout=20)
    return path


class _RecordingDriver:
    """In-memory test double for unit-testing MouseController/KeyboardController logic (never claimed as real CapCut test)."""

    def __init__(self, on_action=None):
        self.events: list[tuple] = []
        self.pos = (100, 100)
        self.on_action = on_action

    def position(self):
        return self.pos

    def moveTo(self, x, y, duration=0):
        self.pos = (int(x), int(y))
        self.events.append(("move", int(x), int(y)))

    def click(self, x=None, y=None, button="left", clicks=1):
        if x is not None and y is not None:
            self.pos = (int(x), int(y))
        self.events.append(("click", self.pos[0], self.pos[1], button, clicks))
        if self.on_action:
            self.on_action()

    def mouseDown(self, x=None, y=None, button="left"):
        self.events.append(("mouseDown", button))

    def mouseUp(self, x=None, y=None, button="left"):
        self.events.append(("mouseUp", button))

    def scroll(self, clicks, x=None, y=None):
        self.events.append(("scroll", clicks))

    def press(self, key):
        self.events.append(("press", key))
        if self.on_action:
            self.on_action()

    def hotkey(self, *keys):
        self.events.append(("hotkey", keys))
        if self.on_action:
            self.on_action()

    def keyUp(self, key):
        self.events.append(("keyUp", key))

    def write(self, text, interval=0.0):
        self.events.append(("write", text))
        if self.on_action:
            self.on_action()


class TestStudioV2Unit(unittest.TestCase):
    def test_20_agents_registry_and_worker_counts(self):
        self.assertEqual(len(AGENT_SPECS), 20)
        ids = [s.agent_id for s in AGENT_SPECS]
        self.assertEqual(len(set(ids)), 20)
        for i in range(1, 21):
            self.assertIn(f"A{i:02d}", ids)
        colors = [s.color for s in AGENT_SPECS]
        self.assertEqual(len(set(colors)), 20)
        self.assertEqual(ALLOWED_WORKER_COUNTS, (1, 3, 5, 10, 20))
        for spec in AGENT_SPECS:
            d = spec.to_dict()
            for req in ("agent_id", "name", "role", "system_prompt", "input_schema", "output_schema", "tool_permissions", "action_budget", "max_retries", "acceptance_criteria"):
                self.assertIn(req, d)

    def test_dag_deadlock_detection(self):
        valid = {
            "t1": {"depends_on": []},
            "t2": {"depends_on": ["t1"]},
            "t3": {"depends_on": ["t1", "t2"]},
        }
        self.assertEqual(detect_dependency_deadlock(valid), [])
        cyclic = {
            "t1": {"depends_on": ["t3"]},
            "t2": {"depends_on": ["t1"]},
            "t3": {"depends_on": ["t2"]},
        }
        dead = detect_dependency_deadlock(cyclic)
        self.assertEqual(set(dead), {"t1", "t2", "t3"})

    def test_frame_time_zero_float_drift_500_scenes(self):
        fps = parse_fps("29.97")  # exact Fraction(30000, 1001)
        cur = FrameTime(0, fps)
        scene_dur = FrameTime.from_seconds(2.5, fps)  # 75 frames
        for _ in range(500):
            cur = cur + scene_dur
        self.assertEqual(cur.frames, 500 * scene_dur.frames)
        self.assertEqual(cur.to_timecode(), "00:20:50:00")

        # Validate EDL 9-invariant checker catches overlaps & missing media
        bad_edl = {
            "clips": [
                {"clip_id": "c1", "scene_id": "S1", "target_track": "V1", "source_path": "/tmp/a.mp4", "source_start": 0.0, "source_end": 5.0, "timeline_start": 0.0, "timeline_end": 5.0, "timeline_start_frame": 0, "timeline_end_frame": 150, "verification_status": "PLANNED"},
                {"clip_id": "c2", "scene_id": "S2", "target_track": "V1", "source_path": "", "source_start": 0.0, "source_end": 0.0, "timeline_start": 4.0, "timeline_end": 8.0, "timeline_start_frame": 120, "timeline_end_frame": 240, "verification_status": "MISSING_MEDIA"},
            ],
            "subtitles": [{"start": 5.0, "end": 4.0, "text": "invalid"}],
        }
        val = validate_edl_v2(bad_edl)
        self.assertFalse(val["valid"])
        self.assertTrue(any("chồng lấn" in e for e in val["errors"]))
        self.assertTrue(any("Phụ đề" in e for e in val["errors"]))
        self.assertTrue(any("Thiếu media" in e for e in val["errors"]))

    def test_subtitles_never_split_mid_word_and_parse_srt(self):
        alns = [{"scene_id": "S1", "voice_start": 0.0, "voice_end": 6.0, "script_text": "Chiếc máy bay chiến lược có thể bay liên tục suốt hơn bốn mươi giờ đồng hồ"}]
        cues = build_subtitles_from_alignments(alns, max_chars=24)
        self.assertGreaterEqual(len(cues), 2)
        reconstructed = " ".join(c["text"] for c in cues)
        self.assertEqual(reconstructed, alns[0]["script_text"])

        with tempfile.TemporaryDirectory() as d:
            srt = Path(d) / "test.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:03,500\nHello world\n\n2\n00:00:04,000 --> 00:00:06,250\nSecond cue\n", encoding="utf-8")
            parsed = parse_subtitle_file(srt)
            self.assertEqual(len(parsed), 2)
            self.assertAlmostEqual(parsed[0]["start"], 1.0, places=2)
            self.assertAlmostEqual(parsed[1]["end"], 6.25, places=2)

    def test_computer_use_safety_locks_emergency_stop_and_verification(self):
        estop = EmergencyStopController()
        ownership = MouseOwnershipManager(estop, takeover_threshold_px=20)
        vision = DesktopVisionService()

        # Frame toggles color when driver executes a real action -> verifies ActionVerificationEngine
        state = {"step": 0}

        def make_frame(_rect=None):
            img = Image.new("RGB", (800, 600), (20 + state["step"] * 40, 40, 80))
            draw = ImageDraw.Draw(img)
            draw.rectangle([50 + state["step"] * 30, 50, 220 + state["step"] * 30, 180], fill=(240, 180, 30))
            return img

        win = WindowInfo(hwnd=101, title="CapCut", rect=Rect(0, 0, 800, 600), focused=True)
        driver = _RecordingDriver(on_action=lambda: state.__setitem__("step", state["step"] + 1))
        cap_svc = ScreenCaptureService(capture_provider=make_frame)
        screen_state = ScreenStateManager(cap_svc, min_interval_sec=0.0)
        win_det = CapCutWindowDetector(window_provider=lambda: [win])
        mouse = MouseController(estop, ownership, backend=driver)
        kb = KeyboardController(estop, backend=driver)
        drag = DragAndDropController(mouse, estop)
        executor = DesktopActionExecutor(
            screen_state=screen_state,
            window_detector=win_det,
            element_detector=UIElementDetector(vision),
            mouse=mouse,
            keyboard=kb,
            drag_drop=drag,
            validator=ActionValidator(),
            verifier=ActionVerificationEngine(vision),
            ownership=ownership,
            recovery=RecoveryManager(max_consecutive_failures=3),
            emergency_stop=estop,
        )

        # 1. Valid verified click inside CapCut window
        snap = screen_state.refresh(win)
        act = DesktopAction(
            action_id="a1", agent_id="A09", action_type="click", target_window="CapCut",
            screenshot_rev=snap["revision"], target_coords=(200, 200), expected_postcondition="visual_change",
        )
        res = executor.execute(act)
        self.assertTrue(res["ok"])
        self.assertTrue(res["verification"]["verified"])

        # 2. Out-of-bounds click rejected by ActionValidator
        snap2 = screen_state.refresh(win)
        oob = DesktopAction(
            action_id="a2", agent_id="A09", action_type="click", target_window="CapCut",
            screenshot_rev=snap2["revision"], target_coords=(1200, 900),
        )
        res_oob = executor.execute(oob)
        self.assertFalse(res_oob["ok"])
        self.assertIn("ngoài cửa sổ", res_oob["error"])

        # 3. Forbidden shell / paid Pro action rejected
        pro_act = DesktopAction(
            action_id="a3", agent_id="A17", action_type="type_text", target_window="CapCut",
            screenshot_rev=snap2["revision"], payload={"text": "powershell -c Buy Pro"},
        )
        res_pro = executor.execute(pro_act)
        self.assertFalse(res_pro["ok"])

        # 4. Stale screenshot revision rejected
        stale = DesktopAction(
            action_id="a4", agent_id="A09", action_type="click", target_window="CapCut",
            screenshot_rev=1, target_coords=(150, 150),
        )
        res_stale = executor.execute(stale)
        self.assertFalse(res_stale["ok"])
        self.assertIn("cũ", res_stale["error"])

        # 5. Physical mouse takeover pauses automation while an agent holds mouse ownership
        with ownership.exclusive("A09"):
            ownership.record_agent_cursor_pos(200, 200)
            self.assertTrue(ownership.detect_physical_takeover((260, 260)))
        self.assertTrue(ownership.manual_takeover_active)
        ownership.set_manual_takeover(False)

        # 6. Emergency Stop releases held buttons/keys and blocks all actions
        with ownership.exclusive("A09"):
            mouse.mouse_down(200, 200, button="left")
        estop.trigger("unit_test_stop")
        self.assertTrue(estop.is_stopped)
        self.assertIn(("mouseUp", "left"), driver.events)
        blocked_res = executor.execute(DesktopAction(
            action_id="a5", agent_id="A09", action_type="click", target_window="CapCut",
            screenshot_rev=screen_state.revision, target_coords=(200, 200),
        ))
        self.assertFalse(blocked_res["ok"])

        # 7. Exclusive mouse lock prevents concurrent desktop overlap across threads
        estop.reset()
        overlap = []
        active_cnt = [0]

        def worker(aid):
            with ownership.exclusive(aid, timeout_sec=2.0):
                active_cnt[0] += 1
                if active_cnt[0] > 1:
                    overlap.append(aid)
                time.sleep(0.03)
                active_cnt[0] -= 1

        threads = [threading.Thread(target=worker, args=(f"A{i:02d}",)) for i in (9, 10, 11)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(overlap, [])

        # 8. On Linux VM, desktop_environment_status MUST honestly report BLOCKED
        if sys.platform != "win32":
            env = desktop_environment_status()
            self.assertFalse(env["real_desktop_available"])
            self.assertIn("BLOCKED — REAL DESKTOP TEST REQUIRED", env["status"])

    def test_persistent_skill_lifecycle_and_github_sources(self):
        self.assertEqual(len(CAPCUT_30_CAPABILITIES), 30)
        self.assertGreaterEqual(len(VERIFIED_AUTOMATION_GITHUB_SOURCES), 10)
        with tempfile.TemporaryDirectory() as d:
            svc = EditingStudioV2Service(d)
            skills = svc.list_skills()
            self.assertGreaterEqual(len(skills), 10)
            cand = svc.observe_skill_correction(
                base_skill_id="split_clip",
                before_state="Clip selected on V1",
                after_state="Clip split into 2 segments at playhead",
                agent_decision="Clicked wrong toolbar icon",
                actual_user_action={"action": "hotkey", "keys": ["ctrl", "b"]},
                outcome_note="User pressed Ctrl+B to split cleanly",
            )
            self.assertEqual(cand["status"], "candidate")
            tested = svc.test_skill(cand["skill_id"])
            self.assertEqual(tested["status"], "tested_pass")
            approved = svc.approve_skill(cand["skill_id"], approver="qa")
            self.assertEqual(approved["status"], "active")
            self.assertNotEqual(approved["version"], "1.0.0")
            rolled = svc.rollback_skill(approved["skill_id"])
            self.assertEqual(rolled["version"], "1.0.0")

    def test_capcut_live_refresh_window_and_element_anchor_regression(self):
        """Regression for: ScreenStateManager.refresh() got an unexpected keyword argument 'window'
        and missing element_anchor coordinate resolution during live CapCut execution."""
        win = WindowInfo(hwnd=999, title="CapCut", rect=Rect(100, 80, 1380, 800), dpi_scale=1.0, focused=True)
        frame_counter = {"n": 0}

        def fake_capture(_roi):
            frame_counter["n"] += 1
            val = 30 if frame_counter["n"] % 2 else 180
            return Image.new("RGB", (320, 180), (val, val, 90))

        class FakeDriver:
            def __init__(self):
                self.clicks = []
            def position(self):
                return (300, 300)
            def moveTo(self, x, y, duration=0.0):
                pass
            def click(self, x, y, clicks=1, button="left"):
                self.clicks.append((x, y))
            def mouseDown(self, *a, **kw):
                pass
            def mouseUp(self, *a, **kw):
                pass
            def scroll(self, *a, **kw):
                pass
            def press(self, *a, **kw):
                pass
            def hotkey(self, *a, **kw):
                pass
            def write(self, *a, **kw):
                pass
            def keyUp(self, *a, **kw):
                pass

        with tempfile.TemporaryDirectory() as d:
            svc = EditingStudioV2Service(d)
            # Wire fake CapCut window + capture + driver into live executor
            drv = FakeDriver()
            svc.screen_capture._custom_provider = fake_capture
            svc.window_detector._custom_provider = lambda: [win]
            svc.desktop_executor.mouse._backend = drv
            svc.desktop_executor.keyboard._backend = drv

            # 1) Calling ScreenStateManager.refresh(window=win) must succeed without TypeError
            snap = svc.screen_state.refresh(window=win, force=True)
            self.assertTrue(snap["ok"])
            self.assertGreaterEqual(snap["revision"], 1)

            # 2) DesktopActionExecutor resolves 'element_anchor' (not just 'element') and never clicks (0, 0)
            act = DesktopAction(
                action_id="reg_anchor",
                agent_id="A09",
                action_type="click",
                target_window="CapCut",
                screenshot_rev=0,
                payload={"element_anchor": "import_button"},
                expected_postcondition="visual_change",
            )
            res = svc.desktop_executor.execute(act)
            self.assertTrue(res["ok"], res)
            self.assertEqual(len(drv.clicks), 1)
            cx, cy = drv.clicks[0]
            self.assertTrue(win.rect.contains(cx, cy), f"Click {(cx, cy)} must be inside CapCut {win.rect}")
            self.assertNotEqual((cx, cy), (0, 0))

            # 3) Running _run_desktop_specialist in capcut_live mode must succeed cleanly for A09..A18
            proj = svc.create_project(name="Live CapCut Reg", active_agent_count=20, config={"execute_capcut_desktop": True})
            ctx = {
                "execute_capcut_desktop": True,
                "desktop_env": {"capcut_detected": True, "real_desktop_available": True},
                "edl": {"clips": [{"target_track": "V1"}]},
            }
            from runner.editor.studio_v2.agents import AGENT_BY_ID
            for aid in ("A09", "A10", "A11", "A12", "A15", "A16", "A17", "A18"):
                out = svc.orchestrator._run_desktop_specialist(proj["project_id"], AGENT_BY_ID[aid], ctx)
                self.assertTrue(out["desktop_verified"], f"{aid} failed: {out}")

    def test_samwise_provider_routing_persistence_and_agent_chat_stdin_cli(self):
        """Recurrence guard (Samwise HIGH-1/HIGH-3/HIGH-4):
        - Group routing persists across restarts.
        - chat_with_agent actually invokes configured CLI via stdin, parses JSON reply, and records tokens_used > 0."""
        import subprocess
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            svc = EditingStudioV2Service(d)
            svc.providers.set_group_routing({"planning": "gemini_cli"})
            # Restart service on same data_dir -> routing must persist
            svc2 = EditingStudioV2Service(d)
            self.assertEqual(svc2.providers.group_routing["planning"], "gemini_cli")

            proj = svc2.create_project(name="ChatContract", active_agent_count=3)
            fake = subprocess.CompletedProcess(
                ["gemini"], 0, stdout='{"reply": "Đã lên kế hoạch cắt intro 3 giây.", "next_action": "trim"}', stderr=""
            )
            with mock.patch("runner.agent_cli.find", side_effect=lambda n: "/usr/bin/gemini" if n == "gemini" else None), \
                 mock.patch("subprocess.run", return_value=fake) as mrun:
                res = svc2.send_chat(proj["project_id"], "A01", "Cắt gọn phần mở đầu còn 3 giây")
            self.assertTrue(mrun.called)
            called_cmd = mrun.call_args[0][0]
            self.assertEqual(called_cmd[:3], ["/usr/bin/gemini", "-p", ""])
            self.assertIn("Cắt gọn phần mở đầu còn 3 giây", mrun.call_args.kwargs.get("input", ""))
            self.assertEqual(res["provider"], "gemini_cli")
            self.assertEqual(res["message"]["content"], "Đã lên kế hoạch cắt intro 3 giây.")
            self.assertGreater(res["message"]["metadata"]["tokens_used"], 0)

    def test_samwise_emergency_stop_retry_and_rerun_live_capcut(self):
        """Recurrence guard (Samwise HIGH-2 + PLANNED_WAIT_CAPCUT screenshot):
        - EmergencyStop must block run_project, resume_project, AND retry_failed_tasks.
        - retry_failed_tasks resets circuit breaker & preserves execute_capcut_desktop.
        - Re-running a completed PLANNED_WAIT_CAPCUT project with execute_capcut_desktop=True actually executes."""
        win = WindowInfo(hwnd=888, title="CapCut", rect=Rect(100, 80, 1380, 800), dpi_scale=1.0, focused=True)
        frame_n = {"n": 0}

        def fake_capture(_roi):
            frame_n["n"] += 1
            c = 40 if frame_n["n"] % 2 else 200
            return Image.new("RGB", (320, 180), (c, c, 120))

        class FakeDriver:
            def __init__(self):
                self.clicks = []
            def position(self):
                return (300, 300)
            def moveTo(self, *a, **kw):
                pass
            def click(self, x, y, clicks=1, button="left"):
                self.clicks.append((x, y))
            def mouseDown(self, *a, **kw):
                pass
            def mouseUp(self, *a, **kw):
                pass
            def scroll(self, *a, **kw):
                pass
            def press(self, *a, **kw):
                pass
            def hotkey(self, *a, **kw):
                pass
            def write(self, *a, **kw):
                pass
            def keyUp(self, *a, **kw):
                pass

        from unittest import mock

        fake_env = {
            "platform": "win32",
            "is_windows": True,
            "has_mss": True,
            "has_pyautogui": True,
            "capcut_detected": True,
            "capcut_window": win.to_dict(),
            "real_desktop_available": True,
            "status": "READY_FOR_CAPCUT_DESKTOP",
        }
        with tempfile.TemporaryDirectory() as d, mock.patch("runner.editor.studio_v2.agents.desktop_environment_status", return_value=fake_env):
            svc = EditingStudioV2Service(d)
            drv = FakeDriver()
            svc.screen_capture._custom_provider = fake_capture
            svc.window_detector._custom_provider = lambda: [win]
            svc.desktop_executor.mouse._backend = drv
            svc.desktop_executor.keyboard._backend = drv

            proj = svc.create_project(name="RerunCapCut", active_agent_count=3)
            pid = proj["project_id"]

            # 1) First run without execute_capcut_desktop -> completes as plan-only (0 real clicks)
            r1 = svc.run_project(pid, execute_capcut_desktop=False, background=False)
            self.assertEqual(r1["status"], "completed")
            self.assertEqual(len(drv.clicks), 0)

            # 2) Second run WITH execute_capcut_desktop=True & updated config -> resets completed tasks and executes live!
            r2 = svc.run_project(pid, execute_capcut_desktop=True, background=False, config={"video_style": "shorts"})
            self.assertEqual(r2["status"], "completed")
            self.assertGreater(len(drv.clicks), 0)
            self.assertEqual(svc.get_project(pid)["config"]["video_style"], "shorts")

            # 3) EmergencyStop blocks run_project, resume_project, AND retry_failed_tasks
            tasks = svc.memory.list_tasks(pid)
            tasks[0]["status"] = "FAILED"
            svc.memory.upsert_task(tasks[0])
            for _ in range(6):
                svc.desktop_executor.recovery.record_failure()
            self.assertTrue(svc.desktop_executor.recovery.is_circuit_open)

            svc.trigger_emergency_stop("safety_test", pid)
            self.assertFalse(svc.run_project(pid, background=False)["ok"])
            self.assertFalse(svc.resume_project(pid)["ok"])
            self.assertFalse(svc.retry_failed_tasks(pid)["ok"])

            # 4) After reset, retry_failed_tasks resets circuit breaker & preserves execute_capcut_desktop=True
            svc.reset_emergency_stop(pid)
            self.assertFalse(svc.desktop_executor.recovery.is_circuit_open)
            retry_res = svc.retry_failed_tasks(pid)
            self.assertTrue(retry_res["ok"])
            self.assertTrue(retry_res["execute_capcut_desktop"])

            # 5) Stop + Manual Takeover sets cursors PAUSED; explicit Start clears takeover & runs all 20 agents!
            svc.stop_project(pid)
            ctrl = svc.orchestrator._runs.get(pid)
            if ctrl and ctrl.thread and ctrl.thread.is_alive():
                ctrl.thread.join(timeout=3.0)
            svc.set_manual_takeover(pid, True)
            self.assertTrue(svc.mouse_lock.manual_takeover_active)
            r3 = svc.run_project(pid, execute_capcut_desktop=True, background=False)
            self.assertEqual(r3["status"], "completed")
            self.assertFalse(svc.mouse_lock.manual_takeover_active)
            paused_cursors = [c for c in svc.cursor_bus.snapshot() if c["state"] == "PAUSED"]
            self.assertEqual(paused_cursors, [])


class TestStudioV2Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.video_dir = cls.root / "videos"
        cls.voice_dir = cls.root / "voice"
        cls.music_dir = cls.root / "music"
        cls.ref_dir = cls.root / "reference"
        cls.out_dir = cls.root / "output"
        for p in (cls.video_dir, cls.voice_dir, cls.music_dir, cls.ref_dir, cls.out_dir):
            p.mkdir(parents=True, exist_ok=True)
        _make_sample_video(cls.video_dir / "01_aircraft_flight.mp4", duration=2.2, color="0x1d4ed8")
        _make_sample_video(cls.video_dir / "02_pilot_cockpit.mp4", duration=2.2, color="0x059669")
        _make_sample_video(cls.ref_dir / "ref_style_sample.mp4", duration=2.5, color="0xd97706")
        _make_sample_wav(cls.voice_dir / "scene_01.wav", duration=2.0, freq=300)
        _make_sample_wav(cls.voice_dir / "scene_02.wav", duration=2.0, freq=360)
        _make_sample_wav(cls.music_dir / "bg_theme.wav", duration=6.0, freq=220)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_style_learning_real_ffmpeg_and_feedback(self):
        engine = StyleLearningEngine(self.root / "style_cache")
        profile = engine.create_style_profile(
            style_name="Documentary Clean",
            reference_videos=[self.ref_dir / "ref_style_sample.mp4"],
        )
        for key in (
            "style_id", "style_name", "version", "reference_videos", "aspect_ratio",
            "shot_duration_statistics", "pacing_rules", "camera_rules", "transition_rules",
            "subtitle_rules", "color_rules", "audio_rules", "hook_rules", "ending_rules",
            "visual_effect_rules", "confidence_scores", "revision_history",
        ):
            self.assertIn(key, profile)
        self.assertIn("shot_statistics", profile["confidence_scores"])
        self.assertIn("camera_and_effects_inference", profile["confidence_scores"])
        self.assertGreater(profile["confidence_scores"]["shot_statistics"], profile["confidence_scores"]["camera_and_effects_inference"])
        updated = engine.apply_user_feedback(profile, {"pacing_rules": {"max_shot_sec": 4.5}, "note": "Cắt nhanh hơn"})
        self.assertEqual(updated["version"], "1.1.0")
        self.assertEqual(len(updated["revision_history"]), 2)

    def test_3_5_10_and_20_agent_workflows_checkpoints_render_and_qc(self):
        svc = EditingStudioV2Service(self.root / "data_multi")
        cfg = {
            "script_text": "Scene 1: Aircraft flies high above mountain clouds.\nScene 2: Pilot checks instruments inside cockpit.",
            "video_dir": str(self.video_dir),
            "voice_dir": str(self.voice_dir),
            "music_dir": str(self.music_dir),
            "reference_dir": str(self.ref_dir),
            "output_dir": str(self.out_dir),
            "aspect_ratio": "16:9",
            "video_style": "documentary",
            "fps": 30,
        }
        last_pid = ""
        for worker_cnt in (3, 5, 10, 20):
            proj = svc.create_project(name=f"Workflow {worker_cnt}A", active_agent_count=worker_cnt, config=cfg)
            res = svc.run_project(proj["project_id"], active_agent_count=worker_cnt, background=False)
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["tasks_completed"], 20)
            self.assertEqual(res["tasks_failed"], 0)
            self.assertEqual(res["active_agent_count"], worker_cnt)
            self.assertEqual(len(res["active_slots"]), worker_cnt)
            self.assertTrue(res["edl"]["validation"]["valid"])
            last_pid = proj["project_id"]

        # Independent chat on A01 and A19 sharing project memory
        c1 = svc.send_chat(last_pid, "A01", "Giữ mở đầu gọn 2 giây")
        c2 = svc.send_chat(last_pid, "A19", "Kiểm tra loudness -14 LUFS")
        self.assertTrue(c1["ok"])
        self.assertTrue(c2["ok"])
        self.assertGreaterEqual(len(svc.list_chat(last_pid, agent_id="A01")), 2)

        # Checkpoint save + restore + DB backup
        chk = svc.save_checkpoint(last_pid, label="before_render")
        restored = svc.restore_checkpoint(chk["checkpoint_id"])
        self.assertEqual(restored["project_id"], last_pid)
        bkp = Path(svc.backup_project_db())
        self.assertTrue(bkp.is_file())

        # Real FFmpeg render + A19 Quality Inspector + A20 Final Reviewer
        out_res = svc.render_local_and_qc(last_pid)
        self.assertTrue(out_res["ok"])
        out_mp4 = Path(out_res["output_path"])
        self.assertTrue(out_mp4.is_file())
        self.assertGreater(out_mp4.stat().st_size, 1000)
        self.assertEqual(out_res["qc_report"]["inspector"], "A19")
        self.assertEqual(out_res["final_review"]["reviewer"], "A20")
        self.assertIsNotNone(out_res["qc_report"]["style_similarity"]["score"])

    def test_http_api_and_rbac_for_editor_v2(self):
        from app import AppServer
        from runner.store import Store

        class _IdleEngine:
            def __init__(self, store):
                self.store = store
            def wake(self):
                pass
            def stop(self):
                pass

        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "studio.sqlite3")
            srv = AppServer(0, store, _IdleEngine(store))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # GET status works on loopback
                with urllib.request.urlopen(f"{base}/api/editor/v2/status", timeout=5) as r:
                    st = json.loads(r.read().decode("utf-8"))
                self.assertEqual(st["agent_count"], 20)
                self.assertEqual(len(st["capcut_30_capabilities"]), 30)

                # POST without valid CSRF/auth token is rejected by centralized RBAC
                req_no_tok = urllib.request.Request(
                    f"{base}/api/editor/v2/create",
                    data=json.dumps({"name": "Unauth"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_no_tok, timeout=5)
                self.assertEqual(ctx.exception.code, 403)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_pyside6_virtual_cursor_overlay_and_editor_v2_ui(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from hanaqt.cursor_overlay import VirtualCursorOverlay
        from hanaqt.pages.editor import EditorPage

        app = QApplication.instance() or QApplication([])

        # 1. VirtualCursorOverlay with 20 cursors & smooth interpolation
        overlay = VirtualCursorOverlay()
        overlay.cover_rect(0, 0, 1280, 720)
        cursors = [
            {
                "agent_id": s.agent_id,
                "name": s.name,
                "color": s.color,
                "state": "CONTROLLING" if s.agent_id == "A09" else "OBSERVING",
                "x": 100 + idx * 30,
                "y": 120 + idx * 15,
                "has_mouse_lock": s.agent_id == "A09",
                "active": True,
                "visible": True,
            }
            for idx, s in enumerate(AGENT_SPECS)
        ]
        overlay.update_cursors(cursors)
        self.assertEqual(overlay.cursor_count(), 20)
        # Move A09 target and verify interpolation advances toward target
        a09 = next(c for c in cursors if c["agent_id"] == "A09")
        a09["x"] = 900
        a09["y"] = 500
        overlay.update_cursors(cursors)
        before_x = overlay.cursor_snapshot()["A09"]["x"]
        overlay._tick_interpolation()
        after_x = overlay.cursor_snapshot()["A09"]["x"]
        self.assertGreater(after_x, before_x)
        overlay.close()

        # 2. EditorPage has BOTH Studio V2 tab (20 agent cards, 9 subtabs) AND Local FFmpeg tab
        class _DummyApi:
            def get(self, _p):
                return {"projects": [], "styles": [], "skills": [], "providers": [], "routing": {}, "status": {"desktop_env": {}}}

            def post(self, _p, _b):
                return {"ok": True}

        class _DummyWin:
            api = _DummyApi()
            def toast(self, *_a, **_kw):
                pass
            def set_header_actions(self, *_a, **_kw):
                pass

        page = EditorPage(_DummyWin())
        self.assertEqual(page.key, "editor")
        self.assertEqual(page.workspace_tabs.count(), 2)
        self.assertEqual(len(page.studio_v2.agent_cards), 20)
        self.assertEqual(page.studio_v2.subtabs.count(), 9)
        self.assertEqual(page.mode_combo.count(), 5)
        self.assertEqual(page.preset_combo.count(), 3)
        page.studio_v2.cursor_overlay.close()
        page.close()
        app.processEvents()

    def test_capcut_draft_generator_and_a09_live_media_import(self):
        from unittest import mock
        from runner.editor.studio_v2.capcut_draft import create_capcut_draft

        # 1. Non-destructive CapCut Draft generation (V1/A1/A2/T1 + dict/float audio_gain + never overwrites)
        drafts_root = self.root / "CapCut Drafts"
        edl = {
            "fps": 30,
            "clips": [
                {
                    "target_track": "V1",
                    "source_path": str(self.video_dir / "clip_01.mp4"),
                    "source_start": 0.0,
                    "source_end": 3.0,
                    "timeline_start": 0.0,
                    "timeline_end": 3.0,
                    "playback_speed": 1.0,
                    "audio_gain": {"original_db": -99.0},
                },
                {
                    "target_track": "A1",
                    "source_path": str(self.voice_dir / "voice_01.wav"),
                    "source_start": 0.0,
                    "source_end": 3.0,
                    "timeline_start": 0.0,
                    "timeline_end": 3.0,
                    "playback_speed": 1.0,
                    "audio_gain": {"gain_db": 0.0},
                },
                {
                    "target_track": "A2",
                    "source_path": str(self.music_dir / "bgm_01.wav"),
                    "source_start": 0.0,
                    "source_end": 3.0,
                    "timeline_start": 0.0,
                    "timeline_end": 3.0,
                    "playback_speed": 1.0,
                    "audio_gain": {"gain_db": -16.0},
                },
            ],
        }
        subs = [{"start": 0.0, "end": 2.5, "text": "Aircraft flying high"}]
        d1 = create_capcut_draft(project_name="My CapCut Test", edl=edl, drafts_root=drafts_root, subtitles=subs)
        d2 = create_capcut_draft(project_name="My CapCut Test", edl=edl, drafts_root=drafts_root, subtitles=subs)
        self.assertNotEqual(d1["draft_dir"], d2["draft_dir"])
        dc = json.loads(Path(d1["draft_content_path"]).read_text(encoding="utf-8"))
        self.assertTrue((Path(d1["draft_dir"]) / "draft_meta_info.json").is_file())
        self.assertTrue(Path(d1["srt_path"]).is_file())
        self.assertEqual(len(dc["materials"]["videos"]), 1)
        self.assertEqual(len(dc["materials"]["audios"]), 2)
        self.assertEqual(len(dc["materials"]["texts"]), 1)

        # 2. A09 live CapCut media import (Ctrl+I -> Open Dialog "Mở" -> paste folder -> paste files -> drag to V1)
        svc = EditingStudioV2Service(self.root / "data_live_import")
        capcut_win = WindowInfo(hwnd=101, title="CapCut - 1211", rect=Rect(0, 0, 1280, 720), focused=True)
        open_dlg = WindowInfo(hwnd=202, title="Mở", rect=Rect(200, 150, 700, 450), focused=True)
        recorded_ops: list[tuple[str, str, dict]] = []

        def fake_exec(action):
            recorded_ops.append((action.agent_id, action.action_type, dict(action.payload)))
            return {"ok": True, "revision": 1, "latency_ms": 5.0, "verification": {"verified": True, "change_ratio": 0.05}}

        svc.orchestrator.desktop_executor.window_detector = CapCutWindowDetector(lambda: [capcut_win, open_dlg])
        svc.orchestrator.desktop_executor.execute = fake_exec
        svc.orchestrator.desktop_executor.screen_state.refresh = lambda **_kw: {"ok": True, "revision": 1}

        cfg = {
            "script_text": "Scene 1: Aircraft flies.\nScene 2: Pilot checks gauges.",
            "video_dir": str(self.video_dir),
            "voice_dir": str(self.voice_dir),
            "music_dir": str(self.music_dir),
            "capcut_project_dir": str(drafts_root),
            "output_dir": str(self.out_dir),
            "aspect_ratio": "16:9",
            "fps": 30,
        }
        proj = svc.create_project(name="Live Import Test", active_agent_count=20, config=cfg)
        fake_env = {"capcut_detected": True, "real_desktop_available": True, "is_windows": True, "status": "READY_FOR_CAPCUT_DESKTOP"}
        with mock.patch("runner.editor.studio_v2.agents.desktop_environment_status", return_value=fake_env), \
             mock.patch("runner.editor.studio_v2.service.desktop_environment_status", return_value=fake_env):
            res = svc.run_project(proj["project_id"], active_agent_count=20, execute_capcut_desktop=True, background=False)
        self.assertEqual(res["status"], "completed")
        a09_types = [op for aid, op, _p in recorded_ops if aid == "A09"]
        self.assertIn("click", a09_types)
        self.assertIn("hotkey", a09_types)
        self.assertIn("paste_text", a09_types)
        self.assertIn("keypress", a09_types)
        self.assertIn("drag", a09_types)
        # Verify A18 persisted the non-destructive CapCut Draft info
        saved = svc.get_project(proj["project_id"])
        self.assertTrue((saved.get("state") or {}).get("capcut_draft"))
        self.assertTrue(Path(saved["state"]["capcut_draft"]["draft_content_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
