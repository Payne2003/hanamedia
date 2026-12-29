"""Claim Studio viết kịch bản bằng Claude CLI: dùng CLI giả, không gọi Claude thật."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from runner.claim_studio import writer as W

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "claim_mau.json"
SAMPLE = "Đêm đó, tôi lỡ chuyến đò cuối cùng. Dưới chân đèn lồng, ai đó để lại một lá thư niêm phong. " * 2


def good_draft():
    data = json.loads(FIXTURE.read_text(encoding="utf-8-sig"))
    return data


class WriterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_propose_sends_sample_and_returns_text(self):
        seen = []
        def cli(prompt):
            seen.append(prompt)
            return "## 01\nY1\n## 02\nY2"
        text = W.propose(SAMPLE, cli=cli)
        self.assertIn(SAMPLE.strip(), seen[0])
        self.assertIn("## 01", text)

    def test_propose_rejects_too_short_sample(self):
        with self.assertRaises(W.WriterError):
            W.propose("ngắn", cli=lambda p: "x")

    def test_ideas_block_picks_one_idea(self):
        text = "## 01\nmột\n\n## 02\nhai\n\n## 03\nba\nchi tiết\n\n## 04\nbốn"
        self.assertEqual(W.ideas_block(text, "03"), "## 03\nba\nchi tiết")
        with self.assertRaises(W.WriterError):
            W.ideas_block(text, "09")
        with self.assertRaises(W.WriterError):
            W.ideas_block(text, "abc")

    def test_draft_accepts_valid_json_inside_text(self):
        payload = json.dumps(good_draft(), ensure_ascii=False)
        data = W.draft(SAMPLE, "## 03\nÝ", cli=lambda p: "Đây là kết quả:\n" + payload)
        self.assertEqual(data["ten"], good_draft()["ten"])

    def test_draft_retries_with_error_then_succeeds(self):
        calls = []
        payload = json.dumps(good_draft(), ensure_ascii=False)
        def cli(prompt):
            calls.append(prompt)
            return "không phải json" if len(calls) == 1 else payload
        W.draft(SAMPLE, "## 03\nÝ", cli=cli)
        self.assertEqual(len(calls), 2)
        self.assertIn("LẦN TRƯỚC SAI", calls[1])

    def test_draft_gives_up_after_max_attempts(self):
        with self.assertRaises(W.WriterError):
            W.draft(SAMPLE, "## 03\nÝ", cli=lambda p: "{}")

    def test_create_project_writes_files_and_prompts(self):
        data = good_draft()
        folder = W.create_project(self.root, data)
        self.assertTrue((folder / "du_an.json").is_file())
        self.assertIn("## Cảnh 1", (folder / "Lời thoại.md").read_text(encoding="utf-8"))
        self.assertTrue((folder / "Prompt" / "01_prompt_anh.txt").is_file())
        with self.assertRaises(W.WriterError):
            W.create_project(self.root, data)

    def test_claude_cli_reports_missing_cli(self):
        with self.assertRaises(W.WriterError):
            W.claude_cli("x", find=lambda name: None)


if __name__ == "__main__":
    unittest.main()
