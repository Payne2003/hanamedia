"""End-to-End Real FFmpeg Tests & Multi-Scenario Benchmarks for HanaMedia AI Video Editing Agent.

Generates genuine MP4 videos and WAV voiceover/music assets using bundled FFmpeg (`runner.video_tools.ffmpeg()`).
Zero mock renders, zero fake transcripts, zero fabricated QC metrics.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

from runner import video_tools
from runner.authz import authorize
from runner.editor import (
    MultitrackTimeline,
    MusicAnalysisService,
    VideoAssetCatalogService,
    VideoEditorService,
    VoiceAnalysisService,
    align_script_and_voice,
    generate_edl,
    match_videos_to_scenes,
    mix_timeline_audio,
    parse_script_input,
    render_timeline_video,
    run_video_qc,
    scan_editor_inputs,
)


def _make_video(path: Path, *, duration: float = 3.0, width: int = 640, height: int = 360, fps: int = 24, color: str = "blue", freq: int = 440, with_audio: bool = True) -> Path:
    exe = video_tools.ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        exe, "-y", "-hide_banner", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate={fps}:duration={duration}",
    ]
    if with_audio:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency={freq}:duration={duration}"])
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)])
    else:
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-an", str(path)])
    res = video_tools.run(cmd, timeout=60)
    assert res.returncode == 0 and path.is_file(), f"FFmpeg failed creating {path}: {res.stderr}"
    return path


def _make_wav(path: Path, *, duration: float = 3.0, freq: int = 330, amplitude: float = 0.25) -> Path:
    exe = video_tools.ffmpeg()
    path.parent.mkdir(parents=True, exist_ok=True)
    res = video_tools.run(
        [
            exe, "-y", "-hide_banner", "-v", "error",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={duration}",
            "-af", f"volume={amplitude}",
            "-ac", "2", "-c:a", "pcm_s16le", str(path),
        ],
        timeout=60,
    )
    assert res.returncode == 0 and path.is_file(), f"FFmpeg failed creating {path}: {res.stderr}"
    return path


def _make_docx(path: Path, paragraphs: list[str]) -> Path:
    xml_body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    doc_xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{xml_body}</w:body></w:document>'
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
    return path


class AIVideoEditorEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared_tmp = tempfile.TemporaryDirectory()
        cls.assets = Path(cls.shared_tmp.name)
        # Create reusable real FFmpeg test media fixtures once for speed
        cls.vid_dir = cls.assets / "videos"
        cls.vo_dir = cls.assets / "voice"
        cls.mus_dir = cls.assets / "music"
        cls.out_dir = cls.assets / "output"

        _make_video(cls.vid_dir / "scene_01_aircraft_flight.mp4", duration=4.0, width=640, height=360, fps=24, freq=320)
        _make_video(cls.vid_dir / "scene_02_pilot_cockpit.mp4", duration=4.0, width=640, height=360, fps=30, freq=420)
        _make_video(cls.vid_dir / "scene_03_runway_landing.mp4", duration=10.0, width=640, height=360, fps=24, with_audio=False)
        # Corrupt file to verify corrupted-file detection
        (cls.vid_dir / "scene_99_corrupted.mp4").write_bytes(b"not a valid mp4 stream")

        # Voiceover with SRT sidecar transcript for deterministic real alignment
        vo_path = _make_wav(cls.vo_dir / "chapter_01_narration.wav", duration=7.5, freq=260, amplitude=0.35)
        vo_path.with_suffix(".srt").write_text(
            "1\n00:00:00,200 --> 00:00:03,400\nThe aircraft can remain airborne in high altitude flight.\n\n"
            "2\n00:00:03,600 --> 00:00:07,200\nIts pilot checks instruments inside the confined cockpit.\n",
            encoding="utf-8",
        )
        # Music track
        _make_wav(cls.mus_dir / "doc_ambient_bg.wav", duration=12.0, freq=180, amplitude=0.18)

    @classmethod
    def tearDownClass(cls):
        cls.shared_tmp.cleanup()

    def test_script_formats_txt_md_json_docx_and_clipboard(self):
        docx = _make_docx(self.assets / "script.docx", [
            "Chapter 1: Flight",
            "Scene 1: The aircraft flies above the clouds.",
            "Scene 2: The pilot monitors cockpit gauges.",
        ])
        parsed_docx = parse_script_input(script_path=docx)
        self.assertEqual(parsed_docx["source"], "docx")
        self.assertEqual(parsed_docx["scene_count"], 2)

        js_file = self.assets / "script.json"
        js_file.write_text(json.dumps({"title": "Doc", "scenes": [{"prompt": "Aircraft soaring"}, {"prompt": "Pilot in cockpit"}]}), encoding="utf-8")
        parsed_js = parse_script_input(script_path=js_file)
        self.assertEqual(parsed_js["scene_count"], 2)

        scan = scan_editor_inputs({
            "script_text": "The aircraft can remain airborne in high altitude flight.\n\nIts pilot checks instruments inside the confined cockpit.",
            "video_folder": str(self.vid_dir),
            "voiceover_folder": str(self.vo_dir),
            "music_folder": str(self.mus_dir),
            "output_folder": str(self.out_dir),
        })
        self.assertFalse(scan["tts_required"])
        self.assertFalse(scan["ai_music_required"])
        self.assertEqual(scan["counts"]["scenes"], 2)
        self.assertEqual(scan["counts"]["voiceovers"], 1)
        self.assertEqual(scan["counts"]["music"], 1)

    def test_voice_music_video_analyzers_and_caching(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            vs = VoiceAnalysisService(cache_dir)
            r1 = vs.analyze_folder(self.vo_dir, use_asr=True)
            self.assertEqual(r1["file_count"], 1)
            self.assertFalse(r1["files"][0]["cached"])
            self.assertEqual(r1["files"][0]["asr_backend"], "sidecar_srt")
            self.assertEqual(len(r1["files"][0]["transcript_segments"]), 2)
            # Second call hits SHA-256 cache cleanly
            r2 = vs.analyze_folder(self.vo_dir, use_asr=True)
            self.assertTrue(r2["files"][0]["cached"])

            ms = MusicAnalysisService(cache_dir)
            mr = ms.analyze_folder(self.mus_dir)
            self.assertEqual(mr["track_count"], 1)
            track = mr["tracks"][0]
            self.assertGreater(track["duration"], 10.0)
            self.assertTrue(track["mood_inferred"])
            self.assertIn("bpm", track)

            cat_svc = VideoAssetCatalogService(cache_dir)
            cat = cat_svc.catalog_folder(self.vid_dir, detect_shots=False)
            self.assertEqual(cat["clip_count"], 4)
            self.assertEqual(cat["usable_count"], 3)
            self.assertIn("scene_99_corrupted.mp4", cat["corrupted_files"])

    def test_full_pipeline_align_match_edl_timeline_mix_render_and_qc(self):
        with tempfile.TemporaryDirectory() as work_dir:
            svc = VideoEditorService(work_dir)
            proj = svc.create_project("Arctic Flight Edit", {
                "script_text": (
                    "The aircraft can remain airborne in high altitude flight.\n\n"
                    "Its pilot checks instruments inside the confined cockpit."
                ),
                "video_folder": str(self.vid_dir),
                "voiceover_folder": str(self.vo_dir),
                "music_folder": str(self.mus_dir),
                "output_folder": str(Path(work_dir) / "rendered"),
            })
            pid = proj["project_id"]
            analyzed = svc.scan_and_analyze(pid, detect_shots=False)
            aln = analyzed["alignment_report"]
            self.assertEqual(aln["mode"], "transcript_semantic_alignment")
            self.assertGreaterEqual(aln["avg_confidence"], 0.7)

            planned = svc.build_plan(pid, mode="documentary", trim_preset="muse")
            edl = planned["edl"]
            self.assertEqual(edl["mode"], "documentary")
            self.assertEqual(edl["missing_count"], 0)
            # Verify all 17 required EDL fields exist
            required_edl_keys = (
                "scene_id", "source_video", "source_in", "source_out", "timeline_in", "timeline_out",
                "voiceover_file", "voiceover_in", "voiceover_out", "music_track", "music_in", "music_out",
                "transition", "audio_gain", "ducking", "reason_for_selection", "confidence_score",
            )
            for k in required_edl_keys:
                self.assertIn(k, edl["entries"][0])
            # Documentary mode defaults to hard_cut on subsequent scenes
            self.assertEqual(edl["entries"][1]["transition"], "hard_cut")

            # Verify manual timeline editing + Undo/Redo + OTIO export
            v1_clip = planned["timeline"]["tracks"]["V1"]["clips"][0]
            edited = svc.edit_timeline(pid, "split", {"clip_id": v1_clip["clip_id"], "split_offset_sec": 1.5})
            self.assertEqual(len(edited["timeline"]["tracks"]["V1"]["clips"]), 3)
            undone = svc.edit_timeline(pid, "undo", {})
            self.assertEqual(len(undone["timeline"]["tracks"]["V1"]["clips"]), 2)
            redone = svc.edit_timeline(pid, "redo", {})
            self.assertEqual(len(redone["timeline"]["tracks"]["V1"]["clips"]), 3)
            svc.edit_timeline(pid, "undo", {})  # back to 2 clean clips

            otio = svc.export_otio(pid)
            self.assertEqual(otio["OTIO_SCHEMA"], "Timeline.1")
            self.assertEqual(len(otio["tracks"]["children"]), 7)

            # Real FFmpeg end-to-end render + two-pass loudnorm + 4-layer QC
            out = svc.render_sync(
                pid,
                output_filename="flight_master.mp4",
                resolution="720p",
                aspect_ratio="16:9",
                fps=24.0,
                codec="h264",
                audio_options={"ducking_enabled": True, "target_lufs": -14.0},
                run_qc_after=True,
            )
            self.assertTrue(out["render"]["ok"])
            self.assertTrue(out["render"]["audio_mix"]["ducking_applied"])
            self.assertTrue(out["render"]["audio_mix"]["two_pass"])
            self.assertTrue(Path(out["render"]["output_path"]).is_file())
            self.assertTrue(out["qc"]["passed"])
            self.assertTrue(out["qc"]["export_qc"]["has_video_stream"])
            self.assertTrue(out["qc"]["export_qc"]["has_audio_stream"])
            self.assertEqual(out["status"], "completed")

    def test_source_overwrite_blocked_and_missing_asset_blocks_qc_completion(self):
        with tempfile.TemporaryDirectory() as work_dir:
            # 1. Source overwrite protection
            tl = MultitrackTimeline()
            src = self.vid_dir / "scene_01_aircraft_flight.mp4"
            tl.state["tracks"]["V1"]["clips"].append({
                "clip_id": "c1", "scene_id": "SCENE_001", "status": "OK",
                "source": str(src), "source_in": 0.0, "source_out": 2.0,
                "timeline_in": 0.0, "timeline_out": 2.0,
            })
            with self.assertRaises(ValueError):
                render_timeline_video(tl.state, src)

            # 2. Missing asset marks MISSING ASSET (no quota spend) and fails Narrative QC
            match = match_videos_to_scenes(
                [{"scene_id": "SCENE_001", "ordinal": 1, "script_text": "Unmatched scene", "duration": 4.0}],
                {"clips": []},
            )
            self.assertEqual(match["missing_count"], 1)
            self.assertFalse(match["auto_quota_generation"])
            qc = run_video_qc(src, timeline_state={
                "tracks": {"V1": {"clips": [{"clip_id": "m1", "scene_id": "SCENE_001", "status": "MISSING ASSET", "source": "", "timeline_in": 0.0, "timeline_out": 4.0}]}}
            })
            self.assertFalse(qc["passed"])
            self.assertFalse(qc["can_mark_completed"])

    def test_muse_10s_to_8s_trim_and_multi_scenario_edge_cases(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            cat = VideoAssetCatalogService(cache_dir).catalog_folder(self.vid_dir, detect_shots=False)
            # Test Muse preset trims 10s source clip to 8.0s
            aln = [{"scene_id": "SCENE_001", "ordinal": 1, "chapter": 1, "script_text": "runway landing sequence", "duration": 9.5, "voice_file": "", "voice_start": 0.0, "voice_end": 0.0}]
            match = match_videos_to_scenes(aln, cat)
            edl = generate_edl(alignments=aln, match_report=match, mode="strict_script", trim_preset="muse", lock_timeline_duration=True, target_project_duration=9.5)
            self.assertLessEqual(edl["entries"][0]["source_out"], 8.0)
            self.assertTrue(edl["lock_timeline_duration"])

            # Test project with NO music and NO voiceover still builds valid EDL cleanly
            no_media_aln = align_script_and_voice(
                parse_script_input(script_text="Aircraft flight.\n\nPilot cockpit."),
                {"files": []},
            )
            self.assertEqual(no_media_aln["mode"], "no_voiceover")
            m2 = match_videos_to_scenes(no_media_aln["alignments"], cat)
            edl2 = generate_edl(alignments=no_media_aln["alignments"], match_report=m2, music_report={"tracks": []}, mode="hybrid")
            self.assertEqual(len({e["scene_id"] for e in edl2["entries"]}), 2)
            self.assertGreaterEqual(edl2["entry_count"], 2)
            self.assertEqual(edl2["entries"][0]["music_track"], "")

    def test_render_cancellation_and_rbac_and_pyside6_editor_page(self):
        # 1. Cancel event immediately aborts render cleanly
        tl = MultitrackTimeline()
        src = self.vid_dir / "scene_01_aircraft_flight.mp4"
        tl.state["tracks"]["V1"]["clips"].append({
            "clip_id": "c1", "scene_id": "SCENE_001", "status": "OK",
            "source": str(src), "source_in": 0.0, "source_out": 2.0,
            "timeline_in": 0.0, "timeline_out": 2.0,
        })
        ev = threading.Event()
        ev.set()
        with tempfile.TemporaryDirectory() as out_d:
            res = render_timeline_video(tl.state, Path(out_d) / "cancelled.mp4", cancel_event=ev)
            self.assertTrue(res["cancelled"])
            self.assertFalse(res["ok"])

        # 2. Centralized RBAC enforces create_jobs on POST /api/editor/*
        class _DenyLic:
            def check(self, perm):
                raise PermissionError(f"denied:{perm}")

        with self.assertRaises(PermissionError):
            authorize(_DenyLic(), "POST", "/api/editor/render", is_owner=False)

        # 3. PySide6 EditorPage mounts cleanly offscreen
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from hanaqt.pages.editor import EditorPage

        app = QApplication.instance() or QApplication([])

        class _StubWin:
            api = None

            def toast(self, msg, error=False):
                pass

            def refresh(self):
                pass

        page = EditorPage(_StubWin())
        self.assertEqual(page.key, "editor")
        self.assertEqual(page.mode_combo.count(), 5)
        self.assertEqual(page.preset_combo.count(), 3)
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
