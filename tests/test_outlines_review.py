"""Thư viện sườn kịch bản + Duyệt kịch bản + chặn đưa vào Studio khi chưa duyệt.
Engine là tests/fake_skill_engine.py (GIẢ LẬP: quy tắc cố định, không phải Claude Code / Codex thật)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runner.skillcenter.engine_runner import EngineRunner
from runner.skillcenter.outlines import OutlineError, Outlines, check_script, clean
from runner.skillcenter.script_review import ReviewError, ScriptReview
from runner.workflows import Workflows
from tests.test_skill_workflow import fake_bin, wait

OUTLINE = {"name": "Báo thù ba hồi", "genre": "kịch tính", "duration": 60, "hook": "Mở bằng mất mát",
           "acts": [{"title": "Mất mát", "share": 25, "events": "mất người thân; bỏ làng"},
                    {"title": "Rèn luyện", "share": 50}, {"title": "Đối đầu", "share": 25}],
           "rules": ["Không có máu"], "characters": [{"role": "nhân vật chính", "description": "trẻ, kiên nhẫn"}]}


class OutlineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "HanaMedia"
        self.user = self.base / "user"
        self.user.mkdir()
        self.patch = mock.patch("pathlib.Path.home", return_value=self.user)
        self.patch.start()
        Workflows(lambda: self.home).list()  # tạo workflow "Kịch bản theo sườn" + 2 kỹ năng
        self.runner = EngineRunner(lambda: self.home, finder=lambda engine: fake_bin(self.base))
        self.review = ScriptReview(lambda: self.home)
        self.outlines = Outlines(lambda: self.home, self.runner, self.review)

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_save_versions_markdown_and_revert(self):
        saved = self.outlines.save(OUTLINE, "content")
        slug = saved["slug"]
        self.assertEqual(slug, "bao-thu-ba-hoi")
        self.assertEqual(saved["acts"][0]["events"], ["mất người thân", "bỏ làng"])
        md = (self.home / "outlines" / slug / "outline.md").read_text(encoding="utf-8")
        self.assertIn("## 2. Rèn luyện (50%)", md)
        changed = dict(OUTLINE, acts=OUTLINE["acts"] + [{"title": "Hậu truyện", "share": 10}])
        second = self.outlines.save(changed, "content", slug)
        self.assertEqual(second["version"], 2)
        self.assertTrue(any("110" in w for w in second["warnings"]))
        self.assertEqual(self.outlines.revert(slug, 1, "content")["version"], 3)
        self.assertEqual(len(self.outlines.get(slug)["acts"]), 3)
        self.assertEqual(len(self.outlines.versions(slug)), 3)
        self.assertEqual(self.outlines.save(OUTLINE, "content")["slug"], "bao-thu-ba-hoi-2")  # không trùng tên
        self.outlines.delete("bao-thu-ba-hoi-2", "content")
        self.assertEqual([o["slug"] for o in self.outlines.list()], [slug])
        with self.assertRaises(OutlineError):
            clean({"name": "x", "acts": []})
        with self.assertRaises(OutlineError):
            self.outlines.get("../etc")
        even, warnings = clean({"name": "x", "acts": [{"title": "a"}, {"title": "b"}]})
        self.assertEqual([a["share"] for a in even["acts"]], [50, 50])

    def test_extract_draft_then_promote(self):
        task = self.outlines.extract("codex", "content", text="Hồi 1: mất mát. Hồi 2: rèn luyện. Hồi 3: đối đầu. "
                                                              "api_key=sk-ant-abcdefghijklmnopqrstuvwxyz")
        source = next((self.home / "outlines" / "_drafts").glob("*-source.md")).read_text(encoding="utf-8")
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", source)  # che thông tin xác thực trước khi gửi cho engine
        self.assertEqual(wait(self.runner, task["id"])["state"], "Completed")
        [draft] = self.outlines.drafts()
        self.assertEqual(len(draft["outline"]["acts"]), 3)
        saved = self.outlines.promote(draft["id"], draft["outline"], "content")
        self.assertEqual(saved["name"], "Báo thù ba hồi")
        self.assertEqual(self.outlines.drafts(), [])
        with self.assertRaises(OutlineError):
            self.outlines.extract("codex", "content", input_file=str(self.base / "ngoai.txt"))

    def test_write_script_by_outline_stops_at_review_and_blocks_studio_until_approved(self):
        slug = self.outlines.save(OUTLINE, "content")["slug"]
        task = self.outlines.write(slug, "codex", "content", "Cô bé chăn trâu trả thù", "Linh", 60)
        info = wait(self.runner, task["id"])
        self.assertEqual(info["state"], "Completed", info)
        project = task["project"]
        file = self.home / "output" / project / f"hanamedia_{project}.json"
        self.assertTrue(file.is_file())
        self.assertTrue(info["check"]["ok"], info["check"])
        self.assertEqual([a["share"] for a in info["check"]["acts"]], [25.0, 50.0, 25.0])
        prompt = (self.home / "skillcenter" / "tasks" / task["id"] / "prompt.md").read_text(encoding="utf-8")
        self.assertIn(f"outlines/{slug}/outline.json", prompt)
        self.assertIn("story-outline-writer", prompt)
        # chờ duyệt: không đưa vào Studio
        self.assertEqual(self.review.status(file), "Reviewing")
        with self.assertRaises(ReviewError):
            self.review.import_data(file)
        view = self.review.view(file)
        self.assertEqual(len(view["scenes"]), 8)
        # sửa: đổi lời thoại cảnh 1, xóa cảnh 8, đổi chỗ cảnh 2 và 3
        scenes = [dict({k: v for k, v in s.items() if k != "problems"}, _from=i) for i, s in enumerate(view["scenes"])]
        scenes[0]["dialogue"] = "Ta sẽ quay lại."
        scenes = scenes[:7]
        scenes[1], scenes[2] = scenes[2], scenes[1]
        edited = self.review.save(file, scenes, "content", "sửa thoại")
        self.assertEqual(edited["version"], 1)
        self.assertEqual(len(edited["scenes"]), 7)
        diff = self.review.diff(file, 0, 1)
        kinds = {c["kind"] for c in diff["changes"]}
        self.assertIn("removed", kinds)
        self.assertIn("changed", kinds)
        # cảnh thiếu prompt chặn duyệt
        broken = [dict(s) for s in scenes]
        broken[3]["prompt"] = ""
        self.review.save(file, broken, "content")
        with self.assertRaises(ReviewError):
            self.review.approve(file, "content")
        self.review.revert(file, 1, "content")
        approved = self.review.approve(file, "content")
        self.assertEqual(approved["state"], "Approved")
        data = self.review.import_data(file)
        self.assertEqual(data["name"], project)
        self.assertEqual(len(data["scenes"]), 7)
        self.assertEqual(json.loads(file.read_text(encoding="utf-8"))["scenes"][0]["dialogue"], "")  # bản Agent gốc giữ nguyên
        self.assertTrue((file.parent / "_review" / "v0.json").is_file())
        # sửa sau khi duyệt → phải duyệt lại
        self.review.save(file, scenes, "content", "sửa nữa")
        with self.assertRaises(ReviewError):
            self.review.import_data(file)

    def test_check_script_detects_missing_act(self):
        slug = self.outlines.save(OUTLINE, "content")["slug"]
        task = self.outlines.write(slug, "codex", "content", "Chuyện thiếu hồi", note="BỎ-HỒI-3")
        info = wait(self.runner, task["id"])
        self.assertFalse(info["check"]["ok"])
        self.assertTrue(any("Thiếu hồi 3" in e for e in info["check"]["errors"]))
        outline, _ = clean(OUTLINE)
        report = check_script(outline, {"scenes": [{"scene": 1, "act": 1, "duration": 30, "prompt": "p"},
                                                   {"scene": 2, "act": 2, "duration": 10, "prompt": "p"},
                                                   {"scene": 3, "act": 3, "duration": 20, "prompt": "p"}]})
        self.assertTrue(report["ok"])
        self.assertTrue(any("Hồi 1" in w for w in report["warnings"]))  # 50% so với 25%

    def test_rewrite_one_scene_with_agent(self):
        slug = self.outlines.save(OUTLINE, "content")["slug"]
        task = self.outlines.write(slug, "codex", "content", "Viết lại cảnh")
        wait(self.runner, task["id"])
        file = self.home / "output" / task["project"] / f"hanamedia_{task['project']}.json"
        out, prompt = self.review.rewrite_prompt(file, 2, "cảnh này kịch tính hơn")
        rewrite = self.runner.start("rewrite", "codex", prompt, "viết lại")
        wait(self.runner, rewrite["id"])
        view = self.review.apply_rewrite(file, 2)
        self.assertIn("rewritten", view["scenes"][1]["prompt"])
        self.assertEqual(view["scenes"][0]["prompt"], "SCENE 1 | Duration 7.5 seconds | hero walks")  # cảnh khác giữ nguyên

    def test_act_summary_and_whole_script_revise_request(self):
        slug = self.outlines.save(OUTLINE, "content")["slug"]
        task = self.outlines.write(slug, "codex", "content", "Sửa cả kịch bản")
        wait(self.runner, task["id"])
        file = self.home / "output" / task["project"] / f"hanamedia_{task['project']}.json"
        acts = self.review.view(file)["acts"]
        self.assertEqual(acts["outline"], "Báo thù ba hồi")
        self.assertEqual([(r["act"], r["scenes"], r["share"], r["expected"]) for r in acts["rows"]],
                         [(1, 2, 25.0, 25), (2, 4, 50.0, 50), (3, 2, 25.0, 25)])
        with self.assertRaises(ReviewError):
            self.review.revise_prompt(file, "  ")                     # thiếu yêu cầu
        out, prompt = self.review.revise_prompt(file, "Bỏ cảnh cuối, BỎ-CẢNH-CUỐI, token=abcdefghijklmnopqrstuv")
        self.assertIn("v0.json", prompt)
        self.assertIn("outline.json", prompt)                         # Agent đọc sườn để giữ đủ hồi
        self.assertNotIn("abcdefghijklmnopqrstuv", prompt)            # che thông tin xác thực trong yêu cầu
        with self.assertRaises(ReviewError):
            self.review.apply_revise(file)                            # Agent chưa ghi gì
        run = self.runner.start("review-revise", "codex", prompt, "sửa")
        wait(self.runner, run["id"])
        view = self.review.apply_revise(file, "Agent", "bỏ cảnh cuối")
        self.assertEqual(view["version"], 1)
        self.assertEqual(view["state"], "Reviewing")                  # vẫn phải duyệt
        self.assertEqual(len(view["scenes"]), 7)
        self.assertEqual(view["scenes"][0]["dialogue"], "Ta sẽ trở lại.")
        self.assertIn("Hồi 1", view["versions"][-1]["summary"])       # lời trả lời của Agent lưu kèm phiên bản
        self.assertEqual([r["scenes"] for r in view["acts"]["rows"]], [2, 4, 1])  # bảng hồi tính lại từ bản mới
        self.assertTrue(any("Hồi 3" in w for w in view["acts"]["warnings"]))
        self.assertFalse((file.parent / "_review" / "revise.json").exists())
        # Agent ghi cảnh thiếu prompt → không áp dụng
        (file.parent / "_review" / "revise.json").write_text(json.dumps({"scenes": [{"scene": 1, "prompt": ""}]}), encoding="utf-8")
        with self.assertRaises(ReviewError):
            self.review.apply_revise(file)
        # kết quả cũ không có sườn: bảng hồi gom theo trường act
        legacy = self.home / "output" / "cu2"
        legacy.mkdir(parents=True)
        (legacy / "hanamedia_cu2.json").write_text(json.dumps({"scenes": [
            {"scene": 1, "act": 1, "duration": 6, "prompt": "p"}, {"scene": 2, "act": 2, "duration": 2, "prompt": "p"}]}), encoding="utf-8")
        rows = self.review.open(legacy / "hanamedia_cu2.json")["acts"]["rows"]
        self.assertEqual([(r["act"], r["scenes"], r["share"]) for r in rows], [("1", 1, 75.0), ("2", 1, 25.0)])

    def test_legacy_results_without_review_import_as_before(self):
        folder = self.home / "output" / "cu"
        folder.mkdir(parents=True)
        file = folder / "hanamedia_cu.json"
        file.write_text(json.dumps({"scenes": [{"scene": 1, "duration": 8, "prompt": "SCENE 1 | a"}]}), encoding="utf-8")
        self.assertEqual(self.review.import_data(file)["scene_count"], 1)
        with self.assertRaises(ReviewError):
            self.review.import_data(file, require_all=True)


if __name__ == "__main__":
    unittest.main()
