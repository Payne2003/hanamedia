"""Cổng API AI Skill Center: phân quyền phía backend + chặn đưa kịch bản chưa duyệt vào Studio qua HTTP.
Không gọi Claude Code / Codex / nền tảng tạo video (GIẢ LẬP)."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from app import AppServer, Handler
from runner.skillcenter.center import NEEDS, SkillCenter
from runner.store import Store
from runner.workflows import Workflows

SCRIPT = {"duration": 16, "scenes": [{"scene": 1, "duration": 8, "prompt": "SCENE 1 | Duration 8 seconds | a fox runs"},
                                     {"scene": 2, "duration": 8, "prompt": "SCENE 2 | Duration 8 seconds | the fox rests"}]}


class CenterPermissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.patch = mock.patch("pathlib.Path.home", return_value=base / "user")
        self.patch.start()
        (base / "user").mkdir()
        self.settings = {}
        self.center = SkillCenter(Workflows(lambda: base / "HanaMedia"),
                                  (lambda k, d=None: self.settings.get(k, d), self.settings.__setitem__))

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_every_action_has_a_handler(self):
        for action in NEEDS:
            self.assertTrue(callable(getattr(self.center, "do_" + action.replace("-", "_"), None)), action)

    def test_roles_are_enforced_before_any_work(self):
        overview = self.center.handle("overview", {}, "viewer")
        self.assertEqual(overview["role"], "viewer")
        self.assertIn("kich-ban", [w["slug"] for w in overview["workflows"]])
        with self.assertRaises(LookupError):
            self.center.handle("rm-rf", {}, "super_admin")
        denied = [("viewer", "review-save"), ("viewer", "outline-save"), ("content", "import"), ("content", "publish"),
                  ("dev", "publish"), ("dev", "approve"), ("dev", "rollback"), ("dev", "resolve"), ("editor", "permissions-save"),
                  ("viewer", "outline-write"), ("viewer", "review-revise")]
        for role, action in denied:
            with self.assertRaises(PermissionError, msg=f"{role} {action}"):
                self.center.handle(action, {}, role)
        # quyền chạy engine bị gỡ → thao tác gọi engine bị chặn dù còn quyền sửa sườn
        self.center.handle("permissions-save", {"matrix": {"content": ["view", "edit_outline"]}}, "super_admin")
        with self.assertRaises(PermissionError):
            self.center.handle("outline-extract", {"engine": "codex", "text": "x"}, "content")
        self.assertEqual(self.center.handle("outline-save", {"data": {"name": "A", "acts": [{"title": "1"}]}}, "content")["version"], 1)

    def test_engine_model_choice_is_saved_and_used_by_cli_commands(self):
        from runner.skillcenter.engine_runner import EngineRunner
        home = self.center.workflows.home
        with mock.patch.dict("os.environ", {"HANAMEDIA_MODEL": ""}):
            self.assertEqual(self.center.handle("models", {}, "viewer")["models"], {"claude": "", "codex": "", "gemini": ""})
            self.center.handle("models-save", {"claude": "opus"}, "viewer")  # khách nào cũng tự chọn model trên máy mình
            with self.assertRaises(ValueError):
                self.center.handle("models-save", {"claude": "--dangerously-skip-permissions"}, "super_admin")
            self.center.handle("models-save", {"claude": "opus", "codex": "gpt-x"}, "super_admin")
            runner = EngineRunner(lambda: home)
            args = runner.command("claude", "claude")
            self.assertEqual(args[args.index("--model") + 1], "opus")
            args = runner.command("codex", "codex")
            self.assertEqual(args[args.index("-m") + 1], "gpt-x")
            self.center.handle("models-save", {"claude": ""}, "super_admin")  # về mặc định của CLI
            self.assertNotIn("--model", runner.command("claude", "claude"))
            self.assertEqual(self.center.handle("models", {}, "viewer")["models"]["codex"], "gpt-x")
        with mock.patch.dict("os.environ", {"HANAMEDIA_MODEL": "sonnet"}):  # biến môi trường vẫn được ưu tiên
            args = EngineRunner(lambda: home).command("codex", "codex")
            self.assertEqual(args[args.index("-m") + 1], "sonnet")

    def test_engine_login_is_granted_freely_but_owner_only_actions_are_not(self):
        from runner.skillcenter.security import OWNER_ONLY, grants_for
        self.assertNotIn("install_engine", OWNER_ONLY)
        # cấp riêng trong key: khách Chỉ xem vẫn được cài / đăng nhập engine; không cấp được quyền chỉ Super Admin
        self.assertIn("install_engine", self.center.handle("overview", {}, "viewer", ("install_engine",))["allowed"])
        self.assertIn("install_engine", self.center.handle("overview", {}, "viewer")["allowed"])  # mọi khách đều cài được
        self.assertTrue(self.center.permissions.allows("viewer", "install_engine", ("install_engine",)))
        self.assertFalse(self.center.permissions.allows("viewer", "publish", ("publish",)))
        self.assertEqual(grants_for(False, {"state": "active", "allowed": ["engine_login"]}), ("install_engine",))
        self.assertEqual(grants_for(False, {"state": "expired", "allowed": ["engine_login"]}), ())
        self.assertEqual(grants_for(False, {"state": "not_enforced", "allowed": ["engine_login"]}), ())
        # hoặc tick trong ma trận cho một vai trò
        self.center.handle("permissions-save", {"matrix": {"editor": ["view", "install_engine"]}}, "super_admin")
        self.assertTrue(self.center.permissions.allows("editor", "install_engine"))
        self.assertTrue(self.center.permissions.allows("dev", "install_engine"))  # ma trận không tắt được

    def test_review_setting_is_owner_only_and_persists(self):
        with self.assertRaises(PermissionError):
            self.center.handle("review-setting", {"required": True}, "dev")
        self.assertTrue(self.center.handle("review-setting", {"required": True}, "super_admin")["review_required"])
        self.assertTrue(self.center.review_required())


    def test_revise_request_runs_engine_in_background_and_saves_new_version(self):
        from runner.skillcenter.engine_runner import EngineRunner
        from tests.test_skill_workflow import fake_bin, wait
        base = Path(self.temp.name)
        self.center.runner = EngineRunner(lambda: base / "HanaMedia", finder=lambda engine: fake_bin(base))
        folder = base / "HanaMedia" / "output" / "cao"
        folder.mkdir(parents=True)
        file = folder / "hanamedia_cao.json"
        file.write_text(json.dumps(SCRIPT), encoding="utf-8")
        self.center.handle("review-open", {"file": str(file)}, "content")
        task = self.center.handle("review-revise", {"file": str(file), "note": "thoại tự nhiên hơn", "engine": "codex"}, "content")
        info = wait(self.center.runner, task["id"])
        self.assertEqual(info["state"], "Completed", info)
        self.assertEqual(info["version"], 1)
        view = self.center.handle("review", {"file": str(file)}, "viewer")
        self.assertEqual(view["state"], "Reviewing")
        self.assertEqual(view["scenes"][0]["dialogue"], "Ta sẽ trở lại.")
        self.assertEqual(view["acts"]["rows"][0]["scenes"], 2)

    def test_script_summary_is_read_only_and_follows_latest_review_version(self):
        folder = Path(self.temp.name) / "HanaMedia" / "output" / "cao"
        folder.mkdir(parents=True)
        file = folder / "hanamedia_cao.json"
        file.write_text(json.dumps(SCRIPT), encoding="utf-8")
        summary = self.center.handle("script-summary", {"file": str(file)}, "viewer")
        self.assertEqual((summary["name"], summary["state"], summary["version"]), ("cao", "", 0))
        self.assertEqual([s["scene"] for s in summary["scenes"]], [1, 2])
        self.assertEqual(summary["acts"]["seconds"], 16)
        self.assertFalse((folder / "_review").exists())   # chỉ đọc: không tự mở bản duyệt
        self.center.handle("review-open", {"file": str(file)}, "content")
        view = self.center.handle("review", {"file": str(file)}, "viewer")
        scenes = [dict({k: v for k, v in s.items() if k != "problems"}, _from=i) for i, s in enumerate(view["scenes"])][:1]
        self.center.handle("review-save", {"file": str(file), "scenes": scenes}, "content")
        summary = self.center.handle("script-summary", {"file": str(file)}, "viewer")
        self.assertEqual((summary["state"], summary["version"], len(summary["scenes"])), ("Reviewing", 1, 1))
        with self.assertRaises(ValueError):
            self.center.handle("script-summary", {"file": str(Path(self.temp.name) / "ngoai.json")}, "viewer")


class SkillHTTPTests(unittest.TestCase):
    role = "viewer"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.patch = mock.patch("pathlib.Path.home", return_value=base / "user")
        self.patch.start()
        (base / "user").mkdir()
        self.folder = base / "HanaMedia"
        self.store = Store(base / "test.db")
        self.store.save_setting("claude_folder", str(self.folder))
        self.role_patch = mock.patch.object(Handler, "skill_role", lambda handler: self.role)
        self.role_patch.start()
        engine = type("E", (), {"snapshot": lambda self: {}, "changed": threading.Event()})()
        self.server = AppServer(0, self.store, engine)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        stop_ev = getattr(self.server, "_stop", None)
        if stop_ev is not None:
            stop_ev.set()
        for svc_name, method in (("automation", "shutdown"), ("veo", "stop"), ("autorun", "stop"), ("voice", "stop")):
            svc = getattr(self.server, svc_name, None)
            fn = getattr(svc, method, None) if svc is not None else None
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        refresh_t = getattr(self.server, "_skill_refresh_thread", None)
        if refresh_t is not None:
            refresh_t.join(timeout=5)
        self.role_patch.stop()
        self.patch.stop()
        self.temp.cleanup()

    def post(self, path, body, key=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        connection.request("POST", path, body=json.dumps(body), headers={
            "Content-Type": "application/json", "Origin": self.server.origin,
            "X-Runner-Key": self.server.secret if key is None else key})
        response = connection.getresponse()
        data = json.loads(response.read() or b"{}")
        connection.close()
        return response.status, data

    def test_key_role_and_unknown_action(self):
        self.assertEqual(self.post("/api/skills/overview", {}, key="sai")[0], 403)
        status, data = self.post("/api/skills/overview", {})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["role"], "viewer")
        self.assertEqual(self.post("/api/skills/publish", {"id": "x"})[0], 403)
        self.assertEqual(self.post("/api/skills/khong-co", {})[0], 404)
        self.role = "dev"
        status, data = self.post("/api/skills/outline", {"slug": "../../etc"})
        self.assertEqual(status, 400)
        self.assertNotIn("Traceback", json.dumps(data))

    def test_studio_import_blocked_until_script_is_approved(self):
        self.role = "content"
        project = self.folder / "output" / "cao"
        project.mkdir(parents=True)
        file = project / "hanamedia_cao.json"
        file.write_text(json.dumps(SCRIPT), encoding="utf-8")
        # mặc định bắt buộc duyệt: kịch bản mới trong output/ ở trạng thái chưa duyệt và bị chặn vào Studio
        status, data = self.post("/api/claude/read", {"path": str(file)})
        self.assertEqual(status, 400, data)
        self.assertIn("bắt buộc duyệt", data["error"])
        # mở bản duyệt → vẫn chặn ở trạng thái Reviewing
        self.assertEqual(self.post("/api/skills/review-open", {"file": str(file)})[0], 200)
        status, data = self.post("/api/claude/read", {"path": str(file)})
        self.assertEqual(status, 400)
        self.assertIn("chờ duyệt", data["error"])
        result = next(r for r in self.post("/api/claude/status", {})[1]["results"] if r["name"] == "cao")
        self.assertEqual(result["script_review"], "Reviewing")
        # sửa cảnh 2 rồi duyệt → Studio nhận bản đã sửa
        view = self.post("/api/skills/review", {"file": str(file)})[1]
        scenes = [dict({k: v for k, v in s.items() if k != "problems"}, _from=i) for i, s in enumerate(view["scenes"])]
        scenes[1]["prompt"] = "SCENE 2 | Duration 8 seconds | the fox sleeps"
        self.assertEqual(self.post("/api/skills/review-save", {"file": str(file), "scenes": scenes})[0], 200)
        self.assertEqual(self.post("/api/skills/review-approve", {"file": str(file)})[0], 200)
        status, data = self.post("/api/claude/read", {"path": str(file)})
        self.assertEqual(status, 200, data)
        self.assertIn("sleeps", data["prompts"][1])
        # file ngoài output/ bị từ chối
        self.assertEqual(self.post("/api/skills/review-open", {"file": str(self.folder / "x.json")})[0], 400)

    def test_review_required_setting_blocks_unreviewed_results(self):
        project = self.folder / "output" / "moi"
        project.mkdir(parents=True)
        file = project / "hanamedia_moi.json"
        file.write_text(json.dumps(SCRIPT), encoding="utf-8")
        self.role = "dev"
        self.assertEqual(self.post("/api/skills/review-setting", {"required": True})[0], 403)
        self.role = "super_admin"
        self.assertEqual(self.post("/api/skills/review-setting", {"required": True})[0], 200)
        status = self.post("/api/claude/status", {})[1]
        self.assertTrue(status["review_required"])
        code, data = self.post("/api/claude/read", {"path": str(file)})
        self.assertEqual(code, 400)
        self.assertIn("bắt buộc duyệt", data["error"])


if __name__ == "__main__":
    unittest.main()
