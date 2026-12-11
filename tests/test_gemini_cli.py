"""Tests verifying full Google Gemini CLI integration across HanaMedia."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runner import agent_cli, autorun, qc_cli, reference_qc, story_skills, video_review, workflows
from runner.editor import agent as editor_agent
from runner.editor.studio_v2.providers import PROVIDER_CAPABILITIES, ProviderAdapterRegistry
from runner.skillcenter import agents as sc_agents
from runner.skillcenter import engine_runner, installer, manifest
from runner.store import Store


class GeminiAgentCliTests(unittest.TestCase):
    def test_engines_constants_and_install(self):
        self.assertIn("gemini", agent_cli.ENGINES)
        self.assertEqual(agent_cli.ENGINE_NAMES["gemini"], "Gemini CLI")
        self.assertIn("gemini-2.5-pro", agent_cli.MODEL_PRESETS["gemini"])
        self.assertIn("gemini-2.5-flash", agent_cli.MODEL_PRESETS["gemini"])
        self.assertEqual(agent_cli.INSTALL["gemini"]["nt"], "npm install -g @google/gemini-cli")
        self.assertEqual(agent_cli.INSTALL["gemini"]["posix"], "npm install -g @google/gemini-cli")

    def test_models_save_and_load_gemini(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = agent_cli.save_models(tmp, {"gemini": "gemini-2.5-pro"})
            self.assertEqual(saved["gemini"], "gemini-2.5-pro")
            loaded = agent_cli.models(tmp)
            self.assertEqual(loaded["gemini"], "gemini-2.5-pro")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HANAMEDIA_MODEL", None)
                self.assertEqual(agent_cli.model_for("gemini", tmp), "gemini-2.5-pro")
            with self.assertRaises(ValueError):
                agent_cli.save_models(tmp, {"gemini": "bad model; rm -rf /"})

    def test_find_and_pick_gemini(self):
        def only_gemini(name):
            return "/usr/local/bin/gemini" if name == "gemini" else None

        with mock.patch.object(agent_cli, "candidates", return_value=[]):
            self.assertEqual(agent_cli.find("gemini", which=only_gemini), "/usr/local/bin/gemini")
            self.assertEqual(agent_cli.pick("auto", which=only_gemini), "gemini")
            self.assertEqual(agent_cli.pick("gemini", which=only_gemini), "gemini")

        def all_engines(name):
            return f"/usr/bin/{name}" if name in agent_cli.ENGINES else None

        with mock.patch.dict(os.environ, {"HANAMEDIA_ENGINE": "gemini"}, clear=False):
            self.assertEqual(agent_cli.pick("auto", which=all_engines), "gemini")
        with mock.patch.dict(os.environ, {"HANAMEDIA_ENGINE": ""}, clear=False):
            self.assertEqual(agent_cli.pick("auto", which=all_engines), "claude")
            self.assertEqual(agent_cli.pick("gemini", which=all_engines), "gemini")

    def test_logged_in_gemini_env_and_oauth_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(agent_cli, "_home", return_value=Path(tmp)):
                with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}, clear=False):
                    self.assertIsNone(agent_cli.logged_in("gemini", "/usr/bin/gemini"))
                with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=False):
                    self.assertTrue(agent_cli.logged_in("gemini", "/usr/bin/gemini"))
                with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}, clear=False):
                    gdir = Path(tmp) / ".gemini"
                    gdir.mkdir(parents=True, exist_ok=True)
                    (gdir / "oauth_creds.json").write_text('{"access_token":"ok"}', encoding="utf-8")
                    self.assertTrue(agent_cli.logged_in("gemini", "/usr/bin/gemini"))

    def test_login_gemini_opens_terminal(self):
        with mock.patch.object(agent_cli, "find", return_value="/usr/local/bin/gemini"), \
             mock.patch.object(agent_cli, "open_terminal") as open_term:
            agent_cli.login("gemini")
            open_term.assert_called_once()
            self.assertIn("gemini", open_term.call_args[0][0])

    def test_autorun_explain_mentions_gemini(self):
        self.assertIn("Gemini CLI", autorun.explain("gemini", 1, "401 unauthorized login required"))
        self.assertIn("Gemini CLI", autorun.explain("gemini", 1, "rate limit exceeded"))
        self.assertIn("Gemini CLI", autorun.explain("gemini", 2, "unknown error"))


class GeminiWorkflowsAndSkillCenterTests(unittest.TestCase):
    def test_gemini_line_stream_json_parser(self):
        self.assertEqual(
            workflows.gemini_line(json.dumps({"type": "init", "model": "gemini-2.5-pro"})),
            "▶ Gemini CLI bắt đầu làm việc · model gemini-2.5-pro",
        )
        self.assertEqual(
            workflows.gemini_line(json.dumps({"type": "message", "role": "assistant", "content": "Đang viết kịch bản..."})),
            "💬 Đang viết kịch bản...",
        )
        self.assertIsNone(
            workflows.gemini_line(json.dumps({"type": "message", "role": "user", "content": "ignored"})),
        )
        self.assertIn(
            "a.txt",
            workflows.gemini_line(json.dumps({"type": "tool_use", "tool_name": "read_file", "parameters": {"path": "a.txt"}})),
        )
        self.assertIn(
            "Bước này lỗi",
            workflows.gemini_line(json.dumps({"type": "tool_result", "status": "error", "output": "not found"})),
        )
        self.assertIn(
            "HOÀN TẤT",
            workflows.gemini_line(json.dumps({"type": "result", "status": "success"})),
        )
        self.assertIn(
            "DỪNG VÌ LỖI",
            workflows.gemini_line(json.dumps({"type": "error", "message": "quota exceeded"})),
        )
        self.assertIs(workflows.line_parser_for("gemini"), workflows.gemini_line)

    def test_sync_targets_and_sync_writes_dot_gemini_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "HanaMedia"
            home.mkdir()
            wf = workflows.Workflows(lambda: home)
            targets = dict(wf.sync_targets())
            self.assertIn("gemini", targets)
            self.assertEqual(targets["gemini"], home / ".gemini" / "skills")
            live = home / "workflows" / "demo" / "skills" / "writer"
            live.mkdir(parents=True, exist_ok=True)
            (home / "workflows" / "demo" / "workflow.json").write_text('{"name":"Demo"}', encoding="utf-8")
            (live / "SKILL.md").write_text("---\nname: writer\ndescription: demo\n---\n# Demo\n", encoding="utf-8")
            res = wf.sync("demo")
            self.assertIn("gemini", res)
            self.assertGreaterEqual(res["gemini"], 1)
            synced = list((home / ".gemini" / "skills").glob("*/SKILL.md"))
            self.assertTrue(synced)

    def test_skillcenter_manifest_agents_installer_and_engine_runner(self):
        self.assertIn("gemini", manifest.ENGINES)
        rec, errs = manifest.clean({"name": "demo", "engines": ["gemini"]}, "wf", "demo")
        self.assertEqual(errs, [])
        self.assertEqual(rec["engines"], ["gemini"])
        self.assertIn("gemini", sc_agents.ENGINE_CHOICES)
        for m in story_skills.manifests().values():
            self.assertIn("gemini", m["engines"])

        def only_gemini_and_py(name):
            if name in ("gemini", "python3", "python", "node"):
                return f"/usr/bin/{name}"
            return None

        with mock.patch.object(agent_cli, "candidates", return_value=[]), \
             mock.patch.object(agent_cli, "logged_in", return_value=True):
            chk = installer.environment(which=only_gemini_and_py, check_login=True)
            by_key = {c["key"]: c for c in chk["checks"]}
            self.assertIn("gemini", by_key)
            self.assertTrue(by_key["gemini"]["ok"])
            self.assertTrue(chk["ready"])

        with tempfile.TemporaryDirectory() as tmp:
            agent_cli.save_models(tmp, {"gemini": "gemini-2.5-flash"})
            runner = engine_runner.EngineRunner(lambda: tmp)
            with mock.patch.dict(os.environ, {"HANAMEDIA_MODEL": ""}, clear=False):
                cmd = runner.command("gemini", "/usr/bin/gemini", chat=False)
                chat_cmd = runner.command("gemini", "/usr/bin/gemini", chat=True)
            self.assertEqual(
                cmd,
                ["/usr/bin/gemini", "-p", "", "--output-format", "stream-json", "--approval-mode", "auto_edit", "-m", "gemini-2.5-flash"],
            )
            self.assertEqual(
                chat_cmd,
                ["/usr/bin/gemini", "--approval-mode", "auto_edit", "-m", "gemini-2.5-flash"],
            )


class GeminiQCTests(unittest.TestCase):
    def test_qc_cli_gemini_command_and_answer_parsing(self):
        self.assertIn("gemini", qc_cli.ENGINES)
        self.assertIn("gemini_cli", reference_qc.CLI_PROVIDERS)
        self.assertIn("gemini_cli", video_review.CLI_PROVIDERS)

        cmd = qc_cli.command("gemini", "/usr/bin/gemini", ["1.jpg"], Path("answer.txt"), model="gemini-2.5-pro")
        self.assertEqual(
            cmd,
            ["/usr/bin/gemini", "-p", "", "--output-format", "json", "--approval-mode", "plan", "-m", "gemini-2.5-pro"],
        )

        ok_proc = subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"response": '{"verdict":"pass","score":95}'}), stderr="")
        self.assertEqual(qc_cli.answer_of("gemini", ok_proc, Path("answer.txt")), '{"verdict":"pass","score":95}')

        err_proc = subprocess.CompletedProcess(cmd, 1, stdout="", stderr="401 unauthorized")
        with self.assertRaises(ValueError) as ctx:
            qc_cli.answer_of("gemini", err_proc, Path("answer.txt"))
        self.assertIn("Gemini CLI QC lỗi", str(ctx.exception))

        json_err = subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"error": "rate limited"}), stderr="")
        with self.assertRaises(ValueError):
            qc_cli.answer_of("gemini", json_err, Path("answer.txt"))

    def test_video_review_settings_accept_gemini_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "studio.db")
            saved = video_review.save_settings(store, {"provider": "gemini_cli", "enabled": True})
            self.assertEqual(saved["provider"], "gemini_cli")


class GeminiEditorAndStudioV2Tests(unittest.TestCase):
    def test_local_editor_agent_writes_gemini_md_and_builds_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            class FakeEditorService:
                model_home = None

                def _project_path(self, pid):
                    return root / f"{pid}.json"

                def get_project(self, pid):
                    return {
                        "id": pid,
                        "name": "Demo",
                        "timeline": {"clips": [{"id": "c1", "start": 0, "end": 5}]},
                    }

            runner = editor_agent.AgentEditRunner(FakeEditorService(), root / "ws")
            ws = runner.prepare("p1", "Cắt gọn video còn 30 giây")
            self.assertTrue((ws / "GEMINI.md").is_file())
            self.assertTrue((ws / "CLAUDE.md").is_file())
            self.assertTrue((ws / "AGENTS.md").is_file())

            with mock.patch.dict(os.environ, {"HANAMEDIA_MODEL": "gemini-2.5-pro"}, clear=False):
                cmd = runner.command("gemini", ws, "/usr/bin/gemini")
            self.assertEqual(
                cmd,
                ["/usr/bin/gemini", "-p", "", "--output-format", "stream-json", "--approval-mode", "auto_edit", "-m", "gemini-2.5-pro"],
            )
            manual = runner.prepare_manual("p1", "Tạo timeline")
            self.assertIn("gemini", manual["commands"])
            self.assertIn("--approval-mode auto_edit", manual["commands"]["gemini"])

    def test_studio_v2_provider_registry_supports_gemini_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("gemini_cli", PROVIDER_CAPABILITIES)
            self.assertEqual(PROVIDER_CAPABILITIES["gemini_cli"]["context_window_hint"], 1_000_000)
            reg = ProviderAdapterRegistry(Path(tmp))
            by_id = {p["provider_id"]: p for p in reg.list_providers()}
            self.assertIn("gemini_cli", by_id)

            fake_proc = subprocess.CompletedProcess(["gemini"], 0, stdout='{"ok": true}', stderr="")
            with mock.patch("runner.agent_cli.find", side_effect=lambda name: "/usr/bin/gemini" if name == "gemini" else None), \
                 mock.patch("subprocess.run", return_value=fake_proc) as run_mock:
                reg.set_group_routing({"planning": "gemini_cli"})
                res = reg.invoke_structured("planning", system_prompt="You are director.", user_prompt="Plan shots", allow_network=True)
                self.assertTrue(res["ok"])
                self.assertEqual(res["provider"], "gemini_cli")
                self.assertEqual(res["content"], '{"ok": true}')
                called_cmd = run_mock.call_args[0][0]
                self.assertEqual(called_cmd[:2], ["/usr/bin/gemini", "-p"])
                self.assertIn("--output-format", called_cmd)


class GeminiQtUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_ui_combos_and_buttons_include_gemini(self):
        from hanaqt.pages.agents import AgentsPage
        from hanaqt.pages.editor import EditorPage
        from hanaqt.pages.editor_studio_v2 import StudioV2Workspace
        from hanaqt.pages.references import ReferencesPage
        from hanaqt.pages.settings import SettingsPage
        from hanaqt.pages.skills import SkillsPage

        class DummyAPI:
            def get(self, *a, **kw):
                return {}
            def post(self, *a, **kw):
                return {}

        class FakeWindow:
            api = DummyAPI()
            toasts = []
            def toast(self, msg, error=False):
                self.toasts.append(msg)
            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = FakeWindow()
        ed = EditorPage(win)
        self.assertGreaterEqual(ed.agent_engine_combo.findData("gemini"), 0)

        v2 = StudioV2Workspace(win)
        any_combo = next(iter(v2.routing_combos.values()))
        self.assertGreaterEqual(any_combo.findText("gemini_cli"), 0)

        ref = ReferencesPage(win)
        self.assertGreaterEqual(ref.qc_provider.findData("gemini_cli"), 0)

        st = SettingsPage(win)
        self.assertGreaterEqual(st.review_provider.findData("gemini_cli"), 0)

        ag = AgentsPage(win)
        self.assertTrue(hasattr(ag, "ol_gemini"))
        self.assertTrue(hasattr(ag, "run_gemini"))

        from hanaqt.pages.skills import SkillsPage, engine_combo
        sk = SkillsPage(win)
        combo = engine_combo()
        self.assertGreaterEqual(combo.findData("gemini"), 0)
        mrow = sk._model_row("gemini", {"presets": {"gemini": ["gemini-2.5-pro", "gemini-2.5-flash"]}, "models": {"gemini": "gemini-2.5-pro"}})
        self.assertIsNotNone(mrow)


if __name__ == "__main__":
    unittest.main()
