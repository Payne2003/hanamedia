import json
import tempfile
import unittest
from pathlib import Path

from runner import claude_bridge as bridge


class ClaudeBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "HanaMedia"

    def tearDown(self):
        self.temp.cleanup()

    def test_short_name_matches_workflow_rule(self):
        self.assertEqual(bridge.short_name("Báo Đốm Săn Mồi 01.MP4"), "bao-dom-san-moi-01")
        self.assertEqual(bridge.short_name("  ./ủa?.mov"), "ua")

    def test_send_copies_video_and_cuts(self):
        video = Path(self.temp.name) / "Sói Xám.mp4"
        video.write_bytes(b"fake")
        sent = bridge.send(self.root, video, [0.0, 3.2, 1.5, 3.2])
        self.assertEqual(sent["name"], "soi-xam")
        self.assertEqual((self.root / "input" / "soi-xam.mp4").read_bytes(), b"fake")
        lines = [l for l in (self.root / "input" / "soi-xam_cuts.txt").read_text(encoding="utf-8").splitlines()
                 if l and not l.startswith("#")]
        self.assertEqual(lines, ["1.5", "3.2"])
        self.assertEqual([p["name"] for p in bridge.pending(self.root)], ["soi-xam"])
        bridge.send(self.root, video, None)  # không gửi điểm cắt: xóa bảng cũ để Claude tự dò
        self.assertFalse((self.root / "input" / "soi-xam_cuts.txt").exists())

    def test_new_video_moves_old_project_out_of_input(self):
        first = Path(self.temp.name) / "Video 1.mp4"
        second = Path(self.temp.name) / "Video 2.mp4"
        first.write_bytes(b"1")
        second.write_bytes(b"2")
        bridge.send(self.root, first, [1.0])
        (self.root / "input" / "video-1_pack").mkdir()
        bridge.send(self.root, second, [2.0])
        self.assertEqual(sorted(p.name for p in (self.root / "input").iterdir()), ["video-2.mp4", "video-2_cuts.txt"])
        self.assertFalse((self.root / "input-done").exists())
        self.assertIn("XÓA HẲN", (self.root / "AGENTS.md").read_text(encoding="utf-8"))

    def test_output_folder_named_after_character(self):
        import os, time
        video = Path(self.temp.name) / "clip.mp4"
        video.write_bytes(b"v")
        bridge.send(self.root, video, None)
        out = self.root / "output" / "clip"
        out.mkdir(parents=True)
        (out / "phan-tich-canh_clip.md").write_text(
            "# Phân tích\n\n## 2. Bible nhân vật\n\n| Tên cố định | Loài |\n|---|---|\n| **Báo mẹ** | báo hoa mai |\n"
            "| Báo con 1 | báo |\n\n## 3. Bảng cảnh\n| # | x |\n|---|---|\n| 1 | y |\n", encoding="utf-8")
        self.assertEqual(bridge.character(out), "Báo mẹ, Báo con 1")
        path = out / "hanamedia_clip.json"
        path.write_text(json.dumps({"character": "Sư tử đực", "scenes": [{"scene": 1, "duration": 8, "prompt": "SCENE 1 | a"}]}),
                        encoding="utf-8")
        self.assertEqual(bridge.results(self.root)[0]["name"], "clip")  # vừa ghi xong: chưa đổi tên
        old = time.time() - 120
        for item in out.iterdir():
            os.utime(item, (old, old))
        [item] = bridge.results(self.root)
        self.assertEqual(item["name"], "Sư tử đực - clip")
        self.assertEqual(bridge.source_name(self.root / "output" / "Sư tử đực - clip"), "clip")
        self.assertFalse((self.root / "input" / "clip.mp4").exists())  # dự án xong: xóa hẳn khỏi input/
        self.assertFalse((self.root / "input-done").exists())  # không tạo thư mục input-done/
        self.assertEqual(bridge.pending(self.root), [])
        [row] = bridge.progress(self.root)
        self.assertEqual(row["name"], "Sư tử đực - clip")

    def test_imported_result_is_not_renamed(self):
        import os, time
        path = self.write_result("da-nhap", [{"scene": 1, "duration": 8, "prompt": "SCENE 1 | a"}])
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(dict(data, character="Voi")), encoding="utf-8")
        old = time.time() - 120
        os.utime(path, (old, old))
        imported = {bridge.signature(path): 1}
        self.assertEqual(bridge.results(self.root, imported)[0]["name"], "da-nhap")

    def write_result(self, name, scenes):
        folder = self.root / "output" / name
        folder.mkdir(parents=True)
        path = folder / f"hanamedia_{name}.json"
        path.write_text(json.dumps({"video": f"{name}.mp4", "duration": 5.6, "cut_source": "hanamedia",
                                    "scene_count": len(scenes), "scenes": scenes}), encoding="utf-8")
        return path

    def test_parse_and_studio_prompt_keep_order_and_seconds(self):
        path = self.write_result("soi", [
            {"scene": 1, "start": 0, "end": 2.8, "duration": 2.8, "prompt": "SCENE 1 | Duration 2.8 seconds | ENVIRONMENT: a"},
            {"scene": 2, "start": 2.8, "end": 5.6, "prompt": "SCENE 2 | ENVIRONMENT: b"},
        ])
        data = bridge.parse(path)
        self.assertEqual([s["scene"] for s in data["scenes"]], [1, 2])
        self.assertEqual(data["scenes"][1]["duration"], 2.8)  # tính từ start/end
        first, second = (bridge.studio_prompt(s) for s in data["scenes"])
        self.assertEqual(first, "SCENE 1 | Duration 2.8 seconds | ENVIRONMENT: a")  # đã có số giây: giữ nguyên
        self.assertEqual(second, "SCENE 2 | Duration 2.8 seconds | ENVIRONMENT: b")
        from runner.store import prompt_seconds
        self.assertEqual(prompt_seconds(second), 2.8)
        self.assertNotIn("/", bridge.result_files(self.root)[0].name)
        self.assertEqual(bridge.batch_id(path), bridge.batch_id(path))
        self.assertTrue(bridge.inside(self.root, path))
        self.assertFalse(bridge.inside(self.root, Path(self.temp.name) / "x.json"))
        self.assertEqual(bridge.pending(self.root), [])

    def test_results_list_txt_fallback_and_bad_json(self):
        txt = self.root / "output" / "a"
        txt.mkdir(parents=True)
        (txt / "Wildlife_Prompts_EN_a.txt").write_text("SCENE 1 | x\n\nSCENE 2 | y\n", encoding="utf-8")
        bad = self.root / "output" / "b"
        bad.mkdir(parents=True)
        (bad / "hanamedia_b.json").write_text("{dở", encoding="utf-8")
        items = {i["name"]: i for i in bridge.results(self.root)}
        self.assertEqual(items["a"]["scenes"], 2)
        self.assertEqual(items["a"]["error"], "")
        self.assertIn("JSON", items["b"]["error"])
        sig = items["a"]["signature"]
        self.assertTrue({i["name"]: i for i in bridge.results(self.root, {sig: 1})}["a"]["imported"])
        key = items["a"]["folder_key"]
        self.assertRegex(key, r"^d[a-f0-9]{19}$")
        (txt / "hanamedia_a.json").write_text(json.dumps({"scenes": [{"prompt": "SCENE 1 | x"}]}), encoding="utf-8")
        later = {i["name"]: i for i in bridge.results(self.root, {sig: 1, key: 1})}["a"]
        self.assertEqual(later["file"], "hanamedia_a.json")  # JSON ghi sau: khác file nhưng cùng thư mục đã đưa
        self.assertFalse(later["imported"])
        self.assertTrue(later["folder_imported"])

    def test_txt_result_takes_seconds_from_tool_pack(self):
        pack = self.root / "input" / "a_pack"
        pack.mkdir(parents=True)
        (pack / "shots.txt").write_text("1\t0.00\t2.80\t2.80\n2\t2.80\t6.00\t3.20\n", encoding="utf-8")
        out = self.root / "output" / "a"
        out.mkdir(parents=True)
        (out / "Wildlife_Prompts_EN_a.txt").write_text("SCENE 1 | x\nSCENE 2 | y\n", encoding="utf-8")
        scenes = bridge.parse(out / "Wildlife_Prompts_EN_a.txt")["scenes"]
        self.assertEqual([s["duration"] for s in scenes], [2.8, 3.2])
        self.assertEqual(bridge.studio_prompt(scenes[1]), "SCENE 2 | Duration 3.2 seconds | y")

    def test_build_pack_with_ffmpeg(self):
        from runner import video_tools
        try:
            ffmpeg = video_tools.ffmpeg()
        except Exception:
            self.skipTest("không có ffmpeg")
        import subprocess
        video = Path(self.temp.name) / "v.mp4"
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=d=4:s=160x120:r=10", str(video)], check=True)
        sent = bridge.send(self.root, video, [1.5, 3.0], 4.0, pack=True)
        pack = self.root / "input" / "v_pack"
        self.assertEqual(sent["pack"], {"scenes": 3, "sheets": 1})
        self.assertTrue((pack / "sheets" / "s01.jpg").stat().st_size > 0)
        self.assertEqual(len((pack / "shots.txt").read_text(encoding="utf-8").split()), 12)
        self.assertEqual(sum(1 for l in (pack / "motion.txt").read_text(encoding="utf-8").splitlines() if not l.startswith("#")), 3)
        self.assertFalse((pack / "frames").exists())
        self.assertEqual(json.loads((pack / "groups.json").read_text(encoding="utf-8"))[0]["duration"], 8.0)
        self.assertTrue((self.root / "AGENTS.md").is_file())

    def test_merged_prompts_do_not_take_per_shot_seconds(self):
        pack = self.root / "input" / "m_pack"
        pack.mkdir(parents=True)
        (pack / "shots.txt").write_text("".join(f"{i}\t0\t2.5\t2.50\n" for i in range(1, 9)), encoding="utf-8")
        out = self.root / "output" / "m"
        out.mkdir(parents=True)
        (out / "Wildlife_Prompts_EN_m.txt").write_text("SCENE 1 | a\nSCENE 2 | b\n", encoding="utf-8")
        self.assertEqual([s["duration"] for s in bridge.parse(out / "Wildlife_Prompts_EN_m.txt")["scenes"]], [None, None])
        (out / "groups_m.json").write_text(json.dumps([{"start": 0, "end": 10}, {"duration": 9.6}]), encoding="utf-8")
        self.assertEqual([s["duration"] for s in bridge.parse(out / "Wildlife_Prompts_EN_m.txt")["scenes"]], [10.0, 9.6])

    def test_group_shots_matches_lock01_rules(self):
        cuts = [2.5 * i for i in range(1, 12)]  # 12 cảnh × 2,5 giây = 30 giây
        groups = bridge.group_shots(bridge.scenes_from_cuts(cuts, 30.0))
        self.assertEqual([(g["start"], g["end"]) for g in groups], [(0.0, 10.0), (10.0, 20.0), (20.0, 30.0)])
        self.assertEqual(groups[0]["source_shots"], [1, 2, 3, 4])
        short = bridge.group_shots([(0, 3), (3, 6)])
        self.assertEqual(short[0]["duration"], 8.0)
        self.assertEqual(short[0]["padded_seconds"], 2.0)
        long = bridge.group_shots([(0, 25)])  # một góc máy dài: chia ở mốc tính được
        self.assertEqual([g["end"] for g in long], [10.0, 18.0, 25.0])  # còn 15 giây: cắt ở 8 giây, phần cuối 7 giây kéo thành 8
        self.assertTrue(long[0]["segments"][0]["split"])

    def test_progress_board_stages(self):
        (self.root / "input").mkdir(parents=True)
        for name in ("a", "b", "c"):
            (self.root / "input" / f"{name}.mp4").write_bytes(b"x")
        out_b = self.root / "output" / "b"
        out_b.mkdir(parents=True)
        (out_b / "phan-tich-canh_b.md").write_text("x", encoding="utf-8")
        out_c = self.root / "output" / "c"
        out_c.mkdir(parents=True)
        (out_c / "phan-tich-canh_c.md").write_text("x", encoding="utf-8")
        prompt = out_c / "Wildlife_Prompts_EN_c.txt"
        prompt.write_text("SCENE 1 | Duration 9 seconds | a\n", encoding="utf-8")
        (out_c / "hanamedia_c.json").write_text(json.dumps({"scenes": [{"prompt": "SCENE 1 | a", "duration": 9}]}),
                                                encoding="utf-8")
        result = bridge.result_files(self.root)
        batch = bridge.batch_id([r for r in result if r.parent.name == "c"][0])
        board = {b["name"]: b for b in bridge.progress(self.root, {}, {batch: {"done": 1}})}
        self.assertEqual(board["a"]["stages"], {"tool": "done", "analyst": "waiting", "writer": "waiting",
                                                "conductor": "waiting", "studio": "waiting"})
        self.assertEqual(board["b"]["stages"]["analyst"], "done")
        self.assertEqual(board["b"]["stages"]["writer"], "working")
        self.assertEqual(set(board["c"]["stages"].values()), {"done"})
        self.assertEqual(board["c"]["percent"], 100)

    def test_multi_import_colliding_names_do_not_overwrite(self):
        src = self.root / "src"
        src.mkdir(parents=True)
        v1 = src / "Đảo.mp4"
        v2 = src / "Dao.mp4"
        v1.write_bytes(b"video-one")
        v2.write_bytes(b"video-two")
        planned = bridge.plan_input_names([v1, v2])
        self.assertEqual(planned, ["dao", "dao-2"])
        keep = set(planned)
        r1 = bridge.send(self.root, v1, [1.0], keep=keep, name=planned[0])
        r2 = bridge.send(self.root, v2, [2.0], keep=keep, name=planned[1])
        self.assertEqual(Path(r1["video"]).read_bytes(), b"video-one")
        self.assertEqual(Path(r2["video"]).read_bytes(), b"video-two")
        self.assertTrue((self.root / "input" / "dao_cuts.txt").is_file())
        self.assertTrue((self.root / "input" / "dao-2_cuts.txt").is_file())
        # Sequential keep calls without explicit name also auto-avoid collision on disk
        v3 = src / "Dạo.mp4"
        v3.write_bytes(b"video-three")
        r3 = bridge.send(self.root, v3, [3.0], keep=keep)
        self.assertEqual(r3["name"], "dao-3")
        self.assertEqual(Path(r3["video"]).read_bytes(), b"video-three")

    def test_parse_rejects_invalid_utf8_instead_of_silently_replacing(self):
        out = self.root / "output" / "badutf"
        out.mkdir(parents=True)
        bad_json = out / "hanamedia_badutf.json"
        bad_json.write_bytes(b'{"scenes": [{"prompt": "\xff\xfe bad"}]}')
        with self.assertRaises(bridge.BridgeError):
            bridge.parse(bad_json)

    def test_reverse_engineer_frame_differences_enforces_deadline(self):
        import subprocess
        from unittest.mock import patch
        from runner import reverse_engineer

        class HangingStream:
            def __init__(self, delay=2.0):
                self.delay = delay
                self.closed = False

            def read(self, _n=0):
                if not self.closed:
                    import time
                    time.sleep(self.delay)
                return b""

            def __iter__(self):
                return iter([])

            def close(self):
                self.closed = True

        class HangingProcess:
            def __init__(self):
                self.stdout = HangingStream()
                self.stderr = HangingStream()
                self.returncode = None

            def poll(self):
                return self.returncode

            def kill(self):
                self.returncode = -9
                self.stdout.close()
                self.stderr.close()

            def wait(self, timeout=None):
                return self.returncode if self.returncode is not None else -9

        with patch("runner.reverse_engineer.video.ffmpeg", return_value="ffmpeg"), \
                patch("runner.reverse_engineer.subprocess.Popen", return_value=HangingProcess()):
            with self.assertRaises(RuntimeError):
                reverse_engineer._frame_differences(Path("dummy.mp4"), None, 0.2, ["-fps_mode", "passthrough"])


if __name__ == "__main__":
    unittest.main()
