"""Rà soát tính năng Viết kịch bản, bộ điều khiển Chrome và các mô-đun nền: mỗi kiểm thử giữ một lỗi thật đã sửa.

Giao diện chạy Qt offscreen với API giả nối vào `ScriptReview` THẬT (thư mục tạm); không mở Chrome, không gọi mạng / Agent.
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from runner import agent_rules, beacon, camera_library, chrome_profile, muse_quota, playwright_driver, prompt_plugin, qc_cli
from runner.store import Store


# ---------------------------------------------------------------- Chrome / Playwright
class DriverTests(unittest.TestCase):
    def bare(self):
        driver = playwright_driver.PlaywrightChromeDriver.__new__(playwright_driver.PlaywrightChromeDriver)
        driver._lock = threading.RLock()
        driver._handle_to_page, driver._page_to_handle = {}, {}
        driver._download_tasks, driver._response_tasks = set(), set()
        driver._context = SimpleNamespace(close=mock.AsyncMock())
        driver._pw = SimpleNamespace(stop=mock.AsyncMock())
        driver._loop = playwright_driver._DriverAsyncLoop()
        driver._loop.start()
        self.addCleanup(driver._loop.stop)
        return driver

    def test_quit_closes_chrome_even_when_a_stream_never_ends(self):
        driver = self.bare()

        async def hang():
            driver._response_tasks.add(asyncio.ensure_future(asyncio.sleep(3600)))
        driver._loop.run(hang())
        context, pw = driver._context, driver._pw
        began = time.monotonic()
        driver.quit()
        self.assertLess(time.monotonic() - began, 5)
        context.close.assert_awaited_once()
        pw.stop.assert_awaited_once()

    def test_timed_out_action_is_cancelled_and_explains_itself(self):
        loop = playwright_driver._DriverAsyncLoop()
        loop.start()
        self.addCleanup(loop.stop)
        typed = []

        async def typing():
            await asyncio.sleep(.4)
            typed.append("prompt")
        with self.assertRaises(TimeoutError) as caught:
            loop.run(typing(), timeout_s=.1)
        self.assertIn("không phản hồi", str(caught.exception))
        time.sleep(.7)
        self.assertEqual(typed, [])          # trước đây vẫn gõ tiếp → prompt bị gõ hai lần

    def test_failed_start_stops_the_playwright_process(self):
        pw = SimpleNamespace(stop=mock.AsyncMock())

        async def start(driver):
            driver._pw = pw
            raise RuntimeError("Chrome không mở được")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(playwright_driver, "is_playwright_available", return_value=True), \
                mock.patch.object(playwright_driver, "ensure_playwright_driver", return_value="x"), \
                mock.patch.object(playwright_driver.PlaywrightChromeDriver, "_start_coro", start):
            with self.assertRaisesRegex(RuntimeError, "Chrome không mở được"):
                playwright_driver.PlaywrightChromeDriver(user_data_dir=tmp)
        pw.stop.assert_awaited_once()

    @unittest.skipUnless(os.name == "nt", "PowerShell")
    def test_chrome_profile_path_with_vietnamese_letters_is_read_correctly(self):
        real = subprocess.run
        path = "C:\\Users\\Nguyễn Ánh\\profiles\\a"
        literal = "+".join(f"[char]{ord(c)}" for c in f'"chrome.exe" --user-data-dir={path}')

        def fake(args, **kw):   # cùng cách gọi PowerShell, chỉ thay danh sách tiến trình bằng một dòng cố định
            head = args[-1].split("Get-CimInstance")[0]
            return real(args[:-1] + [head + "'4242'+[char]9+" + literal], **kw)
        with mock.patch.object(chrome_profile.subprocess, "run", fake):
            found = list(chrome_profile._windows_processes())
        self.assertEqual([p for p, _c in found], [4242])
        self.assertTrue(chrome_profile._matches(found[0][1], path))


# ---------------------------------------------------------------- mô-đun nền
class BeaconTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.keys = beacon.BeaconKeys(tmp.name).create()

    def line(self, machine, at, **extra):
        data = {"id": "khach", "machine": machine, "at": at, "running": 0, **extra}
        return json.dumps({"event": "message", "time": at, "message": beacon.seal(self.keys["public"], data)})

    def collect(self, lines):
        return beacon.collect(lambda *_a: (200, "\n".join(lines).encode()), self.keys)

    def test_newest_heartbeats_are_kept_when_there_are_too_many(self):
        now = int(time.time())
        lines = [self.line("M-OLD", now - 9000), self.line("M-1", now - 60), self.line("M-2", now)]
        with mock.patch.object(beacon, "MAX_COLLECT_LINES", 2):
            self.assertEqual({r["machine"] for r in self.collect(lines) if r["online"]}, {"M-1", "M-2"})
        with mock.patch.object(beacon, "MAX_COLLECT_BODY", len(lines[1]) + len(lines[2]) + 5):
            self.assertEqual({r["machine"] for r in self.collect(lines) if r["online"]}, {"M-1", "M-2"})

    def test_one_infinite_number_does_not_break_the_board(self):
        now = int(time.time())
        rows = self.collect([self.line("BAD", now, running=float("inf")), self.line("GOOD", now)])
        self.assertEqual([r["machine"] for r in rows], ["GOOD"])


class SmallModuleTests(unittest.TestCase):
    def test_scene_kind_does_not_match_inside_other_words(self):
        for text, kind in (("A misty forest at dawn", "general"), ("The elephant lifts its trunk", "general"),
                           ("A great threat in the sky", "general"), ("Sư tử đi săn", "general"),
                           ("The lion runs fast", "chase"), ("Deer eating grass", "rest"), ("Hổ đuổi nai", "chase"),
                           ("Voi ăn lá", "rest"), ("Two bears fighting", "fight"), ("Hổ rình mồi", "stalk"), ("Resting cubs", "rest")):
            with self.subTest(text=text):
                self.assertEqual(camera_library.scene_kind(text), kind)

    def test_sound_deleted_from_disk_can_be_added_again(self):
        from runner import video_tools
        from runner.production_sounds import SoundLibrary
        with tempfile.TemporaryDirectory() as tmp:
            library = SoundLibrary(Store(Path(tmp) / "s.sqlite3"), Path(tmp) / "sounds")
            probe = SimpleNamespace(stderr="Duration: 00:00:03.00\n Stream #0:0: Audio: mp3")
            with mock.patch.object(video_tools, "run", return_value=probe), mock.patch.object(video_tools, "ffmpeg", return_value="ffmpeg"):
                item, _dup = library.add(b"data", "gio.mp3")
                library.path(item["id"]).unlink()
                again, duplicate = library.add(b"data", "gio.mp3")
            self.assertTrue(duplicate)
            self.assertNotIn("filename", again)
            self.assertEqual(library.path(item["id"]).read_bytes(), b"data")

    def test_plugin_saved_by_notepad_with_bom_and_odd_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SKILL.md").write_text("---\nname: Viet prompt\n---\nNoi dung", encoding="utf-8-sig")
            (root / "plugin.json").write_text('{"name": "Plugin A"}', encoding="utf-8-sig")
            plugin = prompt_plugin.load(root)
            self.assertEqual((plugin["name"], plugin["skills"]), ("Plugin A", ["Viet prompt"]))
            self.assertNotIn("name: Viet prompt", plugin["text"])
            (root / "plugin.json").write_text("[]", encoding="utf-8")
            self.assertEqual(prompt_plugin.load(root)["name"], "Viet prompt")

    def test_skill_file_that_is_not_utf8_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill = Path(tmp) / "SKILL.md"
            skill.write_bytes("Kỹ năng".encode("utf-16"))
            before = skill.read_bytes()
            self.assertFalse(agent_rules.apply_block(skill, "prompt"))
            self.assertEqual(skill.read_bytes(), before)

    @unittest.skipUnless(os.name == "nt", "tệp .cmd")
    def test_qc_timeout_really_stops_a_cmd_shim(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            slow = Path(tmp) / "slow.py"
            slow.write_text("import time; time.sleep(20)", encoding="utf-8")
            shim = Path(tmp) / "codex.cmd"
            shim.write_text(f'@echo off\r\n"{sys.executable}" "{slow}"\r\n', encoding="utf-8")
            began = time.monotonic()
            with self.assertRaisesRegex(ValueError, "đã dừng"):
                qc_cli.run("codex", "?", tmp, ["1.jpg"], "skill", finder=lambda _n: str(shim), env=dict(os.environ), timeout=1)
            self.assertLess(time.monotonic() - began, 12)      # trước đây chờ tới khi tiến trình con tự hết (20 giây)

    def test_quota_reply_units(self):
        info = muse_quota.parse_reply("TOKEN_CON=5; MO_LAI=khong_ro.")
        self.assertEqual(info, {"tokens_left": 5})


class TrainingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "t.sqlite3"
        self.store = Store(self.path)
        for name in ("a", "b"):
            self.store.add_account(f"{name}@example.com", "", 1000)
        with self.store.connect() as db:
            db.execute("UPDATE accounts SET state='ready',health='LIVE'")
            self.ids = [r[0] for r in db.execute("SELECT id FROM accounts ORDER BY rowid")]

    def mode(self, account):
        with self.store.connect() as db:
            return db.execute("SELECT proxy_mode FROM accounts WHERE id=?", (account,)).fetchone()[0]

    def test_cancelling_training_frees_the_account_waiting_for_it(self):
        self.store.setup_rotation(True, 1, [], brief="Study the fox script.")
        self.assertEqual(self.mode(self.ids[0]), "briefing")
        self.assertEqual(self.store.training.cancel(), 1)
        # Chạy theo lượt còn bật thì bản kịch bản là bắt buộc: có lượt huấn luyện mới đang chờ, không kẹt «briefing» vô chủ
        run, account = self.store.training.claim()
        self.assertEqual((run["status"], account["proxy_mode"]), ("waiting", "briefing"))

    def test_training_that_ends_after_rotation_is_off_releases_the_account(self):
        for finish in ("cancel", "fail"):
            with self.subTest(finish):
                self.store.setup_rotation(True, 1, [], brief=f"Study {finish}.")
                self.assertEqual(self.mode(self.ids[0]), "briefing")
                self.store.setup_rotation(False, 1, [])
                if finish == "cancel":
                    self.store.training.cancel()
                else:
                    run, account = self.store.training.claim()
                    self.store.training.fail(run["id"], "mạng")
                    self.store.training.release_account(account["id"])
                self.assertEqual(self.mode(self.ids[0]), "default")   # «standby» khi đã tắt lượt = không bao giờ nhận prompt

    def test_restart_after_sending_counts_as_trained(self):
        self.store.setup_rotation(True, 1, [], brief="Study the fox script.")
        run, _account = self.store.training.claim()
        self.store.training.submitting(run["id"])
        self.store.training.recover()
        self.assertEqual(self.mode(self.ids[0]), "default")

    def test_quota_answer_does_not_count_as_learning_the_script(self):
        muse_quota.ask(self.store, [self.ids[0]])
        self.store.setup_rotation(True, 1, [], brief="Study the fox script.")
        run, _account = self.store.training.claim()
        self.assertTrue(muse_quota.is_quota_run(run["text"]))
        self.store.training.complete(run["id"], "TOKEN_CON=1")
        self.assertEqual(self.mode(self.ids[0]), "briefing")

    def test_failed_quota_question_is_not_repeated_every_minute(self):
        self.assertEqual(muse_quota.enqueue_due(self.store), 2)
        for _ in range(2):
            with self.store.connect() as db:
                db.execute("UPDATE accounts SET state='ready'")
            run, _account = self.store.training.claim()
            self.store.training.fail(run["id"], "Lỗi")
        with self.store.connect() as db:
            db.execute("UPDATE accounts SET state='ready'")
        self.assertEqual(muse_quota.enqueue_due(self.store), 0)


# ---------------------------------------------------------------- không gian Viết kịch bản
class Pump:
    """run_async giả: việc nền xếp hàng, chạy khi gọi pump() để dựng đúng thứ tự đua nhau."""

    def __init__(self):
        self.queue = []

    def __call__(self, fn, ok=None, fail=None, pool=None):
        self.queue.append((fn, ok, fail))

    def step(self):
        fn, ok, fail = self.queue.pop(0)
        try:
            result = fn()
        except Exception as error:  # noqa: BLE001
            return fail and fail(str(error))
        return ok and ok(result)

    def pump(self):
        while self.queue:
            self.step()


class Api:
    def __init__(self, home):
        from runner.skillcenter.script_review import ScriptReview
        self.review, self.home, self.calls, self.fail = ScriptReview(lambda: home), home, [], {}

    def project(self, name, prompts):
        folder = self.home / "output" / name
        folder.mkdir(parents=True)
        file = folder / f"hanamedia_{name}.json"
        file.write_text(json.dumps({"scenes": [{"scene": i + 1, "prompt": p, "act": 1} for i, p in enumerate(prompts)]}), encoding="utf-8")
        self.review.open(str(file))
        return str(file)

    def prompts(self, file):
        return [s["prompt"] for s in self.review.view(file)["scenes"]]

    def post(self, path, body=None, **_k):
        body, action = body or {}, path.rsplit("/", 1)[-1]
        self.calls.append((action, body))
        if action in self.fail:
            raise RuntimeError(self.fail[action])
        if action == "overview":
            return {"allowed": ["view", "edit_script", "edit_outline", "run_workflow"], "workflows": []}
        if action == "library":
            return {"skills": [{"id": "s1", "name": "Skill A", "version": 1, "state": "Published", "category": "prompt"}]}
        if action == "reviews":
            return {"items": [{"file": str(p), "name": p.parent.name, "state": "Reviewing", "updated": 1}
                              for p in sorted(self.home.glob("output/*/hanamedia_*.json"))]}
        if action == "review":
            return self.review.view(body["file"])
        if action == "review-save":
            return self.review.save(body["file"], body["scenes"], "t", body.get("note") or "")
        if action in ("review-revise", "review-rewrite"):
            return {"id": "0123456789ab"}
        if action == "outlines":
            return {"outlines": [{"slug": s, "name": s, "version": 1, "acts": 1} for s in ("a", "b")], "drafts": []}
        if action == "outline":
            return {"slug": body["slug"], "name": body["slug"], "version": 1, "duration": 100, "acts": [{"title": "Hồi 1", "share": 100}]}
        if action == "outline-save":
            return {"slug": body["slug"], "version": 2}
        return {}


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from hanaqt.components import skill_panel, skill_picker
        from hanaqt.pages.script import review
        from hanaqt.services.project_state import MemoryStore, ProjectState
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.api, self.pump, self.toasts = Api(Path(tmp.name)), Pump(), []
        for module in (skill_panel, skill_picker, review):
            patch = mock.patch.object(module, "run_async", self.pump)
            patch.start()
            self.addCleanup(patch.stop)
        self.win = SimpleNamespace(api=self.api, pages={}, state={}, toast=lambda m, e=False: self.toasts.append((m, e)))
        self.state = ProjectState(MemoryStore())

    def settle(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        self.pump.pump()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)      # hủy thật các khung đã deleteLater
        self.pump.pump()

    def prompts_panel(self, file):
        from hanaqt.pages.script.prompts import PromptsPanel
        panel = PromptsPanel(self.win, self.state)
        self.state.open(file)
        panel.set_project(file)
        panel.on_show()
        self.settle()
        return panel

    def review_panel(self, file):
        from hanaqt.pages.script.review import ReviewPanel
        panel = ReviewPanel(self.win)
        panel.state, panel.fixed_project = self.state, True
        if file:
            self.state.open(file)
        panel.ui["review"] = file
        panel.on_show()
        self.settle()
        return panel

    def button(self, panel, text):
        from PySide6.QtWidgets import QPushButton
        return next(b for b in panel.findChildren(QPushButton) if text in b.text())

    def editor(self, panel):
        from PySide6.QtWidgets import QPlainTextEdit
        return next(t for t in panel.findChildren(QPlainTextEdit) if t.placeholderText().startswith("Nhập nội dung prompt"))

    # ---- bước 03 ----
    def test_switching_project_while_loading_never_shows_the_old_scenes(self):
        a, b = self.api.project("a", ["A1", "A2"]), self.api.project("b", ["B1", "B2"])
        panel = self.prompts_panel(a)
        shown = []
        real = panel.build
        panel.build = lambda d: (shown.append((panel.file, [s["prompt"] for s in d["review"]["scenes"]])), real(d))[1]
        panel.render()
        fn, ok, fail = self.pump.queue.pop(0)
        old = fn()                          # dữ liệu của dự án A đã đọc xong…
        self.state.open(b)
        panel.set_project(b)                # …thì người dùng mở dự án B
        ok(old)
        self.settle()
        self.assertEqual(shown, [(b, ["B1", "B2"])])     # trước đây: cảnh của A hiện dưới dự án B, Lưu là ghi đè B

    def test_skill_picker_survives_an_empty_project(self):
        a = self.api.project("a", ["A1"])
        panel = self.prompts_panel(a)
        panel.set_project("")
        self.settle()
        panel.set_project(a)
        self.settle()
        self.assertEqual(panel.skill_picker.current_name(), "")          # trước đây: Internal C++ object already deleted
        self.assertFalse(panel.skill_picker.isHidden())

    def test_skill_choice_follows_the_project(self):
        a, b = self.api.project("a", ["A1"]), self.api.project("b", ["B1"])
        panel = self.prompts_panel(a)
        self.state.set_skill("prompt", "s1")
        panel.skill_picker.set_skill("s1")
        self.state.open(b)
        panel.set_project(b)
        self.assertEqual(panel.skill_picker.current_skill(), "")

    def test_saving_finishes_on_the_project_it_started_with(self):
        a, b = self.api.project("a", ["A1", "A2"]), self.api.project("b", ["B1", "B2"])
        panel = self.prompts_panel(a)
        self.state.lock(2, True, a)
        panel._move(self.api.review.view(a)["scenes"], 0, 1)
        self.state.open(b)
        panel.set_project(b)
        self.settle()
        self.assertEqual(self.api.prompts(a), ["A2", "A1"])
        self.assertEqual((self.state.locked(a), self.state.locked(b)), ({1}, set()))
        self.assertEqual(self.api.prompts(b), ["B1", "B2"])

    def test_ticked_scenes_follow_a_delete(self):
        a = self.api.project("a", ["A1", "A2", "A3"])
        panel = self.prompts_panel(a)
        panel.sel.add(3)
        with mock.patch("hanaqt.pages.script.prompts.confirm", return_value=True):
            panel._delete(self.api.review.view(a)["scenes"], 0)
        self.settle()
        self.assertEqual(panel.sel, {2})

    def test_edit_dialog_stays_open_until_saved(self):
        from PySide6.QtWidgets import QDialog, QPlainTextEdit
        a = self.api.project("a", ["A1"])
        panel = self.prompts_panel(a)
        seen = []

        def use(dlg):
            save = self.button(dlg, "Lưu phiên bản mới")
            next(t for t in dlg.findChildren(QPlainTextEdit)).setPlainText("Mới")
            self.api.fail["review-save"] = "Mất kết nối"
            save.click()
            self.pump.pump()
            seen.append(dlg.result())
            self.api.fail.clear()
            save.click()
            self.pump.pump()
            seen.append(dlg.result())
        with mock.patch.object(QDialog, "exec", use):
            panel._edit(self.api.review.view(a)["scenes"][0], self.api.review.view(a)["scenes"])
        self.assertEqual(seen, [0, 1])
        self.assertEqual(self.api.prompts(a), ["Mới"])

    def test_connection_error_is_shown_not_offered_as_unopened(self):
        from PySide6.QtWidgets import QLabel
        a = self.api.project("a", ["A1"])
        self.api.fail["review"] = "Không kết nối được bộ chạy"
        for panel in (self.prompts_panel(a), self.review_panel(a)):
            texts = " ".join(x.text() for x in panel.findChildren(QLabel))
            self.assertIn("Không kết nối được bộ chạy", texts)
            self.assertNotIn("chưa mở bản duyệt", texts)

    def test_rewrite_a_chapter_needs_a_chapter(self):
        from PySide6.QtWidgets import QComboBox
        panel = self.prompts_panel(self.api.project("a", ["A1", "A2"]))
        scope = next(c for c in panel.findChildren(QComboBox) if c.findData("selected") >= 0)
        scope.setCurrentIndex(scope.findData("chapter"))
        self.button(panel, "Viết lại bằng Agent").click()
        self.settle()
        self.assertNotIn("review-revise", [c[0] for c in self.api.calls])
        self.assertIn("Chọn một chương", self.toasts[-1][0])

    def test_changing_step_is_not_an_edit(self):
        self.state.open("a.json")
        token = self.state.claim()
        self.state.set_step("review")
        self.assertEqual(self.state.project()["step"], "review")
        self.assertTrue(self.state.still_current(token))    # nếu không, kết quả Agent không được hiện ra

    def test_busy_action_says_so(self):
        panel = self.prompts_panel(self.api.project("a", ["A1"]))
        panel.busy = True
        panel.run(lambda: None)
        self.assertIn("Đang xử lý", self.toasts[-1][0])

    def test_agent_task_is_followed_through_a_network_glitch(self):
        panel = self.prompts_panel(self.api.project("a", ["A1"]))
        done, answers = [], [RuntimeError("mạng"), {"state": "Running"}, {"state": "Completed"}]

        def task(_action, _body=None):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        with mock.patch.object(panel, "c", task), mock.patch("PySide6.QtCore.QTimer.singleShot", lambda _ms, fn: fn()):
            panel.poll_task("x", done.append, "Viết lại")
            self.pump.pump()
        self.assertEqual(done, [{"state": "Completed"}])

    # ---- bước 04 ----
    def test_no_project_means_no_script_is_opened(self):
        self.api.project("a", ["A1"])
        panel = self.review_panel("")
        self.assertEqual(panel.ui["review"], "")

    def test_unsaved_prompt_survives_other_scenes_and_is_saved_with_them(self):
        a = self.api.project("a", ["A1", "A2"])
        panel = self.review_panel(a)
        self.editor(panel).setPlainText("A1 sửa")
        panel.ui["scene"] = 1
        panel.render(quiet=True)
        self.settle()
        self.assertEqual(self.editor(panel).toPlainText(), "A2")
        panel.ui["scene"] = 0
        panel.load()                         # như khi rời bước rồi quay lại
        self.settle()
        self.assertEqual(self.editor(panel).toPlainText(), "A1 sửa")
        self.win.pages["studio"] = mock.MagicMock()
        panel._review_to_queue(a, False, self.api.review.view(a)["scenes"])
        self.assertIn("chưa lưu", self.toasts[-1][0])
        self.assertNotIn("review-approve", [c[0] for c in self.api.calls])
        self.button(panel, "↓ Xuống").click()
        self.settle()
        self.assertEqual(self.api.prompts(a), ["A2", "A1 sửa"])
        self.assertEqual(panel.drafts, {})

    def test_locks_follow_scenes_and_header_is_told(self):
        a = self.api.project("a", ["A1", "A2", "A3"])
        panel = self.review_panel(a)
        self.state.lock(3, True, a)
        told = []
        panel.data_changed.connect(lambda: told.append(1))
        with mock.patch("hanaqt.pages.script.review.confirm", return_value=True):
            panel._scene_save(a, self.api.review.view(a)["scenes"], 0, None, 0, "", drop=True)
        self.settle()
        self.assertEqual(self.state.locked(a), {2})
        self.assertTrue(told)

    def test_locked_scene_is_protected_from_the_agent(self):
        from PySide6.QtWidgets import QPlainTextEdit
        a = self.api.project("a", ["A1", "A2"])
        self.state.open(a)
        self.state.lock(1, True, a)
        panel = self.review_panel(a)
        started = []
        panel.task_started.connect(started.append)
        self.button(panel, "Viết lại cảnh").click()
        self.settle()
        self.assertNotIn("review-rewrite", [c[0] for c in self.api.calls])
        next(t for t in panel.findChildren(QPlainTextEdit) if "Viết gọn" in t.placeholderText()).setPlainText("Gọn lại")
        with mock.patch.object(panel, "watch_task"):
            self.button(panel, "Gửi yêu cầu sửa").click()
            self.settle()
        note = next(b["note"] for n, b in self.api.calls if n == "review-revise")
        self.assertIn("KHÓA, tuyệt đối giữ nguyên: 1.", note)
        self.assertEqual(started, ["0123456789ab"])      # đầu trang hiện «AI đang chạy» + nút Dừng

    def test_image_uploaded_after_the_panel_was_rebuilt_is_kept(self):
        a = self.api.project("a", ["A1", "A2"])
        panel = self.review_panel(a)
        picture = Path(self.api.home) / "x.png"
        picture.write_bytes(b"png")
        with mock.patch("hanaqt.pages.script.review.QFileDialog.getOpenFileName", return_value=(str(picture), "")):
            self.button(panel, "Tải ảnh từ máy").click()
        _fn, ok, _fail = self.pump.queue.pop(0)
        panel.render(quiet=True)
        self.settle()
        ok({"token": "a" * 32})                          # trước đây: RuntimeError, ảnh mất
        self.settle()
        self.button(panel, "Lưu chỉnh sửa").click()
        self.settle()
        self.assertEqual(self.api.review.view(a)["scenes"][0]["images"], ["a" * 32])

    # ---- bước 01 ----
    def test_outline_edits_survive_and_percent_or_comma_numbers_are_read(self):
        from hanaqt.pages.script.outline import OutlinePanel
        from PySide6.QtWidgets import QLineEdit
        panel = OutlinePanel(self.win)
        panel.on_show()
        self.settle()
        field = lambda text: next(w for w in panel.findChildren(QLineEdit) if w.text() == text)     # noqa: E731
        field("a").setText("Tên mới")
        field("100").setText("120,5")        # ô thời lượng (giây) đứng trước ô tỉ lệ của hồi
        field("100").setText("25%")
        panel.ui["outline"] = "b"
        panel.render()
        self.settle()
        panel.ui["outline"] = "a"
        panel.load()
        self.settle()
        self.button(panel, "Lưu phiên bản").click()
        self.settle()
        data = next(b["data"] for n, b in self.api.calls if n == "outline-save")
        self.assertEqual((data["name"], data["duration"], data["acts"][0]["share"]), ("Tên mới", 120.5, 25))
        self.assertEqual(panel._edits, {})

    # ---- thanh trên ----
    def test_late_status_of_the_previous_project_is_dropped(self):
        from hanaqt.pages.script import workspace
        shown = []
        page = SimpleNamespace(project=self.state, outline=SimpleNamespace(ui={}), stepper=mock.MagicMock(), progress=mock.MagicMock(),
                               review=SimpleNamespace(c=lambda _a, b: b["file"]), _apply_status=shown.append)
        with mock.patch.object(workspace, "run_async", self.pump):
            for file in ("a.json", "b.json"):
                self.state.open(file)
                workspace.ScriptWorkspace.refresh_status(page)
            self.pump.pump()
        self.assertEqual(shown, ["b.json"])

    def test_install_watch_survives_one_lost_answer(self):
        from PySide6.QtCore import QObject
        from hanaqt.services import install_watch
        done, parent = [], QObject()
        with mock.patch.object(install_watch, "run_async", self.pump):
            timer = install_watch.watch_install(parent, self.api, {"id": "1", "state": "running", "step": "x"}, lambda _j: None, done.append)
            with mock.patch.object(self.api, "post", side_effect=[RuntimeError("mạng"), {"job": {"state": "done"}}]):
                timer.timeout.emit()
                self.pump.pump()
                self.assertEqual(done, [])
                timer.timeout.emit()
                self.pump.pump()
        self.assertEqual(done, [{"state": "done"}])

    def test_export_marks_step_done_and_sorts_chapters(self):
        from hanaqt.pages.script.export import ExportPanel
        from hanaqt.pages.script.prompts import chapter_key
        self.assertEqual(sorted(["10", "2", "1"], key=chapter_key), ["1", "2", "10"])
        a = self.api.project("a", ["A1"])
        self.state.open(a)
        panel = ExportPanel(self.win, self.state)
        panel.set_project(a)
        target = str(Path(self.api.home) / "out.txt")
        with mock.patch("hanaqt.pages.script.export.QFileDialog.getSaveFileName", return_value=(target, "")):
            panel.save_file(self.api.review.view(a), "prompt")
        self.assertEqual(Path(target).read_text(encoding="utf-8"), "A1\n")
        self.assertTrue(self.state.project(a)["exported"])


if __name__ == "__main__":
    unittest.main()
