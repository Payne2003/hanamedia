"""Cổng duy nhất của AI Skill Center cho app.py: mọi yêu cầu /api/skills/<thao tác> đi qua handle(), kiểm quyền phía
backend TRƯỚC khi làm gì (Permissions.require), lỗi trả về dạng chữ (không lộ đường dẫn / khóa)."""
import json
import os
import time
from pathlib import Path

from . import installer
from .agents import Assignments
from .engine_runner import EngineRunner
from .learning import CAUSES, Learning
from .outlines import Outlines
from .registry import Registry
from .script_review import ScriptReview
from .security import ACTIONS, OWNER_ONLY, ROLE_NAMES, Permissions, redact
from .workflow import STATES, WorkflowBoard

# thao tác → quyền cần có
NEEDS = {
    "overview": "view", "env": "view", "library": "view", "skill": "view", "candidate": "view", "agents": "view",
    "board": "view", "tests": "view", "errors": "view", "permissions": "view", "outlines": "view", "outline": "view",
    "reviews": "view", "review": "view", "script-summary": "view", "review-diff": "view", "version-diff": "view", "conflicts": "view", "verify": "view",
    "logs": "view_logs", "task": "view_logs",
    "install": "install_engine", "install-status": "install_engine", "login": "install_engine", "models": "view", "models-save": "install_engine",
    "import": "import_skill",
    "candidate-new": "edit_draft", "candidate-save": "edit_draft", "candidate-adopt": "edit_draft", "learning-ai": "edit_draft",
    "candidate-test": "test_skill", "approve": "approve", "reject": "approve", "publish": "publish",
    "skill-state": "publish", "rollback": "rollback",
    "sync": "sync", "resolve": "resolve_conflict",
    "agents-save": "assign_agents",
    "board-plan": "manage_workflow", "board-move": "manage_workflow", "board-submitted": "manage_workflow",
    "board-verify": "manage_workflow", "board-retry": "manage_workflow", "board-cancel": "manage_workflow",
    "error-report": "report_error",
    "permissions-save": "manage_permissions", "review-setting": "manage_permissions",
    "outline-save": "edit_outline", "outline-revert": "edit_outline", "outline-delete": "edit_outline",
    "outline-promote": "edit_outline", "outline-extract": "edit_outline", "outline-write": "run_workflow",
    "outline-collect": "run_workflow", "task-stop": "run_workflow",
    "review-open": "edit_script", "review-duplicate": "edit_script", "review-save": "edit_script", "review-revert": "edit_script",
    "review-approve": "edit_script", "review-rewrite": "edit_script", "review-apply-rewrite": "edit_script",
    "review-revise": "edit_script", "review-apply-revise": "edit_script",
    # Skill Engine V3.0 / Prompt Engineering V4.0 / Multi-Agent / GitHub Updater
    "v3-overview": "view", "v3-list": "view", "v3-get": "view", "v3-route": "view",
    "v3-compare": "view", "v3-export": "view", "v3-agents": "view", "v3-github-sources": "view",
    "v3-evaluate-prompt": "view", "v3-optimize-prompt": "view",
    "v3-test": "test_skill", "v3-benchmark": "test_skill", "v3-github-check": "test_skill",
    "v3-import": "import_skill", "v3-github-propose": "edit_draft",
    "v3-toggle": "publish", "v3-upgrade": "publish", "v3-update-all": "publish",
    "v3-github-approve": "publish", "v3-rollback": "rollback",
}
# thao tác gọi engine (tốn lượt AI) cần thêm quyền chạy
ENGINE_ACTIONS = ("learning-ai", "outline-extract", "outline-write", "review-rewrite", "review-revise")


class SkillCenter:
    def __init__(self, workflows, settings=None):
        self.workflows = workflows
        home = lambda: workflows.home
        self.settings = settings  # (get, save) của Store, có thể None trong test
        self.registry = Registry(home)
        self.runner = EngineRunner(home)
        self.learning = Learning(self.registry, self.runner)
        self.board = WorkflowBoard(home)
        self.assignments = Assignments(home, workflows)
        self.review = ScriptReview(home)
        self.outlines = Outlines(home, self.runner, self.review)
        self._env = (0, None)
        self._v3_registry = None
        self._v3_updater = None
        self._v3_orchestrator = None
        self._v3_prompt_engine = None

    @property
    def v3_registry(self):
        if self._v3_registry is None:
            from .v3.registry_v3 import SkillRegistryV3
            self._v3_registry = SkillRegistryV3(lambda: self.workflows.home)
        return self._v3_registry

    @property
    def v3_updater(self):
        if self._v3_updater is None:
            from .v3.github_updater import GitHubSkillUpdater
            self._v3_updater = GitHubSkillUpdater(self.v3_registry)
        return self._v3_updater

    @property
    def v3_orchestrator(self):
        if self._v3_orchestrator is None:
            from .v3.orchestrator import MultiAgentOrchestrator
            self._v3_orchestrator = MultiAgentOrchestrator(self.v3_registry)
        return self._v3_orchestrator

    @property
    def v3_prompt_engine(self):
        if self._v3_prompt_engine is None:
            from .v3.prompt_engine import PromptEngineeringEngine
            self._v3_prompt_engine = PromptEngineeringEngine()
        return self._v3_prompt_engine

    @property
    def permissions(self):
        return Permissions(self.workflows.home / "skillcenter" / "permissions.json")

    def setting(self, key, default=None):
        return self.settings[0](key, default) if self.settings else default

    def review_required(self):
        return bool(self.setting("review_required", True))

    # ---- cổng ----
    def handle(self, action, body, role, grants=()):
        if action not in NEEDS:
            raise LookupError("Không có thao tác này.")
        perms = self.permissions
        perms.require(role, NEEDS[action], grants)
        if action in ENGINE_ACTIONS:
            perms.require(role, "run_workflow", grants)
        body = body if isinstance(body, dict) else {}
        result = getattr(self, "do_" + action.replace("-", "_"))(body, role)
        if action == "overview" and grants:
            result["allowed"] = perms.allowed(role, grants)
        return result

    # ---- tổng quan + môi trường ----
    def environment(self, refresh=False):
        at, cached = self._env
        if refresh or not cached or time.time() - at > 120:
            cached = installer.environment(check_login=refresh)
            self._env = (time.time(), cached)
        return cached

    def do_overview(self, body, role):
        workflows = self.workflows.list()  # tạo workflow + kỹ năng mặc định (lần đầu) trước khi quét sổ
        skills = self.registry.scan(role)
        state = installer.SyncState(self.workflows.home / "skillcenter" / "sync.json")
        board = self.board.projects()
        return {"role": role, "role_name": ROLE_NAMES.get(role, role), "allowed": self.permissions.matrix().get(role, []),
                "actions": ACTIONS, "environment": self.environment(),
                "counts": {"skills": len(skills), "published": sum(s["state"] == "Published" for s in skills),
                           "disabled": sum(s["state"] == "Disabled" for s in skills),
                           "with_errors": sum(bool(s["errors"]) for s in skills),
                           "candidates": len(self.registry.candidates(states=("Draft", "Testing", "Approved"))),
                           "conflicts": len(state.conflicts), "projects": len(board),
                           "outlines": len(self.outlines.list())},
                "workflows": [{"slug": w["slug"], "name": w["name"]} for w in workflows],
                "review_required": self.review_required(), "states": STATES, "causes": CAUSES}

    def do_env(self, body, role):
        return self.environment(refresh=bool(body.get("refresh")))

    def do_install(self, body, role):
        from .. import agent_cli
        what = str(body.get("what") or "")
        started = agent_cli.install(what, str(body.get("lang") or "vi"))  # Git/Node/Python: cài nền; còn lại mở cửa sổ cài
        self.registry.audit(role, "install", what)
        if started.get("job"):
            return {"ok": True, "job": started["job"], "note": started["job"].get("step") or "Đang cài…"}
        return {"ok": True, "note": "Đã mở cửa sổ cài đặt. Cài xong bấm Kiểm tra lại."}

    def do_install_status(self, body, role):
        from .. import agent_cli
        return {"ok": True, "job": agent_cli.install_status(str(body.get("id") or ""))}

    def do_login(self, body, role):
        from .. import agent_cli
        agent_cli.login(str(body.get("engine") or ""))  # đăng nhập do chủ máy tự làm; tool không đọc / lưu thông tin
        return {"ok": True, "note": "Đã mở cửa sổ đăng nhập. Đăng nhập xong bấm Kiểm tra lại."}

    def do_models(self, body, role):
        from .. import agent_cli
        return {"models": agent_cli.models(self.workflows.home), "presets": agent_cli.MODEL_PRESETS,
                "env": bool(os.environ.get("HANAMEDIA_MODEL", "").strip())}

    def do_models_save(self, body, role):
        from .. import agent_cli
        values = {k: body.get(k) for k in ("claude", "codex", "gemini") if k in body}
        saved = agent_cli.save_models(self.workflows.home, values)
        self.registry.audit(role, "models", " · ".join(f"{k}={v or 'mặc định'}" for k, v in saved.items()))
        return {"ok": True, "models": saved}

    # ---- thư viện + phiên bản ----
    def do_library(self, body, role):
        return {"skills": self.registry.scan(role), "candidates": self.registry.candidates()}

    def do_skill(self, body, role):
        return self.registry.manifest(str(body.get("id") or ""))

    def do_skill_state(self, body, role):
        data = self.registry.set_live_state(str(body.get("id") or ""), str(body.get("state") or ""), role)
        self._sync(data["id"].split("/")[0])
        return data

    def do_import(self, body, role):
        workflow = str(body.get("workflow") or "")
        self.workflows.folder(workflow)
        return installer.import_to_staging(self.registry, workflow, body.get("source"), role)

    def do_candidate(self, body, role):
        return self.registry.candidate(str(body.get("id") or ""))

    def do_candidate_new(self, body, role):
        """Bản nháp để sửa một kỹ năng đang dùng (không sửa thẳng bản đang dùng)."""
        skill_id = str(body.get("id") or "")
        return self.registry.create_candidate(skill_id, self.registry.live_folder(skill_id), "edit",
                                              redact(str(body.get("note") or "Sửa kỹ năng"))[:300], role)

    def do_candidate_save(self, body, role):
        return self.registry.save_candidate_file(str(body.get("id") or ""), str(body.get("file") or "SKILL.md"),
                                                 body.get("text"), role)

    def do_candidate_adopt(self, body, role):
        """Bản sao người dùng sửa tay (xung đột đồng bộ) → bản ứng viên để kiểm thử + phát hành chính thức."""
        state = installer.SyncState(self.workflows.home / "skillcenter" / "sync.json")
        conflict = state.conflicts.get(str(body.get("path") or ""))
        if not conflict:
            raise ValueError("Không có xung đột ở chỗ này.")
        return self.registry.create_candidate(f"{conflict['workflow']}/{conflict['skill']}", Path(body["path"]), "edit",
                                              f"Bản sửa tay ở {conflict['target']}", role)

    def do_candidate_test(self, body, role):
        return self.registry.test_candidate(str(body.get("id") or ""), role)

    def do_approve(self, body, role):
        return self.registry.approve(str(body.get("id") or ""), role)

    def do_reject(self, body, role):
        return self.registry.reject(str(body.get("id") or ""), role, str(body.get("note") or ""))

    def do_publish(self, body, role):
        result = self.registry.publish(str(body.get("id") or ""), role, str(body.get("note") or ""))
        result["sync"] = self._sync(result["skill_id"].split("/")[0])
        return result

    def do_rollback(self, body, role):
        skill_id = str(body.get("id") or "")
        data = self.registry.rollback(skill_id, body.get("version_id"), role)
        return {"manifest": data, "sync": self._sync(skill_id.split("/")[0])}

    def do_version_diff(self, body, role):
        return self.registry.version_diff(str(body.get("id") or ""), body.get("version_id"))

    def do_tests(self, body, role):
        return {"tests": self.registry.tests()}

    # ---- đồng bộ ----
    def _sync(self, workflow):
        done = self.workflows.sync(workflow)
        return {"done": done, "report": self.workflows.last_sync}

    def do_sync(self, body, role):
        from .v3.workflow_bridge import sync_v3_skills_to_targets

        workflow = str(body.get("workflow") or "")
        result = self._sync(workflow)
        try:
            result["v3_sync"] = sync_v3_skills_to_targets(self.workflows.home, self.workflows.sync_targets())
        except (OSError, ValueError):
            pass
        self.registry.audit(role, "sync", workflow, json.dumps(result["done"]))
        return dict(result, verify=self._verify(workflow))

    def _verify(self, workflow):
        skills = [s.parent for s in sorted((self.workflows.folder(workflow) / "skills").glob("*/SKILL.md"))]
        return installer.verify(self.workflows.home / "skillcenter" / "sync.json", skills, self.workflows.sync_targets())

    def do_verify(self, body, role):
        return {"verify": self._verify(str(body.get("workflow") or ""))}

    def do_conflicts(self, body, role):
        state = installer.SyncState(self.workflows.home / "skillcenter" / "sync.json")
        pinned = [dict(v, path=k) for k, v in state.records.items() if v.get("pinned")]
        return {"conflicts": [dict(v, path=k) for k, v in state.conflicts.items()], "pinned": pinned}

    def do_resolve(self, body, role):
        result = installer.resolve(self.workflows.home / "skillcenter" / "sync.json",
                                   self.workflows.home / "skillcenter" / "backups", str(body.get("path") or ""),
                                   str(body.get("action") or ""))
        self.registry.audit(role, "resolve", result.get("skill", ""), f"{result.get('target', '')} · {result['action']}")
        return result

    # ---- agent + workflow ----
    def do_agents(self, body, role):
        return self.assignments.get(str(body.get("workflow") or ""))

    def do_agents_save(self, body, role):
        return self.assignments.save(str(body.get("workflow") or ""), body.get("agents"))

    def do_board(self, body, role):
        project = str(body.get("project") or "")
        return {"projects": self.board.projects(), "items": self.board.items(project) if project else [],
                "events": self.board.events(limit=50)}

    def do_board_plan(self, body, role):
        workflow = str(body.get("workflow") or "")
        data = self.assignments.get(workflow)
        scenes = body.get("scenes") if isinstance(body.get("scenes"), list) else \
            [s for s in str(body.get("scenes") or "").replace(",", "\n").splitlines() if s.strip()]
        items = self.board.create_plan(body.get("project"), workflow, data["plan"], {a["id"]: a for a in data["agents"]},
                                       scenes, role)
        return {"items": items}

    def do_board_move(self, body, role):
        return self.board.transition(body.get("id"), str(body.get("target") or ""), role, str(body.get("note") or ""))

    def do_board_submitted(self, body, role):
        return self.board.mark_submitted(body.get("id"), role, str(body.get("note") or ""))

    def do_board_verify(self, body, role):
        return self.board.verify(body.get("id"), str(body.get("result") or ""), role, str(body.get("note") or ""))

    def do_board_retry(self, body, role):
        return self.board.retry(body.get("id"), role, confirm=body.get("confirm") is True, note=str(body.get("note") or ""))

    def do_board_cancel(self, body, role):
        return {"items": self.board.cancel_project(str(body.get("project") or ""), role)}

    # ---- nhật ký + lỗi ----
    def do_logs(self, body, role):
        runs = []
        for flow in self.workflows.list():
            status = self.workflows.status(flow["slug"])
            if status.get("engine") or status.get("progress"):
                runs.append({"workflow": flow["slug"], "name": flow["name"], "running": status["running"],
                             "engine": status["engine"], "code": status["code"], "log": redact(status["log"])})
            folder = self.workflows.root / flow["slug"] / "runs"
            files = sorted(folder.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:10] if folder.is_dir() else []
            for file in files:
                runs.append({"workflow": flow["slug"], "file": file.name, "size": file.stat().st_size,
                             "updated": file.stat().st_mtime})
        return {"tasks": self.runner.list(), "runs": runs, "audit": self.registry.audit_log(100)}

    def do_task(self, body, role):
        return self.runner.get(str(body.get("id") or ""))

    def do_task_stop(self, body, role):
        return {"stopped": self.runner.stop(str(body.get("id") or ""))}

    def do_errors(self, body, role):
        video_errors = []
        for flow in self.workflows.list():
            for entry in self.workflows.requests(flow["slug"]):
                if "LỖI VIDEO" in entry:
                    video_errors.append({"workflow": flow["slug"], "text": redact(entry)[:2000]})
        skills = [s for s in self.registry.scan(role) if s["errors"]]
        return {"reports": self.learning.reports(), "requests": video_errors, "skill_errors": skills,
                "candidates": self.registry.candidates(states=("Draft", "Testing", "Approved")),
                "conflicts": self.do_conflicts({}, role)["conflicts"],
                "failed_tasks": [t for t in self.runner.list() if t.get("state") == "Failed"],
                "failed_items": [i for i in self.board.items() if i["state"] in ("Failed", "Blocked")]}

    def do_error_report(self, body, role):
        return self.learning.report(str(body.get("skill_id") or ""), str(body.get("cause") or ""),
                                    body.get("description"), role, body.get("video") or "", body.get("scene_id") or "",
                                    str(body.get("rule") or ""))

    def do_learning_ai(self, body, role):
        return self.learning.generate(str(body.get("id") or ""), str(body.get("engine") or ""), role,
                                      chat=body.get("chat") is True)

    # ---- phân quyền ----
    def do_permissions(self, body, role):
        return {"matrix": self.permissions.matrix(), "actions": ACTIONS, "roles": ROLE_NAMES,
                "owner_only": list(OWNER_ONLY)}

    def do_permissions_save(self, body, role):
        matrix = self.permissions.save(body.get("matrix"))
        self.registry.audit(role, "permissions", "matrix")
        return {"matrix": matrix}

    def do_review_setting(self, body, role):
        if not self.settings:
            raise ValueError("Không lưu được cài đặt.")
        self.settings[1]("review_required", body.get("required") is True)
        return {"review_required": self.review_required()}

    # ---- sườn kịch bản ----
    def do_outlines(self, body, role):
        return {"outlines": self.outlines.list(), "drafts": self.outlines.drafts()}

    def do_outline(self, body, role):
        return self.outlines.get(str(body.get("slug") or ""))

    def do_outline_save(self, body, role):
        return self.outlines.save(body.get("data"), role, body.get("slug") or None, str(body.get("note") or ""))

    def do_outline_revert(self, body, role):
        return self.outlines.revert(str(body.get("slug") or ""), body.get("version"), role)

    def do_outline_delete(self, body, role):
        self.outlines.delete(str(body.get("slug") or ""), role)
        return {"ok": True}

    def do_outline_promote(self, body, role):
        return self.outlines.promote(str(body.get("draft") or ""), body.get("data"), role)

    def do_outline_extract(self, body, role):
        return self.outlines.extract(str(body.get("engine") or ""), role, text=str(body.get("text") or ""),
                                     input_file=str(body.get("file") or ""), chat=body.get("chat") is True)

    def do_outline_write(self, body, role):
        return self.outlines.write(str(body.get("slug") or ""), str(body.get("engine") or ""), role,
                                   str(body.get("topic") or ""), str(body.get("characters") or ""), body.get("duration"),
                                   str(body.get("language") or "vi"), str(body.get("note") or ""), chat=body.get("chat") is True)

    def do_outline_collect(self, body, role):
        return self.outlines.collect(str(body.get("project") or ""))

    # ---- duyệt kịch bản ----
    def do_reviews(self, body, role):
        from .. import claude_bridge as bridge
        folder = self.workflows.home
        items = []
        for path in bridge.result_files(folder)[:200]:
            if path.suffix.lower() != ".json":
                continue
            items.append({"file": str(path), "name": path.parent.name, "state": self.review.status(path) or "",
                          "updated": path.stat().st_mtime})
        items.sort(key=lambda i: -i["updated"])
        return {"items": items, "review_required": self.review_required()}

    def do_review(self, body, role):
        return self.review.view(str(body.get("file") or ""))

    def do_script_summary(self, body, role):
        return self.review.summary(str(body.get("file") or ""))

    def do_review_open(self, body, role):
        return self.review.open(str(body.get("file") or ""), role)

    def do_review_duplicate(self, body, role):
        return self.review.duplicate(str(body.get("file") or ""), body.get("name"), role)

    def do_review_save(self, body, role):
        return self.review.save(str(body.get("file") or ""), body.get("scenes"), role, str(body.get("note") or ""))

    def do_review_revert(self, body, role):
        return self.review.revert(str(body.get("file") or ""), body.get("version"), role)

    def do_review_diff(self, body, role):
        return self.review.diff(str(body.get("file") or ""), body.get("from", 0), body.get("to", 0))

    def do_review_approve(self, body, role):
        return self.review.approve(str(body.get("file") or ""), role)

    def do_review_rewrite(self, body, role):
        file = str(body.get("file") or "")
        scene = int(body.get("scene") or 0)
        _, prompt = self.review.rewrite_prompt(file, scene, str(body.get("note") or ""))
        review = self.review

        def finish(info):
            review.apply_rewrite(file, scene, "Agent")
            return {"applied": True}

        return self.runner.start("review-rewrite", str(body.get("engine") or ""), prompt, f"Viết lại cảnh {scene}",
                                 on_finish=None if body.get("chat") is True else finish, chat=body.get("chat") is True,
                                 meta={"file": file, "scene": scene})

    def do_review_revise(self, body, role):
        """Yêu cầu sửa CẢ kịch bản: gọi Claude Code / Codex qua CLI (chạy nền → tự áp dụng; cửa sổ chat → bấm Áp dụng)."""
        file, note = str(body.get("file") or ""), str(body.get("note") or "")
        _, prompt = self.review.revise_prompt(file, note)
        review, chat = self.review, body.get("chat") is True

        def finish(info):
            view = review.apply_revise(file, "Agent", note)
            return {"applied": True, "version": view["version"]}

        return self.runner.start("review-revise", str(body.get("engine") or ""), prompt, "Sửa kịch bản theo yêu cầu",
                                 on_finish=None if chat else finish, chat=chat, meta={"file": file, "note": redact(note)[:300]})

    def do_review_apply_revise(self, body, role):
        return self.review.apply_revise(str(body.get("file") or ""), role, str(body.get("note") or ""))

    def do_review_apply_rewrite(self, body, role):
        return self.review.apply_rewrite(str(body.get("file") or ""), int(body.get("scene") or 0), role)

    # ---- Skill Engine V3.0 / Prompt Engineering V4.0 / Multi-Agent / GitHub Updater ----
    def do_v3_overview(self, body, role):
        skills = self.v3_registry.list_skills()
        agents = self.v3_orchestrator.list_agents()
        sources = self.v3_updater.list_sources()
        proposals = self.v3_updater.list_proposals()
        used_ids = {sid for ag in agents for sid in (ag.get("available_skills") or [])}
        active = sum(1 for s in skills if s.get("enabled", True))
        unused = sum(1 for s in skills if s["skill_id"] not in used_ids)
        return {
            "total_skills": len(skills),
            "active_skills": active,
            "disabled_skills": len(skills) - active,
            "unused_skills": unused,
            "agents_count": len(agents),
            "github_sources_count": len(sources),
            "pending_proposals": sum(1 for p in proposals if p.get("status") in ("pending", "pending_approval")),
            "skills": skills,
            "agents": agents,
            "proposals": proposals,
        }

    def do_v3_list(self, body, role):
        skills = self.v3_registry.list_skills(
            query=str(body.get("query") or ""),
            category=str(body.get("category") or ""),
            enabled_only=bool(body.get("enabled_only")),
        )
        return {"skills": skills, "count": len(skills)}

    def do_v3_get(self, body, role):
        skill_id = str(body.get("skill_id") or body.get("id") or "")
        level = int(body.get("level") or 3)
        data = self.v3_registry.resolve(skill_id, level=max(1, min(3, level)))
        data["versions"] = self.v3_registry.versions(skill_id)
        return data

    def do_v3_route(self, body, role):
        return self.v3_registry.route(
            str(body.get("task") or ""),
            model=str(body.get("model") or ""),
            mode=str(body.get("mode") or ""),
            include_resources=bool(body.get("include_resources")),
        )

    def do_v3_toggle(self, body, role):
        skill_id = str(body.get("skill_id") or body.get("id") or "")
        enabled = bool(body.get("enabled"))
        out = self.v3_registry.set_enabled(skill_id, enabled)
        self.registry.audit(role, "v3-toggle", skill_id, f"enabled={enabled}")
        return out

    def do_v3_upgrade(self, body, role):
        skill_id = str(body.get("skill_id") or body.get("id") or "")
        updated = body.get("updated_fields") if isinstance(body.get("updated_fields"), dict) else {}
        out = self.v3_registry.upgrade_skill(
            skill_id,
            updated,
            actor=role,
            note=str(body.get("note") or "Cập nhật kỹ năng V3"),
            bump_part=str(body.get("bump_part") or "minor"),
        )
        self.registry.audit(role, "v3-upgrade", skill_id, out.get("version", ""))
        return out

    def do_v3_rollback(self, body, role):
        skill_id = str(body.get("skill_id") or body.get("id") or "")
        target = body.get("target_version") or body.get("version") or None
        out = self.v3_registry.rollback(skill_id, target_version=target, actor=role)
        self.registry.audit(role, "v3-rollback", skill_id, str(target or "previous"))
        return out

    def do_v3_compare(self, body, role):
        skill_id = str(body.get("skill_id") or body.get("id") or "")
        v_idx = int(body.get("version_index", -1))
        return self.v3_registry.compare_versions(skill_id, version_index=v_idx)

    def do_v3_test(self, body, role):
        skill_id = body.get("skill_id") or body.get("id") or None
        return self.v3_registry.run_tests(str(skill_id) if skill_id else None)

    def do_v3_export(self, body, role):
        skill_id = str(body.get("skill_id") or body.get("id") or "")
        return self.v3_registry.export_skill(skill_id)

    def do_v3_import(self, body, role):
        payload = body.get("skill") if isinstance(body.get("skill"), dict) else body
        out = self.v3_registry.import_skill(payload, actor=role)
        self.registry.audit(role, "v3-import", out.get("skill_id", ""), out.get("version", ""))
        return out

    def do_v3_agents(self, body, role):
        task = str(body.get("task") or "").strip()
        if task:
            return {
                "agents": self.v3_orchestrator.list_agents(),
                "plan": self.v3_orchestrator.plan_execution(
                    task,
                    model=str(body.get("model") or "muse"),
                    mode=str(body.get("mode") or "text_to_video"),
                ),
            }
        return {"agents": self.v3_orchestrator.list_agents()}

    def do_v3_evaluate_prompt(self, body, role):
        from .v3.prompt_engine import PromptEvaluator
        ev = PromptEvaluator()
        return ev.evaluate(
            str(body.get("prompt") or ""),
            model=str(body.get("model") or "muse"),
            mode=str(body.get("mode") or "text_to_video"),
            duration=body.get("duration"),
            aspect=str(body.get("aspect") or "16:9"),
            reference_count=int(body.get("reference_count") or 0),
            silent_clip=bool(body.get("silent_clip")),
            bible=body.get("bible") if isinstance(body.get("bible"), dict) else None,
            previous_scene=body.get("previous_scene") if isinstance(body.get("previous_scene"), dict) else None,
            expected_subject=str(body.get("expected_subject") or ""),
            locked=bool(body.get("locked")),
            source=str(body.get("source") or "hanamedia"),
        )

    def do_v3_optimize_prompt(self, body, role):
        scene = body.get("scene") if isinstance(body.get("scene"), dict) else {"prompt": str(body.get("prompt") or "")}
        return self.v3_prompt_engine.compose_and_optimize(
            scene,
            model=str(body.get("model") or "muse"),
            mode=str(body.get("mode") or "text_to_video"),
            bible=body.get("bible") if isinstance(body.get("bible"), dict) else None,
            previous_scene=body.get("previous_scene") if isinstance(body.get("previous_scene"), dict) else None,
            reference_count=int(body.get("reference_count") or 0),
            locked=bool(body.get("locked")),
            source=str(body.get("source") or "hanamedia"),
        )

    def do_v3_benchmark(self, body, role):
        from .v3.benchmark import run_skill_benchmark
        limit = max(1, min(20, int(body.get("limit_per_category") or 20)))
        return run_skill_benchmark(limit_per_category=limit)

    def do_v3_github_sources(self, body, role):
        return {
            "sources": self.v3_updater.list_sources(),
            "proposals": self.v3_updater.list_proposals(),
        }

    def do_v3_github_check(self, body, role):
        repos = body.get("repos") if isinstance(body.get("repos"), list) else None
        live = body.get("live", True) is True
        return self.v3_updater.check_updates(repos=repos, live=live)

    def do_v3_github_propose(self, body, role):
        rules = body.get("extracted_rules") if isinstance(body.get("extracted_rules"), list) else []
        return self.v3_updater.propose_upgrade(
            str(body.get("skill_id") or ""),
            str(body.get("source_repo") or ""),
            [str(r) for r in rules],
            commit_sha=str(body.get("commit_sha") or ""),
            note=str(body.get("note") or ""),
        )

    def do_v3_github_approve(self, body, role):
        out = self.v3_updater.approve_proposal(str(body.get("proposal_id") or ""), actor=role)
        self.registry.audit(role, "v3-github-approve", str(body.get("proposal_id") or ""), out.get("status", ""))
        return out

    def do_v3_update_all(self, body, role):
        """Approve all pending, security-clean, license-valid, non-regressing proposals (never auto-runs unvetted GitHub code)."""
        applied = []
        skipped = []
        for prop in self.v3_updater.list_proposals():
            if prop.get("status") not in ("pending", "pending_approval"):
                continue
            pid = prop.get("id") or prop.get("proposal_id")
            try:
                res = self.v3_updater.approve_proposal(pid, actor=role)
                applied.append(res)
            except ValueError as err:
                skipped.append({"proposal_id": pid, "reason": str(err)})
        self.registry.audit(role, "v3-update-all", f"applied={len(applied)}", f"skipped={len(skipped)}")
        return {"applied": applied, "skipped": skipped, "applied_count": len(applied), "skipped_count": len(skipped)}

