"""Kiểu prompt đơn giản «1 là … 2 là …»: kỹ năng Codex / Claude, dọn chữ kỹ thuật trước khi gửi Muse."""
import tempfile
import unittest
from pathlib import Path

from runner import agent_rules, simple_prompt
from runner.muse import compose_request
from runner.simple_prompt import english


class SimplePromptTests(unittest.TestCase):
    def test_technical_header_is_removed_before_muse(self):
        self.assertEqual(compose_request("SCENE 001 | Duration 8 seconds | Báo lao rất nhanh"), english("Báo lao rất nhanh"))
        self.assertEqual(compose_request("Duration 8 seconds. Dê con chạy xuống dốc"), english("Dê con chạy xuống dốc"))
        self.assertEqual(compose_request("SCENE 155 (duration 2.8 seconds) | a fox"), english("a fox"))
        self.assertEqual(compose_request("Shot of a leopard at dawn"), english("Shot of a leopard at dawn"))

    def test_beats_and_problems(self):
        self.assertEqual(len(simple_prompt.beats(simple_prompt.EXAMPLE_VIDEO)), 4)
        self.assertTrue(simple_prompt.is_simple(simple_prompt.EXAMPLE_CHASE))
        bad = "SCENE 1 | Duration 8 seconds | Setting: cliff; Camera: low angle"
        self.assertFalse(simple_prompt.is_simple(bad))
        self.assertEqual(len(simple_prompt.problems(bad)), 3)
        self.assertEqual(simple_prompt.beats("chạy 2 km rồi dừng"), [])

    def test_analyst_describes_scenes_and_fights_in_detail(self):
        from runner import agent_rules
        self.assertIn("Mô tả dựng lại", agent_rules.ANALYST)
        self.assertIn("TỪNG ĐÒN", agent_rules.ANALYST)
        self.assertIn("slams", agent_rules.WRITER)

    def test_style_is_chosen_per_prompt(self):
        from runner.simple_prompt import apply_style, style_of
        self.assertEqual(style_of("Two rams fight on a ledge. 1. They charge. 2. Horns slam."), "fight")
        self.assertEqual(style_of("Leopard stalks an impala, then pounces."), "hunt")
        self.assertEqual(style_of("A fox chases a hare across snow."), "chase")
        self.assertEqual(style_of("Báo đuổi linh dương"), "chase")
        self.assertEqual(style_of("Elephants drink at a river. Chúc mừng."), "")  # «chúc» không phải «húc»
        self.assertIn("powerful fight", apply_style("Two rams fight."))
        self.assertEqual(apply_style("Elephants drink."), "Elephants drink.")  # cảnh yên giữ nguyên
        done = "Rams fight. Very fast, continuous action, no pauses."
        self.assertEqual(apply_style(done), done)  # đã tự ghi nhịp độ thì không thêm
        self.assertIn("Two rams fight. Very fast, powerful fight", compose_request("SCENE 3 | Duration 8 seconds | Two rams fight."))

    def test_english_is_requested_once(self):
        once = english("A fox runs")
        self.assertEqual(once, "A fox runs. All speech, dialogue, narration and on-screen text must be in English.")
        self.assertEqual(english(once), once)
        self.assertEqual(english(""), "")

    def test_rules_block_reaches_codex_writer_skills(self):
        with tempfile.TemporaryDirectory() as folder:
            skill = Path(folder) / "SKILL.md"
            skill.write_text("---\nname: wildlife-motion-prompt-meta\n---\nPrompt: SCENE n | Duration ...\n", encoding="utf-8")
            self.assertTrue(agent_rules.apply_block(skill, "writer"))
            text = skill.read_text(encoding="utf-8")
            self.assertIn("1. … 2. … 3. … 4. …", text)
            self.assertIn("TIẾNG ANH", text)
            self.assertIn("KỊCH TÍNH", text)
            self.assertIn("Áp kiểu cho TỪNG prompt", text)  # cảnh đánh nhau phải viết mạnh mẽ
            self.assertIn("Dựng lại gần y hệt", text)
            self.assertIn("THẮNG mọi mẫu prompt khác", text)
            self.assertFalse(agent_rules.apply_block(skill, "writer"))  # ghi lại không nhân đôi
            self.assertTrue(agent_rules.apply_block(skill, "prompt"))
            self.assertEqual(skill.read_text(encoding="utf-8").count("Kiểu prompt ĐƠN GIẢN"), 2)  # writer + prompt

    def test_workflows_write_prompt_block_into_story_and_universal(self):
        from runner.workflows import Workflows
        with tempfile.TemporaryDirectory() as folder:
            flows = Workflows(lambda: folder)
            flows.ensure_default()
            for slug, name in agent_rules.PROMPT_SKILLS.items():
                self.assertEqual(flows.apply_managed_rules(slug), 1)
                text = (Path(folder) / "workflows" / slug / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn("Kiểu prompt ĐƠN GIẢN", text)
                self.assertNotIn("bắt đầu bằng `SCENE <n> | Duration", text)

    def test_custom_workflow_writer_skill_gets_prompt_block(self):
        from runner.workflows import Workflows
        with tempfile.TemporaryDirectory() as folder:
            flows = Workflows(lambda: folder)
            flows.ensure_default()
            slug = flows.save({"name": "Kênh của tôi", "agents": {"writer": {"name": "Agent 2", "role": "Viết prompt",
                                                                             "skill": "my-prompt-writer"}}})
            slug = slug["slug"] if isinstance(slug, dict) else slug
            skill = Path(folder) / "workflows" / slug / "skills" / "my-prompt-writer" / "SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text("---\nname: my-prompt-writer\n---\n# Viết prompt\n", encoding="utf-8")
            self.assertEqual(flows.apply_managed_rules(slug), 1)
            text = skill.read_text(encoding="utf-8")
            self.assertIn("Kiểu prompt ĐƠN GIẢN", text)
            self.assertIn("Mẫu prompt Muse theo chủ đề", text)
            self.assertIn("Cảnh kịch tính", text)
            self.assertEqual(flows.apply_managed_rules(slug), 0)  # ghi lại không nhân đôi
            self.assertEqual(flows.apply_managed_rules("thoai-phim"), 0)  # thoại phim không viết prompt video


if __name__ == "__main__":
    unittest.main()
