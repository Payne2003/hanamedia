"""Quy trình sản xuất thống nhất: chuyển cảnh sang Tạo video hàng loạt, xuất TXT, trạng thái dự án, kiểm tra kịch bản,
không gian Viết kịch bản 5 bước và AI Skill Center 2 mục ngang.

Backend hàng đợi là `runner.store.Store` THẬT (SQLite tạm) nên kiểm tra chống trùng là kiểm tra thật.
Phần giao diện chạy Qt offscreen với cửa sổ giả; Muse / Veo / Claude Code / Codex thật KHÔNG được gọi.
"""
import math
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from hanaqt.services import script_checks, script_export as sx
from hanaqt.services.project_state import BACKUP_NAME, STORE_NAME, MemoryStore, ProjectState, migrate
from hanaqt.services.studio_transfer import (CHUNK, MemoryResume, Package, Scene, TransferError, batch_id, chunk_ranges, muse_bodies,
                                             package_from_read, route, signature, transfer, validate, veo_bodies)
from runner.store import Store


class StoreApi:
    """Giả lập ApiClient.post bằng Store.enqueue thật (cùng quy tắc 1–200 prompt, chống trùng theo batch + vị trí)."""

    def __init__(self, store, fail_on=None):
        self.store, self.calls, self.fail_on = store, [], fail_on

    def post(self, path, body, **_k):
        self.calls.append((path, body))
        if self.fail_on is not None and len(self.calls) == self.fail_on:
            raise RuntimeError("Mất kết nối giữa chừng")
        if path != "/api/jobs":
            raise AssertionError(path)
        return {"added": self.store.enqueue(body["prompts"], body["cost"], body["batch"], body.get("images"), body.get("mode", "text"),
                                            body.get("sources"), body.get("scene_ids"), body.get("options"), body.get("append"),
                                            bool(body.get("more")))}


def package(n, provider="muse", **kw):
    scenes = [Scene(prompt=f"Wide shot of scene number {i + 1}.", order=i + 1, code=f"SC{i + 1:03d}") for i in range(n)]
    return Package(project_id="proj-x", project_name="Demo", scenes=scenes, script_version=3, provider=provider, **kw)


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "studio.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def jobs(self):
        with self.store.connect() as db:
            return [dict(r) for r in db.execute("SELECT prompt, ordinal, batch FROM jobs ORDER BY ordinal")]

    def test_chunking_counts_for_1_10_50_200_201_500_1000_scenes(self):
        for n in (1, 10, 50, 200, 201, 500, 1000):
            with self.subTest(scenes=n):
                store = Store(Path(self.tmp.name) / f"s{n}.sqlite3")
                api = StoreApi(store)
                pkg = package(n)
                pkg.project_id = f"proj-{n}"
                result = transfer(api, pkg, options={}, cost=1)
                self.assertEqual(result["count"], n)
                self.assertEqual(result["chunks"], math.ceil(n / 200))
                self.assertTrue(all(1 <= len(body["prompts"]) <= 200 for _p, body in api.calls))
                with store.connect() as db:
                    rows = [dict(r) for r in db.execute("SELECT prompt, ordinal FROM jobs ORDER BY ordinal")]
                self.assertEqual(len(rows), n)
                self.assertEqual([r["prompt"] for r in rows], pkg.prompts())     # đúng thứ tự cảnh
                self.assertEqual([r["ordinal"] for r in rows], list(range(n)))

    def test_interrupted_transfer_resumes_without_duplicate_jobs(self):
        pkg, resume = package(450), MemoryResume()
        first = StoreApi(self.store, fail_on=3)                          # nhóm 1, 2 vào hàng đợi; nhóm 3 mất kết nối
        with self.assertRaises(RuntimeError):
            transfer(first, pkg, options={}, cost=1, resume=resume)
        self.assertEqual(len(self.jobs()), 400)
        second = StoreApi(self.store)
        result = transfer(second, pkg, options={}, cost=1, resume=resume)
        self.assertTrue(result["resumed"])
        self.assertEqual(len(second.calls), 1)                           # chỉ gửi nhóm còn thiếu
        self.assertEqual(len(self.jobs()), 450)

    def test_resending_everything_without_progress_memory_adds_nothing(self):
        pkg = package(450)
        transfer(StoreApi(self.store), pkg, options={}, cost=1, resume=MemoryResume())
        again = StoreApi(self.store)
        transfer(again, pkg, options={}, cost=1, resume=MemoryResume())  # app mở lại, mất bộ nhớ tiến độ
        self.assertEqual(len(again.calls), 3)
        self.assertEqual(len(self.jobs()), 450)                          # backend bỏ qua các nhóm đã có

    def test_changed_content_gets_a_new_batch_and_never_touches_the_old_one(self):
        a, b = package(3), package(3)
        b.scenes[1].prompt = "Different prompt for scene two."
        self.assertNotEqual(signature(a), signature(b))
        self.assertNotEqual(batch_id(signature(a)), batch_id(signature(b)))
        self.assertEqual(signature(a), signature(package(3)))            # cùng nội dung → cùng mã (tất định)

    def test_routing_muse_veo_and_flow(self):
        self.assertEqual(route("muse"), "muse")
        self.assertEqual(route(""), "muse")
        for name in ("veo", "Veo 3", "flow", "google-flow", "veo-3.1"):
            self.assertEqual(route(name), "veo", name)
        calls = []
        api = SimpleNamespace(post=lambda path, body, **_k: calls.append((path, body)) or {"added": len(body["prompts"])})
        transfer(api, package(250, provider="flow", model="Veo 3.1 - Fast", aspect="9:16"), options={}, cost=1)
        self.assertEqual([c[0] for c in calls], ["/api/veo/enqueue"] * 2)
        self.assertEqual([len(c[1]["prompts"]) for c in calls], [200, 50])
        self.assertEqual({c[1]["aspect"] for c in calls}, {"9:16"})
        self.assertEqual(len({c[1]["batch"] for c in calls}), 2)          # mỗi nhóm một mã riêng nhưng tất định
        again = veo_bodies(package(250, provider="flow", model="Veo 3.1 - Fast", aspect="9:16"), "chrome")
        self.assertEqual([c[1]["batch"] for c in calls], [b["batch"] for b in again[:2]])
        muse = muse_bodies(package(5), {}, 1)
        self.assertNotIn("model", muse[0])                                # Muse không có trường nhà cung cấp

    def test_validation_blocks_bad_packages_before_anything_is_sent(self):
        api = SimpleNamespace(post=mock.Mock())
        empty = package(2)
        empty.scenes[1].prompt = "   "
        with self.assertRaises(TransferError):
            transfer(api, empty, options={}, cost=1)
        with self.assertRaises(TransferError):
            validate(package(0))
        many_refs = package(1)
        many_refs.scenes[0].images = [f"{i:032x}" for i in range(11)]
        with self.assertRaises(TransferError):
            validate(many_refs)
        with self.assertRaises(TransferError):
            validate(package(1, provider="veo", model="Veo 9"))
        api.post.assert_not_called()

    def test_deleted_fixed_character_retries_the_chunk_without_dropping_scenes(self):
        sent = []

        def post(path, body, **_k):
            sent.append(body)
            if body["options"]["characters"]:
                raise RuntimeError("Ảnh nhân vật cố định không còn trong thư viện.")
            return {"added": len(body["prompts"])}
        result = transfer(SimpleNamespace(post=post), package(3), options={"characters": ["a" * 32]}, cost=1)
        self.assertEqual(result["count"], 3)
        self.assertEqual(sent[-1]["options"]["characters"], [])
        self.assertEqual(len(sent[-1]["prompts"]), 3)

    def test_chunk_ranges_and_package_from_read_keep_order_codes_and_images(self):
        self.assertEqual(chunk_ranges(201), [(0, 200), (200, 201)])
        self.assertEqual(CHUNK, 200)
        pkg = package_from_read({"prompts": ["a", "b"], "images": [["x" * 32], []], "scene_ids": ["y" * 32, None], "name": "Demo",
                                 "folder_key": "k1", "signature": "sig"}, "file.json", {"aspect": "9:16", "duration": 8})
        self.assertEqual([s.code for s in pkg.scenes], ["001", "002"])
        self.assertEqual(pkg.scenes[0].images, ["x" * 32])
        self.assertEqual(pkg.scenes[0].scene_id, "y" * 32)
        self.assertEqual((pkg.project_id, pkg.aspect), ("k1", "9:16"))


SCENES = [
    {"scene": 1, "act": 1, "title": "Mở đầu", "prompt": "Wide shot.\nSecond line.", "dialogue": "Xin chào", "description": "Cảnh một"},
    {"scene": 2, "act": 1, "prompt": "Close-up.", "dialogue": ""},
    {"scene": 3, "act": 2, "prompt": "Final shot.", "dialogue": "Tạm biệt"},
]


class ExportTests(unittest.TestCase):
    def test_prompt_txt_is_one_prompt_per_line_without_blank_lines_headers_or_numbers(self):
        text = sx.prompt_txt(SCENES + [{"scene": 4, "prompt": "  "}])
        self.assertEqual(text, "Wide shot. Second line.\nClose-up.\nFinal shot.\n")
        self.assertNotIn("\n\n", text)
        self.assertEqual(sx.prompt_txt(SCENES, numbered=True).splitlines()[0], "1. Wide shot. Second line.")
        self.assertEqual(sx.prompt_txt([]), "")

    def test_order_is_kept_and_files_are_utf8_without_bom_and_lf(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dialogue.txt"
            sx.write_text(path, sx.dialogue_txt(SCENES))
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            self.assertNotIn(b"\r", raw)
            self.assertEqual(raw.decode("utf-8"), "Xin chào\nTạm biệt\n")

    def test_scope_selection_whole_chapter_selected_and_approved(self):
        self.assertEqual(len(sx.select_scenes(SCENES, "project")), 3)
        self.assertEqual([s["scene"] for s in sx.select_scenes(SCENES, "chapter", chapter="2")], [3])
        self.assertEqual([s["scene"] for s in sx.select_scenes(SCENES, "selected", selected={1, 3})], [1, 3])
        self.assertEqual(sx.select_scenes(SCENES, "approved", approved=False), [])
        self.assertEqual([s["scene"] for s in sx.select_scenes(SCENES, "approved", approved=False, locked={2})], [2])
        self.assertEqual(len(sx.select_scenes(SCENES, "approved", approved=True)), 3)

    def test_script_txt_project_json_and_filename(self):
        self.assertIn("Chương 2", sx.script_txt(SCENES))
        self.assertTrue(sx.script_txt(SCENES).startswith("Chương 1\nSC001 · Mở đầu"))
        self.assertIn('"scenes"', sx.project_json({"name": "x", "version": 2, "state": "Approved"}, SCENES))
        self.assertEqual(sx.filename("Kịch bản số 1", "prompt"), "Kịch-bản-số-1-prompt.txt")
        self.assertTrue(sx.filename("a", "project").endswith(".json"))


class ChecksTests(unittest.TestCase):
    def test_severity_levels_and_per_scene_results(self):
        scenes = [{"scene": 1, "prompt": "A", "duration": 5, "images": ["x"], "act": 1},
                  {"scene": 2, "prompt": "", "duration": 5, "images": [], "act": 1},
                  {"scene": 3, "prompt": "A", "duration": 5, "images": ["x"], "act": 1}]
        r = script_checks.run_checks(scenes)
        levels = {f["level"] for f in r["findings"]}
        self.assertIn("error", levels)
        self.assertGreaterEqual(r["counts"]["error"], 1)
        self.assertTrue(any(f["code"] == "missing_prompt" and f["level"] == "error" for f in r["findings"]))
        self.assertTrue(any(f["code"] == "duplicate_prompt" for f in r["findings"]))
        self.assertIn(2, {f["scene"] for f in r["findings"] if f["code"] == "missing_prompt"})
        clean = script_checks.run_checks([{"scene": 1, "prompt": "A good prompt", "duration": 5, "images": ["x"], "act": 1}])
        self.assertEqual(clean["counts"]["error"], 0)


class ProjectStateTests(unittest.TestCase):
    def test_autosave_is_debounced_and_flushes_once(self):
        store, queue = MemoryStore(), []
        state = ProjectState(store, scheduler=lambda delay, fn: queue.append(fn))
        state.open("a.json", "A")
        state.set("step", "prompts")
        state.lock(2)
        self.assertEqual(len(queue), 1)                                   # nhiều thay đổi → một lần ghi hẹn giờ
        self.assertTrue(state.pending)
        self.assertIsNone(store.load(STORE_NAME))
        queue[0]()
        self.assertFalse(state.pending)
        saved = store.load(STORE_NAME)
        self.assertEqual(saved["projects"]["a.json"]["step"], "prompts")
        self.assertEqual(saved["projects"]["a.json"]["locked"], [2])

    def test_migration_is_idempotent_keeps_data_drops_secrets_and_backs_up(self):
        old = {"version": 1, "current": "a.json", "projects": {"a.json": {"file": "a.json", "name": "A", "step": "review", "token": "SECRET",
                                                                           "skills": {"prompt": "skill-1", "api_key": "x"}}}}
        once = migrate(old)
        self.assertEqual(migrate(once), once)
        self.assertNotIn("SECRET", repr(once))
        self.assertEqual(once["projects"]["a.json"]["step"], "review")
        store = MemoryStore()
        store.save(STORE_NAME, old)
        ProjectState(store)
        self.assertEqual(store.load(BACKUP_NAME)["version"], 1)            # bản gốc được sao lưu trước khi di trú
        self.assertEqual(store.load(STORE_NAME)["version"], 2)
        self.assertEqual(migrate(None)["projects"], {})
        self.assertEqual(migrate("garbage")["projects"], {})

    def test_stale_ai_result_never_overwrites_user_edits(self):
        state = ProjectState(MemoryStore())
        state.open("a.json")
        token = state.claim()
        self.assertTrue(state.still_current(token))
        state.set("scope", "chapter")                                      # người dùng sửa trong lúc AI chạy
        self.assertFalse(state.still_current(token))

    def test_multiple_projects_keep_their_own_skill_locks_and_duplicate_copies_choices_only(self):
        state = ProjectState(MemoryStore())
        state.open("a.json", "A")
        state.set_skill("prompt", "kich-ban/skill-a")
        state.lock(1)
        state.open("b.json", "B")
        self.assertEqual(state.skill("prompt"), "")
        self.assertEqual(state.locked(), set())
        state.set_skill("prompt", "kich-ban/skill-b")
        self.assertEqual(state.skill("prompt", "a.json"), "kich-ban/skill-a")
        copy = state.duplicate("a.json", "a-copy.json", "A copy")
        self.assertEqual(copy["skills"]["prompt"], "kich-ban/skill-a")
        self.assertEqual(state.current, "a-copy.json")
        with self.assertRaises(ValueError):
            state.set_skill("not-a-module", "x")
        with self.assertRaises(ValueError):
            state.set_step("nope")

    def test_forget_and_close(self):
        state = ProjectState(MemoryStore())
        state.open("a.json")
        state.forget("a.json")
        self.assertEqual(state.current, "")
        self.assertIsNone(state.project("a.json"))


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        win = mock.MagicMock()
        win.pages = {}
        win.state = {}
        return win

    def test_navigation_titles_were_renamed_but_page_ids_kept(self):
        from hanaqt import i18n
        from hanaqt.app import NAV, NAV_TITLES
        self.assertEqual(NAV_TITLES["studio"], "Tạo video hàng loạt")
        self.assertEqual(NAV_TITLES["agents"], "Viết kịch bản")
        self.assertEqual(NAV_TITLES["skills"], "AI Skill Center")
        keys = [k for _s, ks in NAV for k in ks]
        for page in ("agents", "references", "studio", "skills"):
            self.assertIn(page, keys)
        self.assertNotIn("home", keys)
        for gone in ("narration", "voice"):       # đã bỏ Thoại phim và AI Voice
            self.assertNotIn(gone, keys)          # đã bỏ trang Trang chủ
        vi = next(v for k, v in i18n.TRANSLATIONS.items() if k.lower().startswith("vi"))
        en = next(v for k, v in i18n.TRANSLATIONS.items() if k.lower().startswith("en"))
        self.assertEqual(vi["nav.studio"], "Tạo video hàng loạt")
        self.assertEqual(en["nav.studio"], "Batch Video Production")

    def test_workspace_has_five_steps_and_jumps_freely_without_losing_project_state(self):
        from hanaqt.pages.script.workspace import ScriptWorkspace
        ws = ScriptWorkspace(self.window())
        self.assertEqual(ws.key, "agents")
        self.assertEqual(list(ws.stepper.keys), ["outline", "script", "prompts", "review", "export"])
        ws.project.open("a.json", "A")
        ws.project.lock(3)
        for step in ("export", "outline", "review", "prompts", "script"):
            ws.go(step)
            self.assertIs(ws.stack.currentWidget(), ws.panels[step])
            self.assertEqual(ws.project.locked(), {3})
        self.assertEqual(ws.project.project()["step"], "script")
        with mock.patch.object(ws.window, "show_page") as show:
            ws.go("review")
            ws.go("export")
            for call in show.call_args_list:
                self.assertNotEqual(call.args[0], "skills")                # không bước nào mở AI Skill Center

    def test_workspace_keeps_agent_page_attributes_used_by_narration(self):
        from hanaqt.pages.script.workspace import ScriptWorkspace
        ws = ScriptWorkspace(self.window())
        self.assertIn("slug", ws.wf)
        self.assertTrue(callable(ws.send_video))
        ws.script_key = ("", 0)
        self.assertEqual(ws.step, "script")

    def test_agents_page_opens_review_inside_the_workspace_not_skill_center(self):
        from hanaqt.pages.agents import AgentsPage
        win = self.window()
        page = AgentsPage(win)
        page.open_review("output/x/hanamedia_x.json")
        win.open_script_review.assert_called_once_with("output/x/hanamedia_x.json")
        for call in win.show_page.call_args_list:
            self.assertNotEqual(call.args[0], "skills")

    def test_export_panel_blocks_video_transfer_until_approved_but_allows_file_export(self):
        from PySide6.QtWidgets import QPushButton
        from hanaqt.pages.script.export import ExportPanel
        state = ProjectState(MemoryStore())
        state.open("a.json", "A")
        panel = ExportPanel(self.window(), state)
        panel.file, panel.info = "a.json", {"allowed": ["edit_script"]}
        for review_state, expect in (("Reviewing", False), ("Approved", True)):
            panel.build({"review": {"name": "A", "state": review_state, "scenes": SCENES}})
            host = panel.build({"review": {"name": "A", "state": review_state, "scenes": SCENES}})
            buttons = {b.text(): b for b in host.findChildren(QPushButton)}
            self.assertEqual(buttons["→ Tạo video hàng loạt"].isEnabled(), expect, review_state)
            self.assertTrue(buttons["Prompt TXT"].isEnabled())

    def test_skill_center_has_two_horizontal_sections_and_no_inner_sidebar(self):
        from PySide6.QtWidgets import QFrame, QPushButton
        import hanaqt.pages.skills as skills
        for name in ("TABS", "TAB_ICONS", "TAB_SUB"):
            self.assertFalse(hasattr(skills, name), name)
        with mock.patch.object(skills.prefs, "get", side_effect=lambda k, d="": d), \
                mock.patch.object(skills.prefs, "get_json", return_value=None):
            page = skills.SkillsPage(self.window())
        self.assertEqual([k for k, _ in skills.SECTIONS], ["library", "settings"])
        self.assertEqual([t for _k, t in skills.SECTIONS], ["THƯ VIỆN SKILL", "CÀI ĐẶT SKILL & HỆ THỐNG"])
        self.assertEqual(page.section, "library")
        self.assertEqual([c.objectName() for c in page.findChildren(QFrame) if c.objectName() == "subnav"], [])
        self.assertEqual([b.text() for b in page.section_btns.values()], ["THƯ VIỆN SKILL", "CÀI ĐẶT SKILL && HỆ THỐNG"])
        self.assertEqual([g for g, *_ in skills.GROUPS], list("ABCDEF"))
        old = {"overview", "v3", "installer", "agents", "board", "logs", "errors", "permissions"}
        self.assertEqual(old, set(skills.TAB_GROUP))                       # mọi nội dung cũ có chỗ trong nhóm A–F
        self.assertTrue(all(isinstance(b, QPushButton) for b in page.section_btns.values()))

    def test_skill_picker_only_for_modules_that_can_use_skills(self):
        from hanaqt.components.skill_picker import MODULE_CATEGORIES, SkillPicker, skills_for
        win = self.window()
        win.api.post.return_value = {"skills": [{"id": "w/a", "name": "A", "state": "Published", "category": "prompt"},
                                                {"id": "w/b", "name": "B", "state": "Draft", "category": "prompt"},
                                                {"id": "w/c", "name": "C", "state": "Published", "category": "qc"}]}
        with self.assertRaises(ValueError):
            SkillPicker(win, "studio")
        self.assertIn("prompt", MODULE_CATEGORIES)
        listed = skills_for("prompt", win.api.post.return_value["skills"])
        self.assertEqual([s["id"] for s in listed], ["w/a"])               # chỉ Skill đã Published đúng nhóm

    def test_release_notes_guide_the_new_pages(self):
        from runner.release_notes import CURRENT_RELEASE, LATEST_RELEASE_ID
        self.assertEqual(CURRENT_RELEASE["id"], LATEST_RELEASE_ID)
        first = CURRENT_RELEASE["items"][:4]
        self.assertEqual([i["action_page"] for i in first], ["batch_images", "batch_images", "batch_images", "batch_images"])
        auto = next(i for i in CURRENT_RELEASE["items"] if "Chạy tự động" in " ".join(i["steps"]) and len(i["steps"]) >= 8)
        self.assertIn("ĐỌC KỸ", auto["title"])                 # hướng dẫn chi tiết từng bước
        for item in first:
            self.assertTrue(item["steps"] and item["title"] and item["action_label"])


class FakeApi:
    """API giả cho không gian Viết kịch bản: không gọi Agent / Muse thật."""
    ready = True

    def __init__(self):
        self.calls = []
        self.running = False

    def post(self, path, body=None):
        self.calls.append((path, body or {}))
        if path == "/api/skills/overview":
            return {"allowed": ["view", "edit_script", "edit_outline", "run_workflow"], "workflows": []}
        if path == "/api/skills/outlines":
            return {"outlines": [{"slug": "dai-bang", "name": "Đại bàng", "version": 1, "acts": 3, "duration": 600}], "drafts": []}
        if path == "/api/skills/outline":
            return {"slug": "dai-bang", "name": "Đại bàng", "duration": 600, "hook": "", "acts": [{"title": "Hồi 1", "share": 100}]}
        if path == "/api/skills/reviews":
            return {"items": [{"file": "output/p/hanamedia_p.json", "name": "p", "state": "Reviewing", "updated": 1}]}
        if path == "/api/skills/review":
            return {"state": "Reviewing", "scenes": [{"scene": 1, "prompt": "x"}], "version": 1}
        if path == "/api/workflows/outline-run":
            self.running = True
            return {"status": {"engine": (body or {}).get("engine"), "running": True}, "project": "p"}
        if path == "/api/workflows/status":
            return {"status": {"engine": "codex", "running": self.running, "code": None if self.running else 0}, "workflow": {"slug": "kich-ban"}}
        return {}


class AutoPipelineTests(unittest.TestCase):
    """Chọn sườn → «Chạy tự động» → Agent viết kịch bản + prompt → tự mở bước Kiểm duyệt (không tự duyệt, không tự chạy video)."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def workspace(self, engines):
        from hanaqt.pages.script import workspace as wsmod
        from hanaqt.pages import agents as agmod
        api = FakeApi()
        toasts = []
        win = SimpleNamespace(api=api, pages={}, state={}, toast=lambda m, e=False: toasts.append((m, e)), show_page=mock.Mock(),
                              open_style_remake=lambda: None, refresh=lambda: None)
        sync = lambda work, ok, fail=None: ok(work())     # noqa: E731 - chạy đồng bộ cho test
        patches = [mock.patch.object(wsmod, "run_async", sync), mock.patch.object(agmod, "run_async", sync)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        ws = wsmod.ScriptWorkspace(win)
        ws.script.wf.update(owner=True, engines=engines, list=[{"slug": "kich-ban", "name": "Kịch bản theo sườn"}])
        ws.project.close()
        return ws, api, toasts

    def test_script_page_inside_workspace_drops_duplicate_blocks(self):
        ws, _api, _t = self.workspace({"claude": True})
        s = ws.script
        for w in (s.prog_card, s.summary_card, s.claude_card, s.ol_panel, s.header):
            self.assertTrue(w.isHidden(), w)
        self.assertFalse(hasattr(ws, "footer"))
        self.assertFalse(hasattr(ws, "btn_save"))

    def test_auto_run_uses_first_installed_engine_and_follows_the_run_to_review(self):
        ws, api, toasts = self.workspace({"codex": True, "gemini": True})
        ws.start_auto({"slug": "dai-bang", "topic": "Chú hổ con", "characters": "", "seconds": 120})
        run = [c for c in api.calls if c[0] == "/api/workflows/outline-run"]
        self.assertEqual(len(run), 1)
        self.assertEqual((run[0][1]["engine"], run[0][1]["outline"], run[0][1]["topic"]), ("codex", "dai-bang", "Chú hổ con"))
        self.assertEqual((ws.step, ws.auto["project"]), ("script", "p"))
        # đang chạy → đầu trang có dòng «Bước i/n: … · %»
        ws.script.wf["status"] = {"engine": "codex", "running": True, "progress": {"percent": 40}}
        ws.script.step_info = {"index": 3, "total": 6, "name": "Viết kịch bản theo sườn", "pct": 40}
        text, pct, live = ws.script.progress_line()
        self.assertEqual((text, pct, live), ("Bước 3/6: Viết kịch bản theo sườn · 40%", 40, True))
        # chạy xong (mã 0) → tự sang bước Kiểm duyệt của đúng dự án; chưa tự duyệt
        api.running = False
        ws.script.run_finished.emit(0)
        self.assertEqual(ws.step, "review")
        self.assertIsNone(ws.auto)
        self.assertEqual(ws.project.current, "output/p/hanamedia_p.json")
        self.assertFalse(any(c[0] == "/api/skills/review-approve" for c in api.calls))

    def test_auto_run_failure_stays_on_the_run_page(self):
        ws, _api, toasts = self.workspace({"claude": True})
        ws.start_auto({"slug": "dai-bang", "topic": "x", "seconds": 60})
        ws.script.run_finished.emit(1)
        self.assertEqual(ws.step, "script")
        self.assertIsNone(ws.auto)
        self.assertTrue(toasts[-1][1])

    def test_auto_run_without_any_agent_installed_says_so_and_sends_nothing(self):
        ws, api, toasts = self.workspace({})
        ws.start_auto({"slug": "dai-bang", "topic": "x", "seconds": 60})
        self.assertFalse(any(c[0] == "/api/workflows/outline-run" for c in api.calls))
        self.assertIsNone(ws.auto)
        self.assertTrue(toasts[-1][1])

    def test_outline_step_has_one_auto_button_and_requires_a_topic(self):
        from PySide6.QtWidgets import QPlainTextEdit, QPushButton
        ws, _api, toasts = self.workspace({"claude": True})
        panel, got = ws.outline, []
        panel.info = {"allowed": ["view", "edit_outline", "run_workflow"]}
        panel.auto_requested.connect(got.append)
        panel.ui["outline"] = "dai-bang"
        body = panel.build(panel.load_data())
        panel._set_body(body)
        buttons = {b.text().strip(): b for b in body.findChildren(QPushButton)}
        self.assertIn("Chạy tự động", buttons)
        self.assertNotIn("Giao Agent viết", buttons)
        self.assertIn("Tách sườn từ kịch bản", buttons)        # mở popup tách sườn bằng Agent
        self.assertTrue(buttons["Chạy tự động"].isEnabled())
        buttons["Chạy tự động"].click()
        self.assertEqual(got, [])                          # chưa có chủ đề → không chạy
        self.assertTrue(toasts[-1][1])
        topic = next(t for t in body.findChildren(QPlainTextEdit) if "Chủ đề" in t.placeholderText())
        topic.setPlainText("Chú hổ con lạc mẹ")
        buttons["Chạy tự động"].click()
        self.assertEqual(got[0]["slug"], "dai-bang")
        self.assertEqual(got[0]["topic"], "Chú hổ con lạc mẹ")
        # đang soạn sườn mới (chưa lưu) → nút khóa
        panel.ui["outline"] = "__new"
        body2 = panel.build(panel.load_data())
        none = {b.text().strip(): b for b in body2.findChildren(QPushButton)}
        self.assertFalse(none["Chạy tự động"].isEnabled())

    def test_user_can_pick_the_agent_for_the_auto_run(self):
        from PySide6.QtWidgets import QComboBox, QPlainTextEdit, QPushButton
        ws, api, _t = self.workspace({"claude": True, "codex": True, "gemini": False})
        panel, got = ws.outline, []
        panel.info = {"allowed": ["view", "edit_outline", "run_workflow"]}
        panel.auto_requested.connect(got.append)
        panel.ui["outline"] = "dai-bang"
        body = panel.build(panel.load_data())
        panel._set_body(body)
        combo = next(c for c in body.findChildren(QComboBox) if c.findData("codex") >= 0)
        self.assertEqual([combo.itemData(i) for i in range(combo.count())], ["claude", "codex"])   # chỉ Agent đã cài
        combo.setCurrentIndex(combo.findData("codex"))
        next(t for t in body.findChildren(QPlainTextEdit) if "Chủ đề" in t.placeholderText()).setPlainText("x")
        next(b for b in body.findChildren(QPushButton) if b.text().strip() == "Chạy tự động").click()
        self.assertEqual(got[0]["engine"], "codex")
        ws.start_auto(got[0])
        run = [c for c in api.calls if c[0] == "/api/workflows/outline-run"]
        self.assertEqual(run[0][1]["engine"], "codex")            # không bị thay bằng Claude (engine đầu tiên)
        # engine chọn nhưng đã gỡ khỏi máy → quay về engine cài sẵn
        ws.auto = None
        ws.script.wf["status"] = None
        api.calls.clear()
        ws.start_auto({"slug": "dai-bang", "topic": "x", "engine": "gemini"})
        self.assertEqual([c for c in api.calls if c[0] == "/api/workflows/outline-run"][0][1]["engine"], "claude")


class VeoTransferTests(unittest.TestCase):
    """Đang ở Veo 3 mà bấm «Duyệt và chuyển…» → prompt phải vào hàng đợi Veo, không phải Muse."""

    def test_transfer_follows_the_studio_provider(self):
        from hanaqt.services import studio_transfer as st
        combo = lambda v: SimpleNamespace(currentData=lambda: v)   # noqa: E731
        studio = SimpleNamespace(provider="veo", veo={"method": "api"}, veo_model=combo("Veo 3.1 - Quality"), veo_aspect=combo("9:16"))
        target = st.studio_target(studio)
        self.assertEqual(target, {"provider": "veo", "model": "Veo 3.1 - Quality", "aspect": "9:16", "veo_method": "api"})
        r = {"prompts": ["a cat runs", "a dog jumps"], "name": "p", "folder_key": "p"}
        pkg = st.apply_target(st.package_from_read(r, "f.json", {}), target)
        calls = []
        api = SimpleNamespace(post=lambda path, body=None: calls.append((path, body)) or {"added": 2})
        res = st.transfer(api, pkg, veo_method=target["veo_method"])
        self.assertEqual(res["provider"], "veo")
        self.assertEqual([c[0] for c in calls], ["/api/veo/enqueue"])
        body = calls[0][1]
        self.assertEqual((body["model"], body["aspect"], body["provider"], body["expected_count"]), ("Veo 3.1 - Quality", "9:16", "api", 2))
        # ở Muse thì vẫn gửi sang Muse
        self.assertEqual(st.studio_target(SimpleNamespace(provider="muse"))["provider"], "muse")


if __name__ == "__main__":
    unittest.main()
