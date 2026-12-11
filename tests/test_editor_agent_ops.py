"""AI Video Editor: sửa lỗi đồng bộ (B-roll, thiếu video, sửa tay), ghép thoại nhiều câu, bộ thao tác JSON và Agent CLI."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from runner import video_tools
from runner.editor import MultitrackTimeline, VideoEditorService, align_script_and_voice
from runner.editor.inputs import extract_chapter_scene
from runner.editor.ops import OpError, validate_ops


def _video(path: Path, duration: float, src: str = "testsrc2") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    res = video_tools.run([video_tools.ffmpeg(), "-y", "-v", "error", "-f", "lavfi", "-i",
                           f"{src}=size=320x180:rate=24:duration={duration}", "-c:v", "libx264", "-preset", "ultrafast",
                           "-pix_fmt", "yuv420p", str(path)], timeout=60)
    assert res.returncode == 0, res.stderr
    return path


def _wav(path: Path, duration: float, freq: int = 330) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    res = video_tools.run([video_tools.ffmpeg(), "-y", "-v", "error", "-f", "lavfi", "-i",
                           f"sine=frequency={freq}:sample_rate=48000:duration={duration}", "-ac", "2", str(path)], timeout=60)
    assert res.returncode == 0, res.stderr
    return path


def _timeline() -> MultitrackTimeline:
    """3 cảnh: S1 (V1 3s + B-roll V2 2s), S2 (V1 2s), S3 (V1 4s); thoại A1 + nhạc A2 theo cảnh."""
    tl = MultitrackTimeline()
    tracks = tl.state["tracks"]

    def v(tid, cid, sid, t_in, dur):
        tracks[tid]["clips"].append({"clip_id": cid, "scene_id": sid, "source": f"/x/{cid}.mp4", "source_in": 0.0,
                                     "source_out": dur, "timeline_in": t_in, "timeline_out": t_in + dur, "status": "OK",
                                     "speed_factor": 1.0, "freeze_tail_sec": 0.0, "transition": "hard_cut"})

    def a(tid, cid, sid, t_in, dur):
        tracks[tid]["clips"].append({"clip_id": cid, "scene_id": sid, "source": f"/x/{cid}.wav", "source_in": 0.0,
                                     "source_out": dur, "timeline_in": t_in, "timeline_out": t_in + dur, "gain_db": 0.0})
    v("V1", "c1", "S1", 0.0, 3.0)
    v("V2", "b1", "S1", 3.0, 2.0)
    v("V1", "c2", "S2", 5.0, 2.0)
    v("V1", "c3", "S3", 7.0, 4.0)
    a("A1", "vo1", "S1", 0.0, 5.0)
    a("A1", "vo2", "S2", 5.0, 2.0)
    a("A1", "vo3", "S3", 7.0, 4.0)
    a("A2", "m1", "S1", 0.0, 5.0)
    a("A2", "m3", "S3", 7.0, 4.0)
    return tl


def _clip(tl, cid):
    return tl._find_clip(cid)[2]


class TimelineSyncTests(unittest.TestCase):
    def test_move_scene_moves_its_audio_and_broll(self):
        tl = _timeline()
        tl.move_scene("S3", 0)
        self.assertEqual(tl.scene_order(), ["S3", "S1", "S2"])
        self.assertEqual(_clip(tl, "c3")["timeline_in"], 0.0)
        self.assertEqual(_clip(tl, "vo3")["timeline_in"], 0.0)
        self.assertEqual(_clip(tl, "m3")["timeline_in"], 0.0)
        self.assertEqual(_clip(tl, "c1")["timeline_in"], 4.0)
        self.assertEqual(_clip(tl, "b1")["timeline_in"], 7.0)  # B-roll vẫn nối sau clip chính của cảnh
        self.assertEqual(_clip(tl, "vo1")["timeline_in"], 4.0)
        self.assertEqual(_clip(tl, "vo2")["timeline_in"], 9.0)
        self.assertTrue(tl.undo())
        self.assertEqual(tl.scene_order(), ["S1", "S2", "S3"])

    def test_delete_scene_removes_its_audio_and_closes_gap(self):
        tl = _timeline()
        tl.delete_scene("S1")
        self.assertEqual(tl.scene_order(), ["S2", "S3"])
        self.assertEqual([c["clip_id"] for c in tl.state["tracks"]["A1"]["clips"]], ["vo2", "vo3"])
        self.assertEqual(_clip(tl, "vo2")["timeline_in"], 0.0)
        self.assertEqual(_clip(tl, "c3")["timeline_in"], 2.0)
        self.assertEqual(_clip(tl, "vo3")["timeline_in"], 2.0)
        self.assertEqual(tl.state["tracks"]["V2"]["clips"], [])

    def test_trim_shifts_following_scene_audio(self):
        tl = _timeline()
        tl.trim_clip("c2", source_out=1.0)
        self.assertEqual(_clip(tl, "c3")["timeline_in"], 6.0)
        self.assertEqual(_clip(tl, "vo3")["timeline_in"], 6.0)
        self.assertEqual(_clip(tl, "m3")["timeline_in"], 6.0)

    def test_split_and_speed_keep_sequence_contiguous(self):
        tl = _timeline()
        tl.split_clip("c3", 1.5)
        tl.set_clip_timing("c2", speed_factor=0.5)  # 2s nguồn → 4s trên timeline
        seq = tl.video_sequence()
        for (_a, prev), (_b, nxt) in zip(seq, seq[1:]):
            self.assertAlmostEqual(prev["timeline_out"], nxt["timeline_in"], places=3)
        self.assertEqual(_clip(tl, "c2")["timeline_out"] - _clip(tl, "c2")["timeline_in"], 4.0)
        self.assertEqual(_clip(tl, "vo3")["timeline_in"], 9.0)


class AlignmentTests(unittest.TestCase):
    def test_scene_with_several_sentences_keeps_all_voice(self):
        script = {"scenes": [
            {"scene_id": "S1", "ordinal": 1, "script_text": "Con hổ thức dậy. Nó đi tìm nước.", "characters": ["hổ"], "prompt": "tiger wakes"},
            {"scene_id": "S2", "ordinal": 2, "script_text": "Trời mưa to."},
        ]}
        voice = {"files": [{"path": "x.wav", "name": "x.wav", "duration": 10, "timeline_offset": 0, "transcript_segments": [
            {"start": 0, "end": 2, "text": "Con hổ thức dậy."},
            {"start": 2, "end": 5, "text": "Nó đi tìm nước."},
            {"start": 5, "end": 6, "text": "Ừm."},
            {"start": 6, "end": 9, "text": "Trời mưa to."},
        ]}]}
        res = align_script_and_voice(script, voice)
        rows = {a["scene_id"]: a for a in res["alignments"]}
        self.assertEqual((rows["S1"]["voice_start"], rows["S1"]["voice_end"]), (0, 6))  # câu thừa giữa 2 cảnh được giữ
        self.assertEqual((rows["S2"]["voice_start"], rows["S2"]["voice_end"]), (6, 9))
        self.assertEqual(res["extra_segments"], [])
        self.assertEqual(rows["S1"]["characters"], ["hổ"])  # thông tin cảnh đi tiếp sang bước chọn clip
        self.assertEqual(rows["S1"]["prompt"], "tiger wakes")

    def test_scene_hint_ignores_long_random_numbers(self):
        self.assertIsNone(extract_chapter_scene("muse_1733456789123.mp4")["scene"])
        self.assertEqual(extract_chapter_scene("canh_07.mp4")["scene"], 7)
        self.assertEqual(extract_chapter_scene("12.mp4")["scene"], 12)


class EditorPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.root = root
        _video(root / "v" / "scene_01.mp4", 3.0)
        _video(root / "v" / "scene_02.mp4", 3.0, "testsrc")
        _video(root / "v" / "extra_cut.mp4", 3.0, "smptebars")
        _wav(root / "a" / "voice_01.wav", 5.0)
        _wav(root / "a" / "voice_02.wav", 2.0, 550)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _project(self, ed, video="v", voice="a", script="Cảnh 1: mở đầu\n\nCảnh 2: kết thúc"):
        p = ed.create_project("t", {"script_text": script, "video_folder": str(self.root / video),
                                    "voiceover_folder": str(self.root / voice), "output_folder": str(self.root / "out")})
        ed.scan_and_analyze(p["project_id"], use_asr=False, detect_shots=False)
        return ed.build_plan(p["project_id"])

    def test_broll_render_passes_qc(self):
        with tempfile.TemporaryDirectory() as data:
            ed = VideoEditorService(data)
            p = self._project(ed)
            self.assertTrue(p["timeline"]["tracks"]["V2"]["clips"], "cảnh 1 cần B-roll vì thoại 5s > clip 3s")
            res = ed.render_sync(p["project_id"], output_filename="broll.mp4", resolution="720p")
            self.assertEqual(res["status"], "completed", res["qc"]["critical_issues"])
            self.assertEqual(res["qc"]["visual_qc"]["timeline_gaps"], [])

    def test_missing_asset_keeps_av_sync(self):
        root = self.root
        _video(root / "v1" / "scene_01.mp4", 3.0)
        for i in (1, 2, 3):
            _wav(root / "a3" / f"voice_0{i}.wav", 3.0, 200 * i)
        with tempfile.TemporaryDirectory() as data:
            ed = VideoEditorService(data)
            p = self._project(ed, video="v1", voice="a3", script="A\n\nB\n\nC")
            res = ed.render_sync(p["project_id"], output_filename="missing.mp4", resolution="720p")
            self.assertEqual(res["status"], "qc_failed")
            self.assertAlmostEqual(res["render"]["output_meta"]["duration"], 9.0, delta=0.25)  # đủ 3 cảnh thoại
            self.assertEqual(res["render"]["missing_placeholders"], 2)
            # Thay clip cho cảnh thiếu bằng bộ thao tác JSON → hết MISSING ASSET
            tl = p["timeline"]["tracks"]["V1"]["clips"]
            ops = [{"op": "replace", "clip_id": c["clip_id"], "source": "scene_01.mp4"} for c in tl if c["status"] == "MISSING ASSET"]
            after = ed.apply_ops(p["project_id"], ops)
            self.assertTrue(all(c["status"] == "OK" for c in after["timeline"]["tracks"]["V1"]["clips"]))
            self.assertEqual(after["edit_history"][-1]["source"], "api")

    def test_apply_ops_is_all_or_nothing(self):
        with tempfile.TemporaryDirectory() as data:
            ed = VideoEditorService(data)
            p = self._project(ed)
            before = json.loads(json.dumps(p["timeline"]))
            first = p["timeline"]["tracks"]["V1"]["clips"][0]["clip_id"]
            with self.assertRaises(OpError) as ctx:
                ed.apply_ops(p["project_id"], [{"op": "speed", "clip_id": first, "factor": 0.8},
                                               {"op": "replace", "clip_id": first, "source": "khong_co.mp4"}])
            self.assertIn("#2", str(ctx.exception))
            self.assertEqual(ed.get_project(p["project_id"])["timeline"]["tracks"], before["tracks"])
            with self.assertRaises(OpError):
                validate_ops([{"op": "rm -rf"}])
            with self.assertRaises(OpError):
                validate_ops([{"op": "track", "track_id": "A2"}, {"op": "replan"}])

    @unittest.skipIf(os.name == "nt", "CLI giả dùng shebang POSIX")
    def test_agent_cli_edit_with_fake_codex(self):
        with tempfile.TemporaryDirectory() as data:
            ed = VideoEditorService(data)
            p = self._project(ed)
            fake = Path(data) / "codex"
            fake.write_text(textwrap.dedent(f"""\
                #!{sys.executable}
                import json, sys
                prompt = sys.stdin.read()
                assert "edit_ops.json" in prompt
                ctx = json.load(open("project.json", encoding="utf-8"))
                assert "Luật bắt buộc" in open("AGENTS.md", encoding="utf-8").read()
                last = ctx["scenes"][-1]["scene_id"]
                json.dump({{"summary": "Đưa cảnh cuối lên đầu", "ops": [
                    {{"op": "move_scene", "scene_id": last, "index": 0}},
                    {{"op": "track", "track_id": "A2", "volume_db": -20}}]}}, open("edit_ops.json", "w", encoding="utf-8"))
                print(json.dumps({{"type": "turn.completed"}}))
                """), encoding="utf-8")
            fake.chmod(0o755)
            with mock.patch("runner.agent_cli.find", return_value=str(fake)):
                st = ed.start_agent_edit(p["project_id"], "codex", "Đưa cảnh cuối lên đầu phim, nhạc nhỏ lại")
                self.assertIn(st["state"], ("running", "applied"))
                deadline = time.time() + 30
                while ed.agent_status(p["project_id"])["state"] == "running" and time.time() < deadline:
                    time.sleep(0.2)
            st = ed.agent_status(p["project_id"])
            self.assertEqual(st["state"], "applied", st)
            proj = ed.get_project(p["project_id"])
            tl = MultitrackTimeline(proj["timeline"])
            self.assertEqual(tl.scene_order()[0], "SCENE_002")
            self.assertEqual(proj["timeline"]["tracks"]["A2"]["volume_db"], -20)
            self.assertEqual(proj["edit_history"][-1]["source"], "agent:codex")

    def test_manual_workspace_and_apply_file(self):
        with tempfile.TemporaryDirectory() as data:
            ed = VideoEditorService(data)
            p = self._project(ed)
            info = ed.prepare_agent_workspace(p["project_id"], "bỏ cảnh 1")
            ws = Path(info["workspace"])
            for name in ("AGENTS.md", "CLAUDE.md", "project.json", "request.md"):
                self.assertTrue((ws / name).is_file(), name)
            self.assertIn("codex exec", info["commands"]["codex"])
            (ws / "edit_ops.json").write_text(json.dumps({"summary": "x", "ops": [{"op": "delete_scene", "scene_id": "SCENE_001"}]}),
                                              encoding="utf-8")
            res = ed.apply_agent_file(p["project_id"])
            self.assertEqual(MultitrackTimeline(res["timeline"]).scene_order(), ["SCENE_002"])
            self.assertEqual([c["scene_id"] for c in res["timeline"]["tracks"]["A1"]["clips"]], ["SCENE_002"])


if __name__ == "__main__":
    unittest.main()
