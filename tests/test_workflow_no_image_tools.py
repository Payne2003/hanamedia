"""Workflow chỉ viết prompt: lần chạy Claude không được dùng MCP / connector (vidIQ, ElevenLabs, Canva… của tài khoản
claude.ai) để tạo ảnh; kỹ năng Universal không được gợi ý rằng workflow phải tự có ảnh tham chiếu."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runner import universal_skills as pack
from runner import workflows as wf


class _Launched(Exception):
    pass


class NoImageToolsInWorkflowRuns(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        user = base / "user"
        user.mkdir()
        patcher = mock.patch("pathlib.Path.home", return_value=user)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.home = base / "HanaMedia"
        self.flows = wf.Workflows(lambda: self.home)
        self.flows.list()
        self.seen = {}

    def capture(self, args, **kw):
        self.seen = {"args": list(args), "env": kw.get("env") or {}}
        raise _Launched()

    def test_background_run_disables_mcp_and_connectors(self):
        with mock.patch("runner.agent_cli.find", return_value="claude"), \
                mock.patch.object(wf.subprocess, "Popen", side_effect=self.capture):
            with self.assertRaises(_Launched):
                self.flows.run("universal", "claude", "run")
        args, env = self.seen["args"], self.seen["env"]
        self.assertIn("--strict-mcp-config", args)
        self.assertNotIn("--mcp-config", args)
        self.assertEqual(args[args.index("--add-dir") + 1], str(self.home))
        self.assertEqual(env.get("ENABLE_CLAUDEAI_MCP_SERVERS"), "false")
        tools = args[args.index("--allowedTools") + 1]
        self.assertNotIn("mcp__", tools)

    def test_chat_window_disables_mcp_and_connectors(self):
        with mock.patch("runner.agent_cli.find", return_value="claude"), mock.patch("runner.agent_cli.WINDOWS", True), \
                mock.patch.object(wf.subprocess, "Popen", side_effect=self.capture), \
                mock.patch.object(wf.subprocess, "CREATE_NEW_CONSOLE", 16, create=True):
            with self.assertRaises(_Launched):
                self.flows.open_chat("universal", "claude", "congo")
        self.assertIn("--strict-mcp-config", self.seen["args"])
        self.assertEqual(self.seen["env"].get("ENABLE_CLAUDEAI_MCP_SERVERS"), "false")

    def test_chat_terminal_on_mac_linux_disables_connectors(self):
        opened = {}
        with mock.patch("runner.agent_cli.find", return_value="claude"), mock.patch("runner.agent_cli.WINDOWS", False), \
                mock.patch("runner.agent_cli.open_terminal", side_effect=lambda cmd, title: opened.update(cmd=cmd)):
            self.flows.open_chat("universal", "claude", "congo")
        self.assertIn("ENABLE_CLAUDEAI_MCP_SERVERS=false", opened["cmd"])
        self.assertIn("--strict-mcp-config", opened["cmd"])

    def test_windows_powershell_read_commands_are_allowed(self):
        for rule in ("PowerShell(Get-ChildItem:*)", "PowerShell(Get-Content:*)", "PowerShell(python:*)", "Bash(cat:*)"):
            self.assertIn(rule, wf.CLAUDE_TOOLS.split(","))
        for risky in ("PowerShell(Remove-Item", "PowerShell(Invoke-WebRequest", "PowerShell(Start-Process"):
            self.assertNotIn(risky, wf.CLAUDE_TOOLS)

    def test_skill_center_and_qc_runs_also_skip_mcp(self):
        from runner import qc_cli
        from runner.skillcenter.engine_runner import EngineRunner
        runner = EngineRunner(lambda: self.home)
        self.assertIn("--strict-mcp-config", runner.command("claude", "claude"))
        self.assertIn("--strict-mcp-config", qc_cli.command("claude", "claude", ["a.png"], self.home / "x.txt"))


class UniversalSkillsSayTextOnly(unittest.TestCase):
    def test_router_no_longer_says_scenes_are_blocked_without_images(self):
        self.assertNotIn("chặn cảnh nếu thiếu ảnh", pack.ROUTER_SKILL)
        self.assertNotIn("cần ảnh tham chiếu", pack.ROUTER_SKILL)
        self.assertIn("KHÔNG tạo", pack.ROUTER_SKILL)
        self.assertNotIn("AI Asset", pack.PROMPTS_SKILL)

    def test_untouched_old_router_and_prompt_skills_get_upgraded(self):
        old_router = ('4d9ef55092f27cca',)
        self.assertEqual(pack.UPGRADES[f"{pack.ROUTER}/SKILL.md"], old_router)
        self.assertIn("e6307c91691ca3f9", pack.UPGRADES[f"{pack.PROMPTS}/SKILL.md"])
        for rel, text in pack.files().items():
            # bản mới không được nằm trong danh sách «bản cũ» (nếu không sẽ bị ghi đè mãi)
            self.assertNotIn(hashlib.sha256(text.encode("utf-8")).hexdigest()[:16], pack.UPGRADES.get(rel, ()))

    def test_ensure_universal_replaces_old_router_file_but_keeps_edited_one(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name) / "HanaMedia"
        with mock.patch("pathlib.Path.home", return_value=Path(temp.name)):
            flows = wf.Workflows(lambda: home)
            flows.list()
            target = home / "workflows" / "universal" / "skills" / pack.ROUTER / "SKILL.md"
            old = ("---\nname: \"scene-render-router\"\n---\nold\n")
            target.write_text(old, encoding="utf-8")
            with mock.patch.dict(pack.UPGRADES, {f"{pack.ROUTER}/SKILL.md": (hashlib.sha256(old.encode()).hexdigest()[:16],)}):
                flows.ensure_universal()
            self.assertEqual(target.read_text(encoding="utf-8"), pack.ROUTER_SKILL)
            target.write_text("bản tự sửa", encoding="utf-8")
            flows.ensure_universal()
            self.assertEqual(target.read_text(encoding="utf-8"), "bản tự sửa")


if __name__ == "__main__":
    unittest.main()
