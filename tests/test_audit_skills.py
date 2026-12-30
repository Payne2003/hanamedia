"""Rà soát: tạo video bằng API, AI Skill Center, Không gian Agent, workflow. Mọi lời gọi mạng đều giả."""
import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from runner import grok_api, kvapi, muse_api, sangtao_api
from runner.engine import Engine
from runner.skillcenter.engine_runner import EngineRunner
from runner.skillcenter.outlines import Outlines, clean
from runner.skillcenter.v3.github_updater import GitHubSkillUpdater
from runner.store import Store
from runner.workflows import Workflows, kill_tree
from tests.test_references import png

KEY = "KEY-1234567890abcdef"


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class CutResponse(Response):
    def read(self, *args):
        raise http.client.IncompleteRead(b"x")


class Opener:
    """Trả lời lần lượt; câu cuối lặp lại mãi."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def __call__(self, req, timeout=None):
        self.calls += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if callable(answer):
            answer = answer()
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, Response):
            return answer
        return Response(answer if isinstance(answer, bytes) else json.dumps(answer).encode())


def http_error(status, text="busy"):
    return lambda: urllib.error.HTTPError("u", status, "x", {}, io.BytesIO(json.dumps({"error": {"message": text}}).encode()))


def no_sleep(_seconds):
    pass


class ApiAfterSubmitTests(unittest.TestCase):
    MODULES = (muse_api, kvapi, grok_api, sangtao_api)

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_errors_after_the_job_was_accepted_are_never_unsent(self):
        for module in self.MODULES:
            for status in (401, 429, 503):
                with self.subTest(module=module.__name__, status=status):
                    with self.assertRaises(muse_api.MuseAPIError) as caught:
                        module.wait_video(KEY, "v1", opener=Opener(http_error(status)), sleep=no_sleep, timeout=-1)
                    self.assertFalse(caught.exception.unsent)
                    with mock.patch.object(muse_api, "RETRY_WAITS", ()), self.assertRaises(muse_api.MuseAPIError) as caught:
                        module.download_video(KEY, "v1", self.dir / "v.mp4", opener=Opener(http_error(status)))
                    self.assertFalse(caught.exception.unsent)

    def test_polling_survives_a_long_network_cut(self):
        for module in (muse_api, kvapi, grok_api):
            with self.subTest(module=module.__name__):
                class Restored(Exception):
                    pass

                opener = Opener(*[urllib.error.URLError("mất mạng")] * 20, Restored())
                with self.assertRaises(Restored):  # vẫn còn hỏi ở lần 21, không bỏ cuộc sau 8 lần
                    module.wait_video(KEY, "v1", opener=opener, sleep=no_sleep)
                self.assertEqual(opener.calls, 21)

    def test_download_is_retried_when_the_file_is_cut(self):
        opener = Opener(CutResponse(), http_error(503), b"V" * 4096)
        with mock.patch.object(muse_api, "RETRY_WAITS", (0, 0, 0)):
            out = muse_api.download_video(KEY, "v1", self.dir / "v.mp4", opener=opener)
        self.assertEqual((opener.calls, out.stat().st_size), (3, 4096))

    def test_gateway_error_is_not_read_as_out_of_credit(self):
        for module, text in ((grok_api, "upstream exhausted"), (sangtao_api, "load balancer error")):
            with self.subTest(module=module.__name__), self.assertRaises(muse_api.MuseAPIError) as caught:
                module.create_video(KEY, "x", [], opener=Opener(http_error(502, text)))
            self.assertEqual((caught.exception.kind, caught.exception.unsent), ("server", False))

    def test_sangtao_image_upload_failure_means_no_order_was_placed(self):
        image = self.dir / "a.png"
        image.write_bytes(png())
        model = next(m for m in sangtao_api.VIDEO_MODELS if sangtao_api.is_muse(m))
        with self.assertRaises(muse_api.MuseAPIError) as caught:
            sangtao_api.create_video(KEY, "x", [image], opener=Opener(urllib.error.URLError("mất mạng")), model=model)
        self.assertTrue(caught.exception.unsent)

    def test_engine_does_not_order_again_when_polling_is_rate_limited(self):
        store = Store(self.dir / "queue.db")
        store.save_setting("muse_api_provider", "meta")
        store.enqueue(["Leopard walks."], 1, "a" * 32)
        engine = Engine(store, self.dir / "engine-data")
        engine.muse_key = lambda: KEY
        limited = muse_api.submitted(mock.Mock(side_effect=muse_api.MuseAPIError("429", "quota", unsent=True), __name__="w"))
        try:
            with mock.patch.object(muse_api, "create_video", return_value={"id": "video_1"}), \
                    mock.patch.object(muse_api, "wait_video", limited):
                engine.work_api(store.claim_api(1), str(self.dir))
            with store.connect() as db:
                job = dict(db.execute("SELECT * FROM jobs").fetchone())
            self.assertEqual((job["status"], job["submitted"], job["source_url"]), ("error", 1, "muse-api:video_1"))
        finally:
            engine.shutdown()


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name) / "HanaMedia"
        self.addCleanup(self.temp.cleanup)

    def test_malformed_ai_outline_does_not_break_the_list(self):
        good = {"name": "x", "acts": [{"title": "a"}]}
        self.assertEqual(clean(dict(good, characters={"hero": "brave"}))[0]["characters"], [])
        self.assertEqual(clean({"name": "x", "acts": [{"title": "a", "events": {"1": "b"}}]})[0]["acts"][0]["events"], [])
        drafts = self.home / "outlines" / "_drafts"
        drafts.mkdir(parents=True)
        (drafts / "aaaaaaaaaaaa.json").write_text(json.dumps(dict(good, characters={"hero": "brave"})), encoding="utf-8")
        (drafts / "bbbbbbbbbbbb.json").write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(len(Outlines(lambda: self.home).drafts()), 2)

    def test_task_left_running_by_a_closed_app_is_reported_failed(self):
        runner = EngineRunner(lambda: self.home)
        folder = runner.root / "aaaaaaaaaaaa"
        folder.mkdir(parents=True)
        info = {"id": "aaaaaaaaaaaa", "state": "Running", "started": time.time() - 3600}
        (folder / "task.json").write_text(json.dumps(info), encoding="utf-8")
        self.assertEqual(runner.list()[0]["state"], "Failed")
        self.assertIn("gián đoạn", runner.get("aaaaaaaaaaaa")["error"])

    def test_new_run_clears_progress_of_the_previous_run(self):
        with mock.patch("pathlib.Path.home", return_value=Path(self.temp.name)):
            flows = Workflows(lambda: self.home)
            slug = flows.list()[0]["slug"]
            status = self.home / "output" / "_status" / f"{slug}.json"
            status.parent.mkdir(parents=True, exist_ok=True)
            status.write_text('{"percent": 100}', encoding="utf-8")
            with mock.patch("runner.agent_cli.find", return_value="fake"), \
                    mock.patch("runner.workflows.subprocess.Popen", side_effect=OSError("không chạy")):
                with self.assertRaises(Exception):
                    flows.run(slug, "claude")
        self.assertFalse(status.exists())

    @unittest.skipUnless(os.name == "nt", "shim .cmd chỉ có trên Windows")
    def test_stop_ends_the_program_behind_a_cmd_shim(self):
        base = Path(self.temp.name)
        beat, child = base / "beat.txt", base / "child.py"
        child.write_text("import sys, time\nend = time.time() + 30\nwhile time.time() < end:\n"
                         "    open(sys.argv[1], 'a').write('x')\n    time.sleep(.05)\n", encoding="utf-8")
        shim = base / "fake.cmd"
        shim.write_text(f'@echo off\r\n"{sys.executable}" "{child}" "{beat}"\r\n', encoding="utf-8")
        process = subprocess.Popen([str(shim)], creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            for _ in range(200):
                if beat.exists():
                    break
                time.sleep(.05)
            self.assertTrue(beat.exists())
        finally:
            kill_tree(process)
        process.wait(10)
        time.sleep(.3)
        size = beat.stat().st_size
        time.sleep(.5)
        self.assertEqual(beat.stat().st_size, size)

    def test_github_check_stops_after_network_loss_and_keeps_last_checked(self):
        fetch = mock.Mock(side_effect=urllib.error.URLError("mất mạng"))
        updater = GitHubSkillUpdater(SimpleNamespace(root=self.home / "v3"), fetch)
        result = updater.check_updates(live=True)
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(all(s["check_error"] and not s["last_checked"] for s in result["sources"]))
        from hanaqt.pages.skills import github_check_text
        self.assertIn("Đã kiểm tra 0 nguồn", github_check_text(result))
        self.assertIn(f"{result['checked']} nguồn chưa kiểm tra được", github_check_text(result))


class FakeApi:
    ready = True
    origin = "http://127.0.0.1:0"

    def __init__(self):
        self.posts = []

    def get(self, *_a, **_k):
        return {}

    def get_bytes(self, *_a, **_k):
        return b""

    def post(self, path, body=None, **_k):
        self.posts.append((path, body))
        return {}


class FakeWindow:
    def __init__(self):
        self.api, self.toasts = FakeApi(), []

    def toast(self, text, error=False):
        self.toasts.append(text)

    def __getattr__(self, _name):
        return lambda *a, **k: None


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def agents(self):
        from hanaqt.pages.agents import AgentsPage
        page = AgentsPage(FakeWindow())
        page.calls = []
        page._async = lambda fn, ok, fail=None, *a, **k: page.calls.append((fn, ok, fail))
        page._polling_agents = page._polling_claude = False
        return page

    def test_notice_beeps_once_even_when_the_page_is_hidden(self):
        page = self.agents()
        notice = {"id": "n1", "name": "video.mp4"}
        with mock.patch("hanaqt.pages.agents.QApplication.beep") as beep:
            page.show_notice([notice])
            page.show_notice([notice])
        self.assertEqual(beep.call_count, 1)

    def test_late_workflow_reply_does_not_replace_the_new_status(self):
        page = self.agents()
        page.wf["status"] = {"running": False}
        page.poll_workflow()
        reply = page.calls[-1][1]
        page.wf["status"] = {"running": True, "engine": "gemini"}  # người dùng vừa bấm Chạy
        reply({"status": {"running": False}})
        self.assertTrue(page.wf["status"]["running"])

    def test_board_reply_for_another_workflow_is_asked_again(self):
        page = self.agents()
        page.wf.update(slug="a", owner=False)
        page.poll_agents(True)
        reply = page.calls[-1][1]
        page.wf["slug"] = "b"
        count = len(page.calls)
        reply({"board": [{"slot": "of-a"}]})
        self.assertEqual(page.board, [])
        self.assertEqual(len(page.calls), count + 1)

    def test_failed_auto_import_waits_before_trying_again(self):
        page = self.agents()
        page.render_claude = page._check_prepare_done = lambda *_a: None
        page.claude_import = mock.Mock()
        item = {"path": "x.json", "signature": "s1", "updated": 1}
        reply = {"auto": True, "results": [item]}
        for expected, retry in ((1, None), (1, time.time() + 300), (2, time.time() - 1)):
            if retry is not None:
                page.auto_retry["s1"] = retry
            page._polling_claude = False
            page.poll_claude(True)
            page.calls[-1][1](reply)
            self.assertEqual(page.claude_import.call_count, expected)

    def skills(self):
        from hanaqt.pages.skills import SkillsPage
        page = SkillsPage(FakeWindow())
        page.sent = []
        page.c = lambda action, body=None, **k: page.sent.append((action, body)) or {}
        page.run = lambda fn, *a, **k: fn()
        return page

    def candidate(self, page):
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        page.data = {"role": "super_admin", "permissions": ["view", "edit", "test", "approve", "publish"]}
        page.can = lambda *_a: True
        self.holder = QWidget()
        page.candidate_view(QVBoxLayout(self.holder), {"id": "abc123def456", "skill_id": "w/s", "state": "Draft",
                                                       "skill_md": "# Cũ", "manifest": {"name": "s"}})
        return page.f["candidate_editor"], page.f["candidate_file"]

    def press(self, text):
        from PySide6.QtWidgets import QPushButton
        next(b for b in self.holder.findChildren(QPushButton) if text in b.text()).click()

    def test_draft_save_keeps_edits_of_the_file_that_is_not_shown(self):
        page = self.skills()
        editor, files = self.candidate(page)
        editor.setPlainText("# Mới")
        files.changed.emit("skill.json")
        self.press("Lưu bản nháp")
        self.assertEqual(page.sent, [("candidate-save", {"id": "abc123def456", "file": "SKILL.md", "text": "# Mới"})])

    def test_testing_a_draft_saves_unsaved_text_first(self):
        page = self.skills()
        editor, _files = self.candidate(page)
        editor.setPlainText("# Mới")
        self.press("Kiểm thử")
        self.assertEqual([a for a, _b in page.sent], ["candidate-save", "candidate-test"])

    def test_opening_another_skill_leaves_the_old_draft(self):
        page = self.skills()
        page.ui.update(skill="w/a", candidate="abc123def456")
        with mock.patch("hanaqt.pages.skills.QDialog.exec", return_value=0), \
                mock.patch.object(page, "render", lambda *a, **k: None):
            page.open_detail("w/b")
        self.assertEqual((page.ui["skill"], page.ui["candidate"]), ("w/b", ""))

    def test_rollback_question_is_the_body_and_not_the_title(self):
        page = self.skills()
        page._v3_selected_skill = lambda *_a: {"skill_id": "w/s"}
        with mock.patch("hanaqt.pages.skills.confirm", return_value=False) as ask:
            page._v3_rollback_selected(None, [])
        self.assertIn("w/s", ask.call_args.args[1])
        self.assertEqual(page.sent, [])

    def test_running_with_gemini_is_named_gemini(self):
        page = self.agents()
        page.wf["status"] = {"running": True, "engine": "gemini", "mode": "run", "started": time.time()}
        page.render_wf_status()
        self.assertIn("Gemini CLI", page.wf_run_info.text())

    def test_github_button_really_asks_github_and_table_shows_commit(self):
        from PySide6.QtWidgets import QPushButton, QTableWidget
        page = self.skills()
        page.can = lambda *_a: True
        page._sink = []
        view = page.build_v3({"skills": [], "sources": [{"repo": "a/b", "commit_sha": "0123456789abcdef"}]})
        cells = [t.item(r, c).text() for t in view.findChildren(QTableWidget) for r in range(t.rowCount())
                 for c in range(t.columnCount()) if t.item(r, c)]
        self.assertIn("0123456789", cells)
        buttons = view.findChildren(QPushButton) + [b for b in page._sink if isinstance(b, QPushButton)]
        next(b for b in buttons if "CHECK GITHUB" in b.text()).click()
        self.assertEqual(page.api.posts[-1], ("/api/skills/v3-github-check", {"live": True}))

    def test_auto_refresh_only_touches_the_logs(self):
        from PySide6.QtWidgets import QWidget
        page = self.skills()
        page.section, page.logs_holder = "settings", QWidget()
        page.open_groups = {"F"}
        page._embed, page._fill_group = mock.Mock(), mock.Mock()
        page.visible_now = True
        page._auto()
        page._embed.assert_called_once_with("logs", page.logs_holder, quiet=True)
        page._fill_group.assert_not_called()


if __name__ == "__main__":
    unittest.main()
