import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from runner import claude_bridge as bridge


def old(path, seconds=600):
    t = time.time() - seconds
    os.utime(path, (t, t))


class ResultPlacementTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "input").mkdir()
        (self.root / "output").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, data, age=600):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        old(path, age)
        return path

    def test_results_written_into_input_move_to_output(self):
        self.write("input/bao-tuyet.mp4", "video")
        self.write("input/hanamedia_bao-tuyet.json", {"scenes": [{"duration": 8, "prompt": "A snow leopard. 1. Runs. 2. Leaps."}]})
        self.write("input/bao-tuyet_pack/Wildlife_Prompts_EN_bao-tuyet.txt", "A snow leopard. 1. Runs. 2. Leaps.\n")
        self.write("input/bao-tuyet_pack/shots.txt", "0 8\n")
        self.assertEqual(bridge.rescue_results(self.root), ["bao-tuyet"])
        self.assertTrue((self.root / "output/bao-tuyet/hanamedia_bao-tuyet.json").is_file())
        self.assertTrue((self.root / "output/bao-tuyet/Wildlife_Prompts_EN_bao-tuyet.txt").is_file())
        self.assertFalse((self.root / "input/hanamedia_bao-tuyet.json").exists())
        self.assertTrue((self.root / "input/bao-tuyet_pack/shots.txt").is_file())  # file của tool giữ nguyên

    def test_file_still_being_written_is_left_alone(self):
        self.write("input/hanamedia_x.json", {"scenes": []}, age=0)
        self.assertEqual(bridge.rescue_results(self.root), [])

    def test_finished_project_is_cleared_from_input(self):
        self.write("input/bao-tuyet.mp4", "video")
        self.write("input/bao-tuyet_cuts.txt", "8\n")
        self.write("input/ca-heo.mp4", "video")
        self.write("output/bao-tuyet/hanamedia_bao-tuyet.json",
                   {"scenes": [{"duration": 8, "prompt": "A snow leopard. 1. Runs. 2. Leaps."}]})
        self.assertEqual(bridge.archive_finished(self.root), ["bao-tuyet"])
        names = sorted(p.name for p in (self.root / "input").iterdir())
        self.assertEqual(names, ["ca-heo.mp4"])  # dự án khác chưa xong vẫn ở input
        self.assertFalse((self.root / "input-done").exists())  # xóa hẳn, không sinh input-done/

    def test_unfinished_or_empty_results_keep_input(self):
        self.write("input/bao-tuyet.mp4", "video")
        self.write("output/bao-tuyet/hanamedia_bao-tuyet.json", {"scenes": [{"title": "x"}]})
        self.assertEqual(bridge.archive_finished(self.root), [])
        self.write("output/bao-tuyet/hanamedia_bao-tuyet.json", {"scenes": [{"prompt": "A. 1. B. 2. C."}]}, age=0)
        self.assertEqual(bridge.archive_finished(self.root), [])  # vừa ghi xong: đợi
        self.assertTrue((self.root / "input/bao-tuyet.mp4").is_file())

    def test_scene_fields_with_other_names_are_read(self):
        path = self.write("output/a/hanamedia_a.json", {"scenes": [
            {"prompt_en": "A wolf. 1. Runs. 2. Stops.", "seconds": "8", "name": "Mở đầu"},
            {"prompt": {"en": "A bear. 1. Eats. 2. Sleeps."}, "time": "00:08–00:16"},
        ]})
        data = bridge.parse(path)
        self.assertEqual([s["duration"] for s in data["scenes"]], [8, 8])
        self.assertEqual(data["scenes"][0]["title"], "Mở đầu")
        self.assertEqual(data["scenes"][1]["prompt"], "A bear. 1. Eats. 2. Sleeps.")
        from runner.skillcenter.script_review import ScriptReview, scene_problems
        review = ScriptReview(lambda: self.root)
        view = review.open(str(path))
        self.assertEqual(view["blocking"], 0)
        self.assertFalse(scene_problems(view["scenes"][0])["blocking"])

    def test_empty_json_falls_back_to_prompt_text(self):
        self.write("output/a/hanamedia_a.json", {"scenes": [{"title": ""}] * 3})
        txt = self.write("output/a/Wildlife_Prompts_EN_a.txt", "A wolf. 1. Runs. 2. Stops.\n")
        self.assertEqual(bridge.result_files(self.root), [txt])


class WorkflowRequestAndRefreshTest(unittest.TestCase):
    def test_apply_without_requests_is_refused_clearly(self):
        from runner.workflows import WorkflowError, Workflows
        with tempfile.TemporaryDirectory() as folder:
            flows = Workflows(lambda: folder)
            flows.ensure_default()
            with self.assertRaises(WorkflowError) as error:
                flows.run("universal", "codex", "apply")
            self.assertIn("Chưa có yêu cầu", str(error.exception))

    def test_run_prompt_forbids_results_in_input(self):
        from runner.workflows import Workflows
        with tempfile.TemporaryDirectory() as folder:
            flows = Workflows(lambda: folder)
            flows.ensure_default()
            self.assertIn("KHÔNG ghi kết quả vào input/", flows.prompt("wildlife", "run"))

    def test_refresh_all_puts_new_prompt_skills_everywhere(self):
        from runner import agent_rules
        from runner.workflows import Workflows
        with tempfile.TemporaryDirectory() as folder:
            flows = Workflows(lambda: folder)
            flows.sync_targets = lambda: [("claude", Path(folder) / ".claude" / "skills")]
            flows.ensure_default()
            changed = flows.refresh_all()
            self.assertIn("kich-ban", changed)
            self.assertIn("universal", changed)
            copy = Path(folder) / ".claude/skills/story-outline-writer/SKILL.md"
            self.assertIn(agent_rules.begin("prompt"), copy.read_text(encoding="utf-8"))
            self.assertEqual(flows.refresh_all(), [])  # lần sau không còn gì thay đổi


if __name__ == "__main__":
    unittest.main()
