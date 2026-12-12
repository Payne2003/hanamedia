"""Comprehensive acceptance & unit tests for the rebuilt HanaMedia AI Video Editor.

Exercises real FFmpeg media probing, thumbnail/waveform generation, multi-track
shared commands, track locking, undo/redo, real subprocess CLI agent adapters
(Codex & Claude Code via executable stub), versioned draft review + conflict
detection, timecode notes, project save/reload, legacy v1 migration, online
Wikimedia/GitHub asset safety & offline fallback, real FFmpeg MP4 export &
post-export verification, and PySide6 GUI panel persistence + focus-safe
keyboard shortcuts.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from runner import video_tools
from runner.editor import VideoEditorService
from runner.editor.ai_adapters import ClaudeCodeAdapter, CodexAdapter, build_agent_prompt, parse_agent_plan
from runner.editor.commands import CommandError, execute_command
from runner.editor.exporter import export_timeline_mp4
from runner.editor.media_library import import_online_asset, search_online_assets
from runner.editor.schema import SCHEMA_VERSION, new_project_state

HAS_QT = importlib.util.find_spec("PySide6") is not None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _create_sample_media_folder(folder: Path) -> dict[str, Path]:
    """Generate real sample video (with 1.0s leading silence + 3.0s speech tone),
    background music WAV, and PNG image using the bundled FFmpeg binary."""
    folder.mkdir(parents=True, exist_ok=True)
    ff = video_tools.ffmpeg()
    video_path = folder / "intro_speech.mp4"
    music_path = folder / "bgm_track.wav"
    image_path = folder / "thumb_slide.png"

    # 4.0s video: first 1.0s audio is silent, next 3.0s is 440Hz tone (audibly distinct)
    subprocess.run(
        [
            ff, "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=4.0",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo:d=1.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=3.0",
            "-filter_complex", "[1:a][2:a]concat=n=2:v=0:a=1,aformat=channel_layouts=stereo[aout]",
            "-map", "0:v", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-shortest",
            str(video_path),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    # 6.0s background music track
    subprocess.run(
        [
            ff, "-y",
            "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=44100:duration=6.0",
            "-ac", "2",
            str(music_path),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    # Simple PNG image via Pillow
    from PIL import Image
    img = Image.new("RGB", (640, 360), (24, 96, 210))
    img.save(image_path, "PNG")

    return {"video": video_path, "music": music_path, "image": image_path}


def _write_cli_stub(path: Path) -> Path:
    """Create a real executable subprocess CLI stub mimicking Codex/Claude Code
    returning a valid structured JSON command plan over stdout after reading stdin."""
    script = f"""#!{sys.executable}
import json, re, sys
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

prompt = sys.stdin.read()
vid_match = re.search(r'"clip_id":\\s*"([^"]+)"[^\\}}]*?"kind":\\s*"video"', prompt, re.S)
clip_id = vid_match.group(1) if vid_match else ""
if not clip_id:
    m2 = re.search(r'"kind":\\s*"video"[^\\}}]*?"clip_id":\\s*"([^"]+)"', prompt, re.S)
    clip_id = m2.group(1) if m2 else ""

cmds = [
    {{"type": "set_aspect_ratio", "params": {{"aspect_ratio": "9:16"}}}},
    {{"type": "remove_leading_silence", "params": {{"clip_id": clip_id, "track_id": "V1", "threshold_db": -35.0, "min_silence_sec": 0.25}}}},
    {{"type": "add_text", "params": {{"track_id": "T1", "text": "HanaMedia Short 9:16", "start": 1.0, "duration": 2.0, "x": 0.5, "y": 0.2, "font_size": 52}}}},
    {{"type": "duck_audio", "params": {{"track_id": "A2", "duck_db": -16.0}}}},
    {{"type": "add_effect", "params": {{"track_id": "FX1", "preset_id": "cinematic_warm", "start": 0.0, "duration": 3.0}}}},
]

plan = {{
    "summary": "Đã dựng bản nháp Short 9:16, cắt khoảng lặng đầu, thêm tiêu đề ở giây 1 và giảm nhạc nền xuống -16 dB.",
    "highlights": [
        {{"timecode": 0.0, "label": "Đã bỏ khoảng lặng đầu clip"}},
        {{"timecode": 1.0, "label": "Tiêu đề mở đầu xuất hiện ở giây 1"}},
    ],
    "commands": cmds,
}}
print(json.dumps(plan, ensure_ascii=False))
"""
    path.write_text(script, encoding="utf-8")
    if os.name == "nt":
        cmd_path = path.with_suffix(".cmd")
        cmd_path.write_text(f'@echo off\r\n"{sys.executable}" "{path}" %*\r\n', encoding="utf-8")
        return cmd_path
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class VideoEditorAcceptanceTests(unittest.TestCase):
    """End-to-end acceptance flow matching the user's real editing workflow."""

    @classmethod
    def setUpClass(cls):
        cls._media_tmp = tempfile.TemporaryDirectory()
        cls.media_dir = Path(cls._media_tmp.name) / "sample_media"
        cls.samples = _create_sample_media_folder(cls.media_dir)
        cls.orig_video_sha = _sha256(cls.samples["video"])

    @classmethod
    def tearDownClass(cls):
        cls._media_tmp.cleanup()

    def test_full_end_to_end_acceptance_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "editor_data"
            stub_exe = _write_cli_stub(Path(tmp) / "fake_codex_cli.py")
            codex_adapter = CodexAdapter(binary_finder=lambda _name: str(stub_exe))
            claude_adapter = ClaudeCodeAdapter(binary_finder=lambda _name: str(stub_exe))

            svc = VideoEditorService(
                data_dir,
                adapters={"claude": claude_adapter, "codex": codex_adapter},
            )

            # 1. Create project & import sample folder
            proj = svc.create_project("Nghiệm thu HanaMedia")
            pid = proj["project_id"]
            self.assertEqual(proj["schema"], SCHEMA_VERSION)

            imp = svc.import_folder(pid, self.media_dir)
            self.assertEqual(len(imp["added"]), 3)
            assets = {a["name"]: a for a in imp["project"]["library"]["assets"]}
            self.assertIn("intro_speech.mp4", assets)
            self.assertIn("bgm_track.wav", assets)
            self.assertIn("thumb_slide.png", assets)

            vid_asset = assets["intro_speech.mp4"]
            bgm_asset = assets["bgm_track.wav"]
            self.assertGreater(vid_asset["duration"], 3.5)
            self.assertTrue(Path(vid_asset["thumbnail_path"]).is_file())
            self.assertEqual(len(bgm_asset["waveform"]), 48)
            self.assertGreater(max(bgm_asset["waveform"]), 0.05)

            # 2. Drag/add video to V1, split, trim, move, copy/paste, duplicate, undo/redo
            res = svc.execute(pid, "add_clip", {"asset_id": vid_asset["asset_id"], "track_id": "V1", "start": 0.0})
            v1_clip = res["result"]["clip"]
            cid = v1_clip["clip_id"]

            # Split at 2.0s
            split_res = svc.execute(pid, "split_clip", {"clip_id": cid, "at_time": 2.0})
            right_clip = split_res["result"]["right"]
            right_cid = right_clip["clip_id"]
            v1_clips = [t for t in split_res["project"]["timeline"]["tracks"] if t["id"] == "V1"][0]["clips"]
            self.assertEqual(len(v1_clips), 2)

            # Trim right clip to shorter duration
            trim_res = svc.execute(pid, "trim_clip", {"clip_id": right_cid, "duration": 1.2})
            self.assertAlmostEqual(trim_res["result"]["clip"]["duration"], 1.2, places=2)

            # Duplicate & paste
            dup_res = svc.execute(pid, "duplicate_clips", {"clip_ids": [right_cid]})
            dup_clip = dup_res["result"]["clips"][0]
            paste_res = svc.execute(pid, "paste_clips", {"clips": [dup_clip], "at_time": 4.5})
            self.assertEqual(len(paste_res["result"]["clips"]), 1)

            # Undo back to before split so full 4.0s clip with leading silence is on V1
            u = None
            for _ in range(4):
                u = svc.undo(pid)
            v1_after_undo = [t for t in u["project"]["timeline"]["tracks"] if t["id"] == "V1"][0]["clips"]
            self.assertEqual(len(v1_after_undo), 1)
            self.assertAlmostEqual(v1_after_undo[0]["duration"], vid_asset["duration"], places=1)

            # Redo then undo once to verify redo works cleanly
            r = svc.redo(pid)
            self.assertEqual(len([t for t in r["project"]["timeline"]["tracks"] if t["id"] == "V1"][0]["clips"]), 2)
            u2 = svc.undo(pid)
            v1_restored = [t for t in u2["project"]["timeline"]["tracks"] if t["id"] == "V1"][0]["clips"]
            self.assertEqual(len(v1_restored), 1)

            # 3. Track lock enforcement
            svc.execute(pid, "set_track_state", {"track_id": "V1", "locked": True})
            with self.assertRaises(CommandError):
                svc.execute(pid, "move_clip", {"clip_id": cid, "start": 1.0})
            with self.assertRaises(CommandError):
                svc.execute(pid, "delete_clips", {"clip_ids": [cid]})
            svc.execute(pid, "set_track_state", {"track_id": "V1", "locked": False})

            # 4. Add background music on A2 & initial text on T1 + drag text position
            svc.execute(pid, "add_clip", {"asset_id": bgm_asset["asset_id"], "track_id": "A2", "start": 0.0, "duration": 3.5})
            txt_res = svc.execute(pid, "add_text", {"track_id": "T1", "text": "Nháp ban đầu", "start": 0.2, "duration": 1.0})
            tid = txt_res["result"]["clip"]["clip_id"]
            upd_res = svc.execute(pid, "update_clip", {"clip_id": tid, "x": 0.35, "y": 0.78})
            self.assertAlmostEqual(upd_res["result"]["clip"]["x"], 0.35, places=2)
            self.assertAlmostEqual(upd_res["result"]["clip"]["y"], 0.78, places=2)

            # 5. Send Vietnamese AI Chat request via real subprocess Codex CLI adapter -> Draft
            before_main_version = svc.get_project(pid)["version"]
            run = svc.start_agent_chat(
                pid,
                "codex",
                "Dựng short 9:16, bỏ khoảng lặng đầu, thêm tiêu đề ở giây 1 và giảm nhạc nền dưới giọng.",
            )
            self.assertIn(run["run"]["status"], ("running", "completed"))
            deadline = time.time() + 15.0
            while time.time() < deadline:
                st = svc.get_agent_run(pid)
                if st["status"] != "running":
                    break
                time.sleep(0.05)
            final_run = svc.get_agent_run(pid)
            self.assertEqual(final_run["status"], "completed", f"Agent failed: {final_run}")
            draft_id = final_run["draft_id"]
            self.assertTrue(draft_id)

            # Verify draft content without mutating main timeline
            p_after_ai = svc.get_project(pid)
            self.assertEqual(p_after_ai["version"], before_main_version)
            self.assertEqual(p_after_ai["aspect_ratio"], "16:9")  # main unchanged
            draft = [d for d in p_after_ai["drafts"] if d["draft_id"] == draft_id][0]
            self.assertEqual(draft["aspect_ratio"], "9:16")
            self.assertGreaterEqual(len(draft["highlights"]), 2)
            self.assertEqual(draft["commands_rejected"], [])

            # Verify leading silence was actually detected & trimmed (~1.0s) in the draft
            draft_v1 = [t for t in draft["timeline"]["tracks"] if t["id"] == "V1"][0]["clips"][0]
            self.assertGreaterEqual(draft_v1["source_in"], 0.85)
            self.assertLess(draft_v1["duration"], 3.25)

            # Verify A2 ducked to -16 dB and T1 has title at 1.0s
            draft_a2 = [t for t in draft["timeline"]["tracks"] if t["id"] == "A2"][0]["clips"][0]
            self.assertAlmostEqual(draft_a2["volume_db"], -16.0, places=1)
            draft_t1_texts = [c["text"] for c in [t for t in draft["timeline"]["tracks"] if t["id"] == "T1"][0]["clips"]]
            self.assertIn("HanaMedia Short 9:16", draft_t1_texts)

            # 6. Add timecode note on draft
            note_res = svc.add_note(pid, 1.0, "Kiểm tra tiêu đề ở giây 1", draft_id=draft_id)
            self.assertEqual(note_res["note"]["timecode"], 1.0)

            # 7. Conflict detection: edit main timeline while draft is pending -> approve must report conflict
            svc.execute(pid, "update_clip", {"clip_id": tid, "text": "Người dùng sửa trên bản chính"})
            conflict_res = svc.approve_draft(pid, draft_id, force=False)
            self.assertTrue(conflict_res["conflict"])
            self.assertEqual(svc.get_project(pid)["aspect_ratio"], "16:9")

            # Force approve applies draft cleanly
            approved = svc.approve_draft(pid, draft_id, force=True)
            self.assertFalse(approved.get("conflict", False))
            self.assertEqual(approved["project"]["aspect_ratio"], "9:16")

            # Preview frame renders valid JPEG bytes
            jpg = svc.preview_frame_bytes(pid, 1.2, include_text=True)
            self.assertTrue(jpg.startswith(b"\xff\xd8"))

            # 8. Reload project from disk via a fresh service instance
            svc2 = VideoEditorService(data_dir)
            reloaded = svc2.get_project(pid)
            self.assertEqual(reloaded["aspect_ratio"], "9:16")
            self.assertEqual(len(reloaded["notes"]), 1)
            self.assertEqual(reloaded["drafts"][-1]["status"], "approved")

            # 9. Source overwrite guard
            with self.assertRaises(ValueError):
                export_timeline_mp4(reloaded, self.samples["video"])

            # 10. Real FFmpeg MP4 export & post-export verification
            out_mp4 = Path(tmp) / "exported_short_9x16.mp4"
            job = svc2.start_export(pid, output_path=str(out_mp4), resolution="720p")
            exp_deadline = time.time() + 60.0
            while time.time() < exp_deadline:
                st = svc2.get_export_job(job["job_id"])
                if st["status"] in ("completed", "failed", "cancelled"):
                    break
                time.sleep(0.1)
            final_job = svc2.get_export_job(job["job_id"])
            self.assertEqual(final_job["status"], "completed", f"Export failed: {final_job}")
            self.assertTrue(out_mp4.is_file())
            self.assertGreater(out_mp4.stat().st_size, 5000)

            ver = final_job["result"]["verification"]
            self.assertTrue(ver["passed"], f"Export verification failed: {ver}")
            self.assertEqual(ver["width"], 720)
            self.assertEqual(ver["height"], 1280)
            self.assertTrue(ver["has_audio"])
            self.assertGreater(ver["duration"], 2.0)

            # Confirm source media was NOT modified
            self.assertEqual(_sha256(self.samples["video"]), self.orig_video_sha)


class LegacyMigrationAndOnlineSafetyTests(unittest.TestCase):
    def test_legacy_v1_project_migrates_with_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "editor_data"
            svc = VideoEditorService(data_dir)
            v1_payload = {
                "project_id": "legacy_001",
                "name": "Dự án cũ V1",
                "config": {"aspect_ratio": "16:9", "fps": 30},
                "timeline": {
                    "schema": "hanamedia.timeline.v1",
                    "tracks": {
                        "V1": {
                            "volume_db": 0.0,
                            "muted": False,
                            "clips": [
                                {"clip_id": "c1", "source": "/tmp/a.mp4", "timeline_in": 0.0, "timeline_out": 4.0, "source_in": 0.5, "source_out": 4.5},
                                {"clip_id": "c2", "source": "/tmp/b.mp4", "timeline_in": 4.0, "timeline_out": 8.0, "source_in": 0.0, "source_out": 4.0},
                            ],
                        },
                        "A1": {
                            "volume_db": -2.0,
                            "muted": False,
                            "clips": [
                                {"clip_id": "a1", "source": "/tmp/voice.wav", "timeline_in": 0.0, "timeline_out": 7.5, "source_in": 0.0, "source_out": 7.5},
                            ],
                        },
                    },
                },
            }
            v1_file = svc.projects_dir / "legacy_001.json"
            v1_file.write_text(json.dumps(v1_payload, ensure_ascii=False), encoding="utf-8")

            migrated = svc.get_project("legacy_001")
            self.assertEqual(migrated["schema"], SCHEMA_VERSION)
            self.assertEqual(migrated["name"], "Dự án cũ V1")
            self.assertTrue((svc.projects_dir / "legacy_001.v1.bak").is_file())
            v1_clips = [t for t in migrated["timeline"]["tracks"] if t["id"] == "V1"][0]["clips"]
            a1_clips = [t for t in migrated["timeline"]["tracks"] if t["id"] == "A1"][0]["clips"]
            self.assertEqual(len(v1_clips), 2)
            self.assertEqual(len(a1_clips), 1)
            self.assertAlmostEqual(v1_clips[0]["source_in"], 0.5, places=2)

    def test_online_search_metadata_license_filter_and_offline_resilience(self):
        wikimedia_resp = {
            "query": {
                "pages": {
                    "101": {
                        "title": "File:Sunset_Vietnam.jpg",
                        "imageinfo": [{
                            "url": "https://upload.wikimedia.org/sunset.jpg",
                            "thumburl": "https://upload.wikimedia.org/thumb/sunset.jpg",
                            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Sunset_Vietnam.jpg",
                            "mime": "image/jpeg",
                            "width": 1920,
                            "height": 1080,
                            "extmetadata": {
                                "Artist": {"value": "<a>Nguyen Van A</a>"},
                                "LicenseShortName": {"value": "CC BY-SA 4.0"},
                            },
                        }],
                    }
                }
            }
        }
        with mock.patch("runner.editor.media_library._http_get_json", return_value=wikimedia_resp):
            res = search_online_assets("sunset", provider="wikimedia")
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["items"]), 1)
            item = res["items"][0]
            self.assertEqual(item["kind"], "image")
            self.assertEqual(item["author"], "Nguyen Van A")
            self.assertEqual(item["license"], "CC BY-SA 4.0")
            self.assertEqual(item["source"], "Wikimedia Commons")

        # GitHub repo WITHOUT license must be rejected cleanly
        def fake_gh_no_license(url, **_kw):
            if "/git/trees/" not in url:
                return {"license": None, "owner": {"login": "anon"}, "default_branch": "main"}
            return {"tree": []}

        with mock.patch("runner.editor.media_library._http_get_json", side_effect=fake_gh_no_license):
            res_unlic = search_online_assets("https://github.com/anon/unlicensed", provider="github")
            self.assertFalse(res_unlic["ok"])
            self.assertIn("giấy phép", res_unlic["error"])

        # GitHub repo WITH MIT license: filters out .py code, allows safe preset JSON only
        def fake_gh_mit(url, **_kw):
            if "/git/trees/" not in url:
                return {
                    "license": {"spdx_id": "MIT", "name": "MIT License"},
                    "owner": {"login": "hanademo"},
                    "default_branch": "main",
                }
            return {
                "tree": [
                    {"type": "blob", "path": "evil_script.py", "size": 500},
                    {"type": "blob", "path": "presets/warm_preset.json", "size": 120},
                ]
            }

        with mock.patch("runner.editor.media_library._http_get_json", side_effect=fake_gh_mit):
            res_mit = search_online_assets("https://github.com/hanademo/fx", provider="github")
            self.assertTrue(res_mit["ok"])
            titles = [i["title"] for i in res_mit["items"]]
            self.assertNotIn("evil_script.py", titles)
            self.assertIn("warm_preset.json", titles)
            self.assertEqual(res_mit["items"][0]["license"], "MIT")

        # Safe preset import validates parameters without executing code
        preset_bytes = json.dumps({"preset_id": "cinematic_warm", "params": {"contrast": 1.2, "saturation": 1.3}}).encode("utf-8")

        class _FakeResp:
            def __enter__(self):
                return self
            def __exit__(self, *_a):
                return False
            def read(self, _n=-1):
                return preset_bytes

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("urllib.request.urlopen", return_value=_FakeResp()):
                imported = import_online_asset(
                    {
                        "kind": "effect_preset",
                        "title": "warm_preset.json",
                        "download_url": "https://raw.githubusercontent.com/hanademo/fx/main/presets/warm_preset.json",
                        "author": "hanademo",
                        "license": "MIT",
                        "source": "GitHub (hanademo/fx)",
                    },
                    Path(tmp) / "cache",
                    Path(tmp) / "thumbs",
                )
                self.assertEqual(imported["kind"], "effect_preset")
                self.assertEqual(imported["preset_id"], "cinematic_warm")

            # Offline failure keeps local service functional
            with mock.patch("runner.editor.media_library._http_get_json", side_effect=urllib.error.URLError("offline")):
                off = search_online_assets("sunset", provider="wikimedia")
                self.assertFalse(off["ok"])
                self.assertIn("thư viện cục bộ vẫn hoạt động", off["error"])
            local_svc = VideoEditorService(Path(tmp) / "local_data")
            p = local_svc.create_project("Offline project")
            self.assertEqual(p["name"], "Offline project")

    def test_command_security_and_missing_cli_guidance(self):
        proj = new_project_state(name="Security Test")
        with self.assertRaises(CommandError):
            execute_command(proj["timeline"], "run_shell", {"cmd": "rm -rf /"}, library=proj["library"])

        adapter = ClaudeCodeAdapter(binary_finder=lambda _n: None)
        st = adapter.status()
        self.assertFalse(st["installed"])
        self.assertFalse(st["ready"])
        self.assertIn("claude-code", st["guide"])

        plan = parse_agent_plan('```json\n{"summary": "OK", "highlights": [{"timecode": 1, "label": "A"}], "commands": []}\n```')
        self.assertEqual(plan["summary"], "OK")
        self.assertEqual(len(plan["highlights"]), 1)

        prompt_text = build_agent_prompt(proj, "Test", base_timeline=proj["timeline"])
        self.assertIn("TUYỆT ĐỐI KHÔNG chạy lệnh shell", prompt_text)


@unittest.skipUnless(HAS_QT, "PySide6 chưa được cài")
class VideoEditorQtGuiTests(unittest.TestCase):
    """Verify PySide6 EditorPage UI: panel hide/show persistence, focus-safe shortcuts,
    real HTTP loopback API wiring, and interactive text overlay drag."""

    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        cls.qapp = QApplication.instance() or QApplication([])

    def test_gui_layout_toggle_persistence_and_focus_safe_shortcuts(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from hanaqt.pages import editor as editor_mod

        class DummyAPI:
            def get(self, *_a, **_kw):
                return {}
            def get_bytes(self, *_a, **_kw):
                return b""
            def post(self, *_a, **_kw):
                return {}

        class FakeWindow:
            api = DummyAPI()
            toasts: list[str] = []
            def toast(self, msg, error=False):
                self.toasts.append(msg)
            def __getattr__(self, _name):
                return lambda *_a, **_kw: None

        class MemPrefs:
            def __init__(self):
                self.store: dict[str, str] = {}
            def get_json(self, key, default=None):
                raw = self.store.get(key)
                return json.loads(raw) if raw is not None else default
            def set_json(self, key, val):
                self.store[key] = json.dumps(val)

        mem_prefs = MemPrefs()
        with mock.patch.object(editor_mod, "prefs", mem_prefs):
            win = FakeWindow()
            page = editor_mod.EditorPage(win)
            page.resize(1400, 900)
            page.show()
            self.qapp.processEvents()

            # Hide panels -> verify toggle buttons remain visible/unchecked and state persists
            page.set_panel_visible("ai", False)
            page.set_panel_visible("library", False)
            page.set_panel_visible("inspector", False)
            page.set_panel_visible("toolbar", False)
            self.qapp.processEvents()

            self.assertTrue(page.ai_panel.isHidden())
            self.assertTrue(page.library_panel.isHidden())
            self.assertTrue(page.inspector_panel.isHidden())
            self.assertTrue(page.timeline_toolbar.isHidden())
            self.assertFalse(page.toggle_ai_btn.isChecked())
            self.assertFalse(page.toggle_lib_btn.isChecked())
            self.assertFalse(page.toggle_tb_btn.isChecked())

            # Re-instantiate EditorPage -> must restore saved hidden layout
            page2 = editor_mod.EditorPage(win)
            page2.resize(1400, 900)
            page2.show()
            self.qapp.processEvents()
            self.assertTrue(page2.ai_panel.isHidden())
            self.assertTrue(page2.library_panel.isHidden())
            self.assertTrue(page2.timeline_toolbar.isHidden())

            # Restore all panels via clear restore buttons
            for k in ("ai", "library", "inspector", "toolbar"):
                page2.set_panel_visible(k, True)
            self.qapp.processEvents()
            self.assertFalse(page2.ai_panel.isHidden())
            self.assertFalse(page2.library_panel.isHidden())
            self.assertFalse(page2.timeline_toolbar.isHidden())
            self.assertTrue(page2.toggle_ai_btn.isChecked())

            # Focus-safe shortcuts:
            # 1) When focus is inside chat_input -> Space & S MUST NOT be intercepted
            called = []
            page2.toggle_play = lambda: called.append("play")
            page2.split_selected_at_playhead = lambda: called.append("split")
            page2.undo = lambda: called.append("undo")
            page2.redo = lambda: called.append("redo")

            page2.chat_input.setFocus()
            self.qapp.processEvents()
            ev_space = QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier, " ")
            ev_s = QKeyEvent(QEvent.KeyPress, Qt.Key_S, Qt.NoModifier, "s")
            self.assertFalse(page2._shortcut_filter.eventFilter(page2.chat_input, ev_space))
            self.assertFalse(page2._shortcut_filter.eventFilter(page2.chat_input, ev_s))
            self.assertEqual(called, [])

            # 2) When focus is on lib_search (QLineEdit) -> shortcuts MUST NOT fire
            page2.lib_search.setFocus()
            self.qapp.processEvents()
            self.assertFalse(page2._shortcut_filter.eventFilter(page2.lib_search, ev_space))
            self.assertEqual(called, [])

            # 3) When focus is on timeline_canvas -> shortcuts MUST fire
            page2.timeline_canvas.setFocus()
            self.qapp.processEvents()
            self.assertTrue(page2._shortcut_filter.eventFilter(page2.timeline_canvas, ev_space))
            self.assertTrue(page2._shortcut_filter.eventFilter(page2.timeline_canvas, ev_s))
            ev_undo = QKeyEvent(QEvent.KeyPress, Qt.Key_Z, Qt.ControlModifier, "")
            ev_redo = QKeyEvent(QEvent.KeyPress, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier, "")
            self.assertTrue(page2._shortcut_filter.eventFilter(page2.timeline_canvas, ev_undo))
            self.assertTrue(page2._shortcut_filter.eventFilter(page2.timeline_canvas, ev_redo))
            self.assertEqual(called, ["play", "split", "undo", "redo"])

            page.close()
            page2.close()

    def test_real_http_editor_routes_smoke(self):
        """Verify live backend HTTP routes /api/editor/* work end-to-end."""
        import app as backend
        from hanaqt.api import ApiClient

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"HOME": tmp, "USERPROFILE": tmp}, clear=False):
                server, engine, instance = backend.start_runner(port=0)
                t = threading.Thread(target=server.serve_forever, daemon=True)
                t.start()
                try:
                    client = ApiClient(server.origin)
                    client.state()
                    caps = client.get("/api/editor/capabilities")
                    self.assertIn("commands", caps)
                    self.assertIn("claude", caps["agents"])
                    self.assertIn("codex", caps["agents"])

                    created = client.post("/api/editor/create", {"name": "HTTP Test"})
                    pid = created["project_id"]

                    added = client.post("/api/editor/command", {
                        "project_id": pid,
                        "type": "add_text",
                        "params": {"track_id": "T1", "text": "Xin chào", "start": 0.5, "duration": 2.0},
                    })
                    self.assertTrue(added["result"]["ok"])

                    noted = client.post("/api/editor/note-add", {
                        "project_id": pid,
                        "timecode": 0.5,
                        "text": "Ghi chú HTTP",
                    })
                    self.assertEqual(len(noted["project"]["notes"]), 1)

                    undone = client.post("/api/editor/undo", {"project_id": pid})
                    self.assertEqual(len([t for t in undone["project"]["timeline"]["tracks"] if t["id"] == "T1"][0]["clips"]), 0)

                    redone = client.post("/api/editor/redo", {"project_id": pid})
                    self.assertEqual(len([t for t in redone["project"]["timeline"]["tracks"] if t["id"] == "T1"][0]["clips"]), 1)

                    frame = client.get_bytes(f"/api/editor/preview/{pid}?t=1.0&text=1")
                    self.assertTrue(frame.startswith(b"\xff\xd8"))
                    self.assertIn("gemini", caps["agents"])
                    self.assertIsInstance(caps["agents"]["claude"].get("models"), list)
                finally:
                    server.shutdown()
                    backend.stop_runner(server, engine, instance, wait=2)

    def test_agent_chat_model_selection_and_attachments(self):
        """Verify model override + attached media & script files reach CLI adapter safely."""
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "editor_data"
            captured_file = Path(tmp) / "captured_args_and_stdin.json"
            spy_py = Path(tmp) / "spy_cli.py"
            spy_py.write_text(
                f"""#!{sys.executable}
import json, sys
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
stdin_text = sys.stdin.read()
with open({str(captured_file)!r}, "w", encoding="utf-8") as f:
    json.dump({{"argv": sys.argv[1:], "stdin": stdin_text}}, f, ensure_ascii=False)
print(json.dumps({{"summary": "Đã đọc kịch bản và ảnh đính kèm", "highlights": [], "commands": []}}, ensure_ascii=False))
""",
                encoding="utf-8",
            )
            if os.name == "nt":
                spy_exe = spy_py.with_suffix(".cmd")
                spy_exe.write_text(f'@echo off\r\n"{sys.executable}" "{spy_py}" %*\r\n', encoding="utf-8")
            else:
                spy_py.chmod(spy_py.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                spy_exe = spy_py

            script_file = Path(tmp) / "kichban.txt"
            script_file.write_text("Cảnh 1: Mở đầu ấn tượng trong 2 giây.", encoding="utf-8")
            img_file = Path(tmp) / "bia.png"
            from PIL import Image
            Image.new("RGB", (320, 180), (10, 40, 90)).save(img_file, "PNG")

            adapter = CodexAdapter(binary_finder=lambda _n: str(spy_exe))
            svc = VideoEditorService(data_dir, adapters={"codex": adapter})
            pid = svc.create_project("Attach Test")["project_id"]

            # Reject unsafe model name
            with self.assertRaises(ValueError):
                adapter.invoke("hi", cwd=Path(tmp), model_override="gpt-5; rm -rf /")

            res = svc.start_agent_chat(
                pid,
                "codex",
                "Dựng theo kịch bản đính kèm",
                model="gpt-5.4",
                attachments=[str(script_file), str(img_file)],
                background=False,
            )
            self.assertEqual(res["run"]["status"], "completed")
            self.assertEqual(res["run"]["model"], "gpt-5.4")
            captured = json.loads(captured_file.read_text(encoding="utf-8"))
            self.assertIn("gpt-5.4", captured["argv"])
            self.assertIn("Cảnh 1: Mở đầu ấn tượng trong 2 giây.", captured["stdin"])
            self.assertIn("bia.png", captured["stdin"])
            # Attached media auto-added to library
            lib_names = [a["name"] for a in res["project"]["library"]["assets"]]
            self.assertIn("bia.png", lib_names)
            # Saved user message carries attachment metadata & model
            user_msg = [m for m in res["project"]["chat"] if m["role"] == "user"][-1]
            self.assertEqual(user_msg["model"], "gpt-5.4")
            self.assertEqual(len(user_msg["attachments"]), 2)

    def test_gui_model_picker_attachments_and_collapsible_sidebar(self):
        """Verify EditorPage model picker/attachments/video frame + MainWindow collapsible sidebar."""
        from PySide6.QtGui import QImage
        from hanaqt.pages import editor as editor_mod
        from hanaqt import app as app_mod

        class DummyAPI:
            ready = False
            def get(self, *_a, **_kw):
                return {}
            def get_bytes(self, *_a, **_kw):
                return b""
            def post(self, *_a, **_kw):
                return {}
            def state(self):
                return {}

        class FakeWindow:
            api = DummyAPI()
            toasts: list[str] = []
            def toast(self, msg, error=False):
                self.toasts.append(msg)
            def __getattr__(self, _name):
                return lambda *_a, **_kw: None

        # 1. EditorPage model picker, attachments, timecode insertion, speed, and QImage frame
        page = editor_mod.EditorPage(FakeWindow())
        page.capabilities = {
            "agents": {
                "claude": {"name": "Claude Code", "ready": True, "models": ["claude-sonnet-4-5", "claude-opus-4-1"], "default_model": "claude-sonnet-4-5"},
                "codex": {"name": "Codex", "ready": True, "models": ["gpt-5.4"], "default_model": "gpt-5.4"},
                "gemini": {"name": "Gemini CLI", "ready": False, "models": ["gemini-2.5-pro"], "guide": "Chưa cài"},
            }
        }
        page._update_agent_status_banner()
        self.assertGreaterEqual(page.model_combo.findData("claude-sonnet-4-5"), 0)
        page.model_combo.setCurrentText("claude-opus-4-1")
        self.assertEqual(page._selected_chat_model(), "claude-opus-4-1")

        page.chat_attachments = ["/tmp/demo.mp4", "/tmp/script.txt"]
        page._render_attachment_chips()
        self.assertFalse(page.attach_strip.isHidden())
        page.remove_chat_attachment("/tmp/demo.mp4")
        self.assertEqual(page.chat_attachments, ["/tmp/script.txt"])

        page.playhead = 4.2
        page.insert_playhead_into_chat()
        self.assertIn("00:04.2", page.chat_input.toPlainText())

        page.cycle_playback_rate()
        self.assertEqual(page.playback_rate, 1.5)
        self.assertEqual(page.speed_btn.text(), "1.5×")

        img = QImage(64, 64, QImage.Format_RGB32)
        img.fill(0xFF112233)
        page.preview_canvas.set_frame_image(img)
        self.assertIsNotNone(page.preview_canvas._frame_pixmap)
        page.close()

        # 2. MainWindow collapsible sidebar
        class MemPrefs:
            def __init__(self):
                self.d: dict[str, str] = {}
            def get(self, k, default=""):
                return self.d.get(k, default)
            def set(self, k, v):
                self.d[k] = str(v)

        with mock.patch.object(app_mod, "prefs", MemPrefs()), \
             mock.patch.object(app_mod.MainWindow, "refresh", lambda _s: None), \
             mock.patch.object(app_mod.MainWindow, "load_features", lambda _s: None):
            mw = app_mod.MainWindow(DummyAPI(), "Test")
            self.assertEqual(mw.sidebar.width(), 236)
            mw.toggle_sidebar()
            self.assertEqual(mw.sidebar.width(), 64)
            self.assertTrue(mw._sidebar_collapsed)
            self.assertEqual(mw.sidebar_toggle_btn.text(), "»")
            mw.toggle_sidebar()
            self.assertEqual(mw.sidebar.width(), 236)
            self.assertFalse(mw._sidebar_collapsed)
            mw.timer.stop()
            mw.feature_timer.stop()
            mw.deleteLater()


if __name__ == "__main__":
    unittest.main()
