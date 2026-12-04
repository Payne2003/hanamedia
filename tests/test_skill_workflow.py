"""Workflow Builder (máy trạng thái + quy tắc thử lại), phân công agent, phân quyền, học từ lỗi.
Engine dùng trong test là tests/fake_skill_engine.py (GIẢ LẬP, không phải Claude Code / Codex thật)."""
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from runner.skillcenter import security
from runner.skillcenter.agents import AgentError, Assignments
from runner.skillcenter.engine_runner import EngineRunner
from runner.skillcenter.learning import Learning, LearningError
from runner.skillcenter.registry import Registry
from runner.skillcenter.workflow import FlowError, WorkflowBoard, production_view
from runner.workflows import Workflows

FAKE = Path(__file__).with_name("fake_skill_engine.py")


def fake_bin(base):
    if os.name == "nt":  # Windows không chạy được script #!/bin/sh; .cmd giống shim npm của codex.cmd / claude.cmd thật
        path = base / "fake-engine.cmd"
        path.write_text(f'@echo off\r\n"{sys.executable}" "{FAKE}"\r\n', encoding="utf-8")
        return str(path)
    path = base / "fake-engine"
    path.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{FAKE}'\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def wait(runner, task_id, seconds=20):
    for _ in range(int(seconds * 20)):
        info = runner.get(task_id)
        if info["state"] not in ("Running",) and info.get("finished"):
            return info
        time.sleep(.05)
    raise AssertionError("engine giả chưa xong")


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "HanaMedia"
        self.user = self.base / "user"
        self.user.mkdir()
        self.patch = mock.patch("pathlib.Path.home", return_value=self.user)
        self.patch.start()
        self.flows = Workflows(lambda: self.home)
        self.flows.list()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()


class WorkflowStateTests(Base):
    def test_plan_dependencies_and_costly_retry_rules(self):
        board = WorkflowBoard(lambda: self.home)
        assign = Assignments(lambda: self.home, self.flows)
        data = assign.get("universal")
        agents = {a["id"]: a for a in data["agents"]}
        self.assertEqual(agents["master"]["skills"][0], "universal-video-workflow")  # slot conductor
        self.assertEqual(agents["rendering"]["slot"], "studio")
        order = data["plan"]
        self.assertLess(order.index("prompt"), order.index("rendering"))
        items = board.create_plan("Báo săn mồi", "universal", order, {a["id"]: a for a in data["agents"]}, ["S1", "S2"])
        render = [i for i in items if i["step"] == "rendering"]
        self.assertEqual(len(render), 2)
        self.assertTrue(all(i["costly"] for i in render))
        with self.assertRaises(FlowError):
            board.create_plan("Báo săn mồi", "universal", order, {}, [])  # dự án còn việc dở
        first = next(i for i in items if i["state"] == "Ready" and i["step"] == "analysis")
        # chạy → cần duyệt → duyệt → hoàn thành
        board.transition(first["id"], "Running", "u")
        with self.assertRaises(FlowError):
            board.transition(first["id"], "Completed", "u")
        board.transition(first["id"], "Reviewing", "u")
        board.transition(first["id"], "Approved", "u")
        board.transition(first["id"], "Completed", "u")
        # việc không tốn phí: lỗi → tự thử lại được trong giới hạn
        nxt = next(i for i in board.items("Báo săn mồi") if i["state"] == "Ready" and not i["costly"])
        board.transition(nxt["id"], "Running", "u")
        board.transition(nxt["id"], "Failed", "u", "Agent lỗi")
        self.assertEqual(board.auto_retry("Báo săn mồi"), [nxt["id"]])
        # việc tốn phí
        job = board.add_item("Video lẻ", "rendering", "Tạo video S9", "S9", costly=True)
        self.assertEqual(job["state"], "Ready")
        with self.assertRaises(FlowError):
            board.transition(job["id"], "Running", "u")       # không chạy từ Workflow Builder
        board.mark_submitted(job["id"], "u")
        self.assertTrue(board.item(job["id"])["submitted"])
        board.transition(job["id"], "Blocked", "u", "Không rõ đã gửi được chưa")
        with self.assertRaises(FlowError):
            board.retry(job["id"], "u", confirm=True)         # chưa xác minh → từ chối dù đã xác nhận
        self.assertEqual(board.auto_retry("Video lẻ"), [])    # không bao giờ tự thử lại
        with self.assertRaises(FlowError):
            board.mark_submitted(job["id"], "u")              # không gửi lại từ Blocked
        board.verify(job["id"], "failed", "u", "Không có video trên nền tảng")
        self.assertEqual(board.item(job["id"])["state"], "Failed")
        with self.assertRaises(FlowError):
            board.retry(job["id"], "u")                       # thiếu xác nhận chi phí
        board.retry(job["id"], "u", confirm=True)
        board.mark_submitted(job["id"], "u")
        with self.assertRaises(FlowError):
            board.transition(job["id"], "Completed", "u")     # chưa xác minh có video
        board.verify(job["id"], "ok", "u")
        self.assertEqual(board.item(job["id"])["state"], "Reviewing")
        events = board.events(job["id"])
        self.assertTrue(any(e["target"] == "Failed" for e in events))

    def test_production_view_maps_legacy_states(self):
        view = production_view({"tasks": [{"id": 1, "stage": "video", "status": "error", "scene_no": 3},
                                          {"id": 2, "stage": "script", "status": "done"}]})
        self.assertEqual(view[0]["state"], "Failed")
        self.assertTrue(view[0]["costly"])
        self.assertEqual(view[1]["state"], "Completed")

    def test_assignment_save_keeps_legacy_slots_and_rejects_cycles(self):
        assign = Assignments(lambda: self.home, self.flows)
        data = assign.get("universal")
        agents = {a["id"]: {"skills": a["skills"], "depends": a["depends"], "engine": a["engine"],
                            "order": a["order"], "enabled": a["enabled"]} for a in data["agents"]}
        agents["prompt"]["skills"] = ["universal-prompt-generator", "dynamic-style-master"]
        agents["prompt"]["engine"] = "codex"
        saved = assign.save("universal", agents)
        self.assertEqual(self.flows.load("universal")["agents"]["writer"]["skill"], "universal-prompt-generator")
        self.assertEqual(next(a for a in saved["agents"] if a["id"] == "prompt")["engine"], "codex")
        agents["analysis"]["depends"] = ["prompt"]
        agents["prompt"]["depends"] = ["analysis"]
        with self.assertRaises(AgentError):
            assign.save("universal", agents)


class SecurityTests(unittest.TestCase):
    def test_roles_and_owner_only_actions(self):
        with tempfile.TemporaryDirectory() as temp:
            perms = security.Permissions(Path(temp) / "p.json")
            self.assertTrue(perms.allows("super_admin", "publish"))
            self.assertFalse(perms.allows("dev", "publish"))
            self.assertTrue(perms.allows("dev", "import_skill"))
            self.assertFalse(perms.allows("content", "import_skill"))
            self.assertTrue(perms.allows("content", "edit_outline"))
            with self.assertRaises(PermissionError):
                perms.require("viewer", "run_workflow")
            perms.save({"content": ["view", "publish", "approve", "sync"]})   # quyền chỉ của Super Admin bị bỏ
            self.assertFalse(perms.allows("content", "publish"))
            self.assertTrue(perms.allows("content", "sync"))
            self.assertTrue(perms.allows("super_admin", "manage_permissions"))
        self.assertEqual(security.role_for(True, {}), "super_admin")
        self.assertEqual(security.role_for(False, {"state": "active", "role": "admin"}), "dev")
        self.assertEqual(security.role_for(False, {"state": "expired", "role": "admin"}), "viewer")

    def test_redact_hides_credentials(self):
        text = ("key sk-ant-api03-abcdefghijklmnopqrstuvwx and AIzaSyA1234567890abcdefghijklmnopqrstu "
                "password=hunter22 Bearer abcdefghijklmnopqrstuvwxyz0123 otp: 123456")
        out = security.redact(text)
        for secret in ("abcdefghijklmnopqrstuvwx", "AIzaSy", "hunter22", "abcdefghijklmnopqrstuvwxyz0123", "123456"):
            self.assertNotIn(secret, out)
        self.assertIn("password=***", out)


class EngineStartFailureTests(Base):
    def test_unrunnable_engine_marks_task_failed_and_releases_log(self):
        bad = self.base / "khong-chay-duoc.txt"   # không có quyền chạy (Linux) / không phải chương trình (Windows)
        bad.write_text("không phải chương trình", encoding="utf-8")
        runner = EngineRunner(lambda: self.home, finder=lambda engine: str(bad))
        with self.assertRaises(ValueError):
            runner.start("review-revise", "codex", "lệnh", "thử")
        (task,) = list((self.home / "skillcenter" / "tasks").iterdir())
        info = runner.get(task.name)
        self.assertEqual(info["state"], "Failed")
        self.assertTrue(info["finished"])
        self.assertIn("codex", info["error"])
        (task / "run.log").unlink()   # file log đã đóng: Windows cho xóa (trước đây bị khóa → dọn thư mục tạm lỗi)


    def test_task_status_survives_a_transient_read_error(self):
        runner = EngineRunner(lambda: self.home, finder=lambda engine: fake_bin(self.base))
        folder = self.home / "skillcenter" / "tasks" / "abcdef123456"
        folder.mkdir(parents=True)
        runner._write(folder, {"id": "abcdef123456", "state": "Completed", "finished": 1})
        real = Path.read_text
        calls = []

        def flaky(path, *args, **kwargs):  # như Windows: lần đọc đầu trùng lúc task.json đang được thay
            if path.name == "task.json" and not calls:
                calls.append(1)
                raise PermissionError(13, "file đang được thay")
            return real(path, *args, **kwargs)
        with mock.patch("pathlib.Path.read_text", flaky):
            self.assertEqual(runner.get("abcdef123456")["state"], "Completed")
        with self.assertRaises(ValueError):
            runner.get("000000000000")   # việc không có thật vẫn báo lỗi

class LearningTests(Base):
    def test_failed_video_to_published_rule_with_regression_test_and_rollback(self):
        registry = Registry(lambda: self.home)
        registry.scan()
        runner = EngineRunner(lambda: self.home, finder=lambda engine: fake_bin(self.base))
        learning = Learning(registry, runner)
        skill = "universal/universal-prompt-generator"
        with self.assertRaises(LearningError):
            learning.report(skill, "khong-co", "lỗi", "content")
        cand = learning.report(skill, "continuity", "Màu lông báo đổi giữa cảnh 2 và 3", "content", "bao.mp4", "S3")
        self.assertEqual(cand["state"], "Draft")
        task = learning.generate(cand["id"], "codex", "dev")
        info = wait(runner, task["id"])
        self.assertEqual(info["state"], "Completed", info)
        cand = registry.candidate(cand["id"])
        self.assertIn("Không đổi màu lông", cand["diff"])
        tested = registry.test_candidate(cand["id"], "dev")
        result = tested["tests"][0]["result"]
        self.assertTrue(result["ok"], result)
        self.assertTrue(any(c["name"].startswith("Lỗi L") and c["ok"] for c in result["checks"]))
        registry.approve(cand["id"], "admin")
        registry.publish(cand["id"], "admin")
        self.flows.sync("universal")
        synced = self.home / ".claude" / "skills" / "universal-prompt-generator" / "SKILL.md"
        self.assertIn("Không đổi màu lông", synced.read_text(encoding="utf-8"))
        # bản ứng viên sau bỏ luật này → kiểm thử hồi quy không đạt
        live = registry.live_folder(skill)
        broken = self.base / "broken" / "universal-prompt-generator"
        import shutil
        shutil.copytree(live, broken)
        text = (broken / "SKILL.md").read_text(encoding="utf-8").replace("Không đổi màu lông nhân vật giữa các cảnh", "")
        (broken / "SKILL.md").write_text(text, encoding="utf-8")
        (broken / "skill.json").unlink()
        cand2 = registry.create_candidate(skill, broken, "edit", "bỏ luật", "dev")
        self.assertFalse(registry.test_candidate(cand2["id"], "dev")["tests"][0]["ok"])
        # rollback rồi đồng bộ lại
        first = [v for v in registry.versions(skill) if v["note"].startswith("Bản đầu")][0]
        registry.rollback(skill, first["id"], "admin")
        self.flows.sync("universal")
        self.assertNotIn("Không đổi màu lông", synced.read_text(encoding="utf-8"))
        self.assertTrue(learning.reports())

    def test_manual_rule_adds_regression_test(self):
        registry = Registry(lambda: self.home)
        registry.scan()
        learning = Learning(registry, None)
        cand = learning.report("universal/adaptive-quality-control", "duration", "Video 9 giây nhưng prompt ghi 8",
                               "content", rule="Luôn ghi đúng số giây của từng cảnh trong prompt")
        tests = cand["manifest"]["tests"]
        self.assertTrue(any("Luôn ghi đúng số giây" in " ".join(t["must_contain"]) for t in tests))
        self.assertIn("Luật rút ra từ lỗi video", cand["skill_md"])
        self.assertTrue(registry.test_candidate(cand["id"], "dev")["tests"][0]["ok"])


if __name__ == "__main__":
    unittest.main()
