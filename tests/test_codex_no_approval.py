"""Codex chạy ngầm không được hỏi quyền (không ai bấm đồng ý), và lỗi bị chặn quyền không được báo «Thành công»."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from runner import qc_cli, release_notes, workflows
from runner.skillcenter.engine_runner import EngineRunner

BLOCKED_LOG = ('2026-12-20T07:02:32Z ERROR codex_core::tools::router: error=exec_command failed: '
               'CreateProcess { message: "Rejected(\\"approval request failed\\")" }')


class CodexNoApprovalTests(unittest.TestCase):
    def test_flag_in_every_codex_exec(self):
        with tempfile.TemporaryDirectory() as temp:
            args = EngineRunner(lambda: temp).command("codex", "codex")
        self.assertIn("exec", args)
        self.assertIn('approval_policy="never"', args)
        self.assertIn("workspace-write", args)
        qc = qc_cli.command("codex", "codex", ["a.png"], "ans.txt")
        self.assertIn('approval_policy="never"', qc)
        self.assertIn("read-only", qc)
        self.assertIn("*CODEX_NO_ASK", Path(workflows.__file__).read_text(encoding="utf-8"))

    def test_blocked_reason(self):
        self.assertIn("bị chặn quyền", workflows.blocked_reason(BLOCKED_LOG))
        self.assertEqual(workflows.blocked_reason("Đã ghi xong kịch bản."), "")

    def test_engine_runner_marks_blocked_run_failed(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = EngineRunner(lambda: temp)
            fake = Path(temp) / "fake_codex.py"
            fake.write_text(f"import sys\nsys.stdin.read()\nprint({BLOCKED_LOG!r})\n", encoding="utf-8")
            runner.find = lambda engine: sys.executable
            runner.command = lambda engine, exe, chat=False: [sys.executable, str(fake)]
            done = []
            info = runner.start("outline-plan", "codex", "viết kịch bản", "Kịch bản theo sườn",
                                on_finish=lambda i: done.append(1) or {"state": "Completed"})
            path = runner.root / info["id"] / "task.json"
            for _ in range(250):
                data = json.loads(path.read_text(encoding="utf-8"))
                if data.get("finished"):
                    break
                time.sleep(.02)
            self.assertEqual(data["state"], "Failed")
            self.assertIn("bị chặn quyền", data["error"])

    def test_popup_guide(self):
        first = release_notes.CURRENT_RELEASE["items"][0]
        self.assertIn("approval request failed", first["title"])
        self.assertTrue(first["steps"])


if __name__ == "__main__":
    unittest.main()
