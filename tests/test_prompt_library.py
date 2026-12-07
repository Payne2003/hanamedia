import re
import unittest

from runner import prompt_library as lib
from runner import simple_prompt

LABEL = re.compile(r"[A-Za-z]+\s*:\s")


class PromptLibraryTest(unittest.TestCase):
    def test_all_files_load(self):
        for name in lib.FILES:
            data = lib.load(name)
            self.assertEqual(data["schema_version"], 1)

    def test_nothing_claims_to_be_tested(self):
        for name in ("muse_prompts", "other_models_index", "converted_for_muse"):
            for item in lib.load(name)["items"]:
                self.assertIs(item["hanamedia_tested"], False, item.get("uid") or item.get("id"))
        for item in lib.load("muse_prompts")["items"] + lib.load("other_models_index")["items"]:
            self.assertIs(item["muse_verified"], False)
        for m in lib.masters():
            self.assertEqual(m["status"], "untested_in_hanamedia")
        for c in lib.converted():
            self.assertEqual(c["status"], "converted_untested")

    def test_every_prompt_keeps_its_source(self):
        repos = {s["repo"] for s in lib.load("sources")["sources"]}
        self.assertEqual(len(repos), 5)
        levels = set(lib.load("sources")["evidence_levels"])
        for item in lib.load("muse_prompts")["items"] + lib.load("other_models_index")["items"]:
            self.assertIn(item["source_repo"], repos)
            self.assertTrue(item["license"])
            self.assertIn(item["evidence"], levels)

    def test_muse_and_other_models_are_separate(self):
        muse = lib.load("muse_prompts")["items"]
        other = lib.load("other_models_index")["items"]
        self.assertTrue(all(e["evidence"] != "none_other_model" and e["text"] for e in muse))
        self.assertTrue(all(e["evidence"] == "none_other_model" for e in other))
        # Prompt của bên thứ ba (model khác) chỉ lưu chỉ mục, không chép toàn văn.
        self.assertTrue(all(not e["text_included"] and "text" not in e for e in other))

    def test_no_duplicate_prompts(self):
        uids = [e["uid"] for e in lib.examples(muse_only=False)]
        self.assertEqual(len(uids), len(set(uids)))

    def test_masters_cover_priority_themes_in_simple_english_style(self):
        all_uids = {e["uid"] for e in lib.examples(muse_only=False)}
        for theme in lib.THEMES:
            self.assertGreaterEqual(len(lib.masters(theme)), 3, theme)
        for m in lib.masters():
            for text in (m["template"], m["example"]):
                self.assertNotRegex(text, LABEL)
                self.assertEqual(simple_prompt.unfield(text), text)
                self.assertIn("1. ", text)
                self.assertIn("2. ", text)
            self.assertTrue(set(m["based_on"]) <= all_uids, m["id"])
            self.assertTrue(lib.fill(m, **{k: k for k in m["slots"]}))
        for c in lib.converted():
            self.assertNotRegex(c["prompt"], LABEL)
            self.assertIn(c["inspired_by"], all_uids)

    def test_fill_refuses_missing_slots(self):
        with self.assertRaises(KeyError):
            lib.fill(lib.masters("wildlife_documentary", "fight")[0], animals="wolves")

    def test_rules_carry_muse_lessons(self):
        self.assertIn("exactly two wolves", simple_prompt.RULES)
        self.assertIn("one continuous shot", simple_prompt.RULES)


if __name__ == "__main__":
    unittest.main()


class OutlineSkillUpgradeTest(unittest.TestCase):
    def test_outline_writer_gets_drama_rules_and_master_prompts(self):
        from runner import agent_rules
        self.assertEqual(agent_rules.PROMPT_SKILLS["kich-ban"], "story-outline-writer")
        block = agent_rules.render("prompt")
        self.assertIn("Cảnh kịch tính", block)
        self.assertIn("Mẫu prompt Muse theo chủ đề", block)
        for m in lib.masters():
            self.assertIn(m["example"], block)
        self.assertIn(simple_prompt.RULES, block)
        self.assertIn("Mẫu prompt Muse theo chủ đề", agent_rules.render("writer"))

    def test_outline_plan_asks_for_english_prompts(self):
        import inspect
        from runner.skillcenter import outlines
        src = inspect.getsource(outlines.OutlineLibrary.plan) if hasattr(outlines, "OutlineLibrary") else inspect.getsource(outlines)
        self.assertIn("TIẾNG ANH", src)
        self.assertIn('language="en"', src)
