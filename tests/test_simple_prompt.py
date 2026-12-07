"""Kiểu prompt đơn giản «1 là … 2 là …»: kỹ năng Codex / Claude, dọn chữ kỹ thuật trước khi gửi Muse."""
import tempfile
import unittest
from pathlib import Path

from runner import agent_rules, simple_prompt
from runner.muse import compose_request


class SimplePromptTests(unittest.TestCase):
    def test_technical_header_is_removed_before_muse(self):
        self.assertEqual(compose_request("SCENE 001 | Duration 8 seconds | Báo lao rất nhanh"), "Báo lao rất nhanh")
        self.assertEqual(compose_request("Duration 8 seconds. Dê con chạy xuống dốc"), "Dê con chạy xuống dốc")
        self.assertEqual(compose_request("SCENE 155 (duration 2.8 seconds) | a fox"), "a fox")
        self.assertEqual(compose_request("Shot of a leopard at dawn"), "Shot of a leopard at dawn")

    def test_beats_and_problems(self):
        self.assertEqual(len(simple_prompt.beats(simple_prompt.EXAMPLE_VIDEO)), 4)
        self.assertTrue(simple_prompt.is_simple(simple_prompt.EXAMPLE_CHASE))
        bad = "SCENE 1 | Duration 8 seconds | Setting: cliff; Camera: low angle"
        self.assertFalse(simple_prompt.is_simple(bad))
        self.assertEqual(len(simple_prompt.problems(bad)), 3)
        self.assertEqual(simple_prompt.beats("chạy 2 km rồi dừng"), [])

    def test_rules_block_reaches_codex_writer_skills(self):
        with tempfile.TemporaryDirectory() as folder:
            skill = Path(folder) / "SKILL.md"
            skill.write_text("---\nname: wildlife-motion-prompt-meta\n---\nPrompt: SCENE n | Duration ...\n", encoding="utf-8")
            self.assertTrue(agent_rules.apply_block(skill, "writer"))
            text = skill.read_text(encoding="utf-8")
            self.assertIn("1 là … 2 là … 3 là … 4 là …", text)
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


if __name__ == "__main__":
    unittest.main()
