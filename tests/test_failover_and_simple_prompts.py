"""Regression tests for:
1. Muse automatic account failover (keep waiting on another runnable account, even if busy;
   only mark job error when no other runnable account remains).
2. Minimal per-prompt fields (ONLY prompt + reference images) across Workspace Import,
   Script Review, /api/claude/read, PromptStudio, and Duyệt kịch bản GUI.
"""
import json
import os
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

import app as app_mod
from runner import claude_bridge as bridge
from runner.engine import Engine
from runner.muse import MuseFailure
from runner.skillcenter.script_review import ReviewError, ScriptReview
from runner.store import Store

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _DummyBrowser:
    def __init__(self, handler):
        self._handler = handler
        self.driver = mock.MagicMock()
        self.driver.current_url = "https://muse.ai/chat/test"
        self.closed = False

    def set_download_directory(self, _target):
        pass

    def generate(self, prompt, job_id, submitting, automatic=True, images=(), **extra):
        return self._handler(prompt, job_id, submitting, automatic, images, extra)

    def session_ready(self):
        return True

    def close(self):
        self.closed = True


class MuseFailoverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / "studio.sqlite3")
        self.out = self.root / "videos"
        self.out.mkdir()
        self.store.save_setting("output_folder", str(self.out))
        self.store.add_account("a@tuan89.site", "", 10)
        self.store.add_account("b@tuan89.site", "", 10)
        accs = self.store.snapshot()["accounts"]
        self.a, self.b = accs[0]["id"], accs[1]["id"]
        self.engine = Engine(self.store, self.root)

    def tearDown(self):
        self.engine.shutdown()
        self.tmp.cleanup()

    def _job(self, job_id):
        return next(j for j in self.store.snapshot()["jobs"] if j["id"] == job_id)

    def _account(self, account_id):
        return next(a for a in self.store.snapshot()["accounts"] if a["id"] == account_id)

    def test_failover_to_busy_account_waits_and_never_steals_back(self):
        # Job 1 runs on account A, Job 2 runs on account B (making B busy!)
        self.store.enqueue(["Prompt 1", "Prompt 2"], 1, uuid.uuid4().hex)
        job1, acc1 = self.store.claim(2)
        job2, acc2 = self.store.claim(2)
        self.assertNotEqual(acc1["id"], acc2["id"])
        self.assertEqual(self._account(acc2["id"])["state"], "busy")

        # Account 1 fails to create video on Muse -> MUST NOT mark error; must queue on busy Account 2!
        failing_browser = _DummyBrowser(lambda *a, **kw: (_ for _ in ()).throw(MuseFailure("Muse không tạo được video.")))
        with mock.patch.object(self.engine, "session", return_value=failing_browser), \
             mock.patch.object(self.engine, "alive", return_value=True):
            self.engine.work(job1, acc1, True, self.out, True)

        j1_after = self._job(job1["id"])
        self.assertEqual(j1_after["status"], "waiting")
        self.assertEqual(j1_after["error"], "")
        self.assertEqual(j1_after["assigned_account_id"], acc2["id"])
        self.assertIn("Đổi sang tài khoản khác", j1_after["phase"])
        self.assertEqual(self._account(acc1["id"])["budget"], 10)  # credit refunded

        # Account 1 is now ready/idle while Account 2 is still busy -> claim() MUST NOT steal job1 back to Account 1!
        self.assertEqual(self._account(acc1["id"])["state"], "ready")
        self.assertIsNone(self.store.claim(2))
        self.assertEqual(self._job(job1["id"])["assigned_account_id"], acc2["id"])

        # Once Account 2 finishes job2, Account 2 claims job1 and succeeds!
        self.store.finish(job2["id"], output=str(self.out / "v2.mp4"))
        claimed, runner_acc = self.store.claim(2)
        self.assertEqual(claimed["id"], job1["id"])
        self.assertEqual(runner_acc["id"], acc2["id"])

    def test_marks_error_only_when_no_runnable_account_remains(self):
        self.store.enqueue(["Only prompt"], 1, uuid.uuid4().hex)
        # First attempt on Account A fails -> fails over to Account B
        job, acc1 = self.store.claim(2)
        other = self.b if acc1["id"] == self.a else self.a

        def fail_muse(*_args, **_kwargs):
            raise MuseFailure("Muse lỗi tạo video.")

        browser = _DummyBrowser(fail_muse)
        with mock.patch.object(self.engine, "session", return_value=browser), \
             mock.patch.object(self.engine, "alive", return_value=True):
            self.engine.work(job, acc1, True, self.out, True)

        j_mid = self._job(job["id"])
        self.assertEqual(j_mid["status"], "waiting")
        self.assertEqual(j_mid["assigned_account_id"], other)

        # Second attempt on Account B ALSO fails -> NO runnable account left -> NOW marked error!
        job_b, acc2 = self.store.claim(2)
        self.assertEqual(acc2["id"], other)
        with mock.patch.object(self.engine, "session", return_value=browser), \
             mock.patch.object(self.engine, "alive", return_value=True):
            self.engine.work(job_b, acc2, True, self.out, True)

        j_final = self._job(job["id"])
        self.assertEqual(j_final["status"], "error")
        self.assertIn("Muse lỗi tạo video", j_final["error"])

        # Manual retry resets failed_accounts so accounts can try again
        self.store.retry(job["id"])
        j_retry = self._job(job["id"])
        self.assertEqual(j_retry["status"], "waiting")
        self.assertIsNotNone(j_retry["assigned_account_id"])

    def test_marks_error_immediately_when_other_account_not_runnable(self):
        self.store.set_account(self.b, "attention", "Chưa đăng nhập")
        self.store.enqueue(["Single runnable account"], 1, uuid.uuid4().hex)
        job, acc = self.store.claim(2)
        self.assertEqual(acc["id"], self.a)

        browser = _DummyBrowser(lambda *a, **kw: (_ for _ in ()).throw(MuseFailure("Muse không tạo được video.")))
        with mock.patch.object(self.engine, "session", return_value=browser), \
             mock.patch.object(self.engine, "alive", return_value=True):
            self.engine.work(job, acc, True, self.out, True)

        self.assertEqual(self._job(job["id"])["status"], "error")

    def test_server_error_prefers_other_account_over_retrying_same_account(self):
        self.store.enqueue(["Server glitch prompt"], 1, uuid.uuid4().hex)
        job, acc1 = self.store.claim(2)
        other = self.b if acc1["id"] == self.a else self.a

        browser = _DummyBrowser(lambda *a, **kw: (_ for _ in ()).throw(
            MuseFailure("An unexpected error occurred.", kind="server")))
        with mock.patch.object(self.engine, "session", return_value=browser), \
             mock.patch.object(self.engine, "alive", return_value=True):
            self.engine.work(job, acc1, True, self.out, True)

        j = self._job(job["id"])
        self.assertEqual(j["status"], "waiting")
        self.assertEqual(j["assigned_account_id"], other)


class SimplePromptWorkspaceAndReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "HanaMedia"
        self.out = self.home / "output" / "demo"
        self.out.mkdir(parents=True)
        self.review = ScriptReview(lambda: self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def test_minimal_prompt_only_json_approves_without_duration_or_extra_fields(self):
        # Missing duration, title, camera, description, dialogue, act, characters — ONLY prompt!
        file = self.out / "hanamedia_demo.json"
        file.write_text(json.dumps({
            "scenes": [
                {"prompt": "A cinematic wide shot of a snow leopard on a misty ridge."},
                {"prompt": "Close-up of the snow leopard leaping across rocks.", "images": ["anh-tham-chieu/ref1.png"]},
            ]
        }), encoding="utf-8")

        view = self.review.open(file, "content")
        self.assertEqual(view["blocking"], 0)
        self.assertEqual(len(view["scenes"]), 2)
        self.assertEqual(view["scenes"][1]["images"], ["anh-tham-chieu/ref1.png"])

        approved = self.review.approve(file, "content")
        self.assertEqual(approved["state"], "Approved")
        imported = self.review.import_data(file)
        self.assertEqual(len(imported["scenes"]), 2)
        self.assertEqual(imported["scenes"][0]["prompt"], "A cinematic wide shot of a snow leopard on a misty ridge.")
        self.assertEqual(imported["scenes"][1]["images"], ["anh-tham-chieu/ref1.png"])

    def test_duplicate_project_copies_latest_version_as_unapproved_review(self):
        file = self.out / "hanamedia_demo.json"
        file.write_text(json.dumps({"scenes": [{"prompt": "Scene one prompt."}, {"prompt": "Scene two prompt."}]}), encoding="utf-8")
        self.review.open(file, "content")
        self.review.approve(file, "content")
        copy = self.review.duplicate(file, "demo copy", "content")
        target = self.out.parent / "demo_copy" / "hanamedia_demo_copy.json"
        self.assertTrue(target.is_file())
        self.assertEqual(copy["state"], "Reviewing")  # bản nhân đôi chưa duyệt
        self.assertEqual(len(copy["scenes"]), 2)
        with self.assertRaises(ReviewError):
            self.review.duplicate(file, "demo copy", "content")  # trùng tên
        with self.assertRaises(ReviewError):
            self.review.duplicate(file, "///", "content")  # tên không hợp lệ

    def test_missing_prompt_still_blocks_without_mentioning_duration(self):
        file = self.out / "hanamedia_demo.json"
        file.write_text(json.dumps({"scenes": [{"prompt": ""}]}), encoding="utf-8")
        self.review.open(file, "content")
        with self.assertRaises(ReviewError) as ctx:
            self.review.approve(file, "content")
        self.assertIn("thiếu prompt", str(ctx.exception).lower())
        self.assertNotIn("số giây", str(ctx.exception).lower())

    def test_parse_accepts_prompts_key_and_top_level_list_and_image_aliases(self):
        f1 = self.out / "hanamedia_p1.json"
        f1.write_text(json.dumps({
            "prompts": [
                "First plain string prompt.",
                {"prompt": "Second prompt with ref", "reference_images": ["ref_a.png", "ref_b.jpg"]},
            ]
        }), encoding="utf-8")
        parsed1 = bridge.parse(f1)
        self.assertEqual([s["prompt"] for s in parsed1["scenes"]],
                         ["First plain string prompt.", "Second prompt with ref"])
        self.assertEqual(parsed1["scenes"][1]["images"], ["ref_a.png", "ref_b.jpg"])

        f2 = self.out / "hanamedia_p2.json"
        f2.write_text(json.dumps([
            {"prompt": "List item prompt", "image": "hero.png"},
        ]), encoding="utf-8")
        parsed2 = bridge.parse(f2)
        self.assertEqual(parsed2["scenes"][0]["prompt"], "List item prompt")
        self.assertEqual(parsed2["scenes"][0]["images"], ["hero.png"])

    def test_api_claude_read_imports_per_prompt_images_and_blocks_traversal(self):
        ref_dir = self.out / "anh-tham-chieu"
        ref_dir.mkdir(parents=True)
        (ref_dir / "cat.png").write_bytes(PNG)
        outside = self.root / "secret.png"
        outside.write_bytes(PNG)

        file = self.out / "hanamedia_demo.json"
        file.write_text(json.dumps({
            "prompts": [
                {"prompt": "Cat walking in garden.", "images": ["anh-tham-chieu/cat.png", "../../secret.png"]},
                {"prompt": "Cat sleeping on sofa."},
            ]
        }), encoding="utf-8")

        import http.client
        store = Store(self.root / "studio.sqlite3")
        store.save_setting("claude_folder", str(self.home))
        engine = mock.MagicMock()
        engine.data = self.root
        server = app_mod.AppServer(0, store, engine)
        # Bắt buộc duyệt mặc định (Chưa duyệt → duyệt trong Trang Duyệt Kịch Bản trước khi /api/claude/read)
        server.skills.review.open(str(file), "tester")
        server.skills.review.approve(str(file), "tester")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            conn.request("POST", "/api/claude/read", body=json.dumps({"path": str(file)}), headers={
                "Content-Type": "application/json",
                "Origin": server.origin,
                "X-Runner-Key": server.secret,
            })
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            conn.close()
            self.assertEqual(resp.status, 200, data)
            self.assertEqual(data["prompts"], ["Cat walking in garden.", "Cat sleeping on sofa."])
            self.assertEqual(len(data["images"]), 2)
            # Only the valid inside-workspace image is imported; traversal "../../secret.png" is rejected
            self.assertEqual(len(data["images"][0]), 1)
            self.assertRegex(data["images"][0][0], r"^[a-f0-9]{32}$")
            self.assertIsNotNone(store.image_file(data["images"][0][0]))
            self.assertEqual(data["images"][1], [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_end_to_end_review_edit_approve_to_studio_queue_without_extra_fields(self):
        """Duyệt kịch bản -> chỉnh sửa -> duyệt -> /api/claude/read -> /api/jobs -> claim chạy ngay, kể cả sửa lại lần 2."""
        import http.client
        from runner.skillcenter.outlines import check_script, clean

        ref_dir = self.out / "anh-tham-chieu"
        ref_dir.mkdir(parents=True)
        (ref_dir / "hero.png").write_bytes(PNG)
        file = self.out / "hanamedia_demo.json"
        # Chỉ có prompt + ảnh tham chiếu (thiếu sạch duration, title, camera, description, dialogue, act, characters)
        file.write_text(json.dumps({
            "acts": [{"scenes": [
                {"description": "A fox leaping over snow."},
                {"prompt": ["Fox lands softly.", "Looks at camera."], "images": ["anh-tham-chieu/hero.png"]},
            ]}]
        }), encoding="utf-8")

        # Outlines check_script cũng không báo lỗi thiếu số giây
        outline, _ = clean({"name": "Test", "acts": [{"title": "Hồi 1", "share": 100}]})
        rep = check_script(outline, {"scenes": [{"scene": 1, "act": 1, "prompt": "Fox running."}]})
        self.assertTrue(rep["ok"], rep)

        store = Store(self.root / "studio.sqlite3")
        store.save_setting("claude_folder", str(self.home))
        store.add_account("a@tuan89.site", "", 10)
        engine = mock.MagicMock()
        engine.data = self.root
        server = app_mod.AppServer(0, store, engine)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with mock.patch.object(app_mod.Handler, "skill_role", lambda _h: "content"):
                def post(path, payload):
                    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                    conn.request("POST", path, body=json.dumps(payload), headers={
                        "Content-Type": "application/json",
                        "Origin": server.origin,
                        "X-Runner-Key": server.secret,
                    })
                    resp = conn.getresponse()
                    data = json.loads(resp.read().decode("utf-8"))
                    conn.close()
                    return resp.status, data

                # 1. Mở duyệt, duyệt ngay mà không bị báo thiếu trường
                st, view = post("/api/skills/review-open", {"file": str(file)})
                self.assertEqual(st, 200, view)
                self.assertEqual(view["blocking"], 0)
                st, app_res = post("/api/skills/review-approve", {"file": str(file)})
                self.assertEqual(st, 200, app_res)

                # 2. Đọc & đẩy thẳng vào Hàng đợi Studio
                st, read1 = post("/api/claude/read", {"path": str(file)})
                self.assertEqual(st, 200, read1)
                self.assertEqual(len(read1["prompts"]), 2)
                self.assertEqual(len(read1["images"][1]), 1)
                st, enq1 = post("/api/jobs", {
                    "prompts": read1["prompts"], "cost": 1, "mode": "text", "batch": read1["batch"],
                    "images": read1["images"], "options": {"folder": read1["name"]},
                })
                self.assertEqual(st, 200, enq1)

                # 3. Sửa prompt trong Duyệt kịch bản, duyệt lại và đẩy tiếp vào Hàng đợi (không bị trùng batch_id cũ!)
                st, saved = post("/api/skills/review-save", {
                    "file": str(file),
                    "scenes": [{"scene": 1, "prompt": "Edited fox prompt.", "images": read1["images"][1]}],
                })
                self.assertEqual(st, 200, saved)
                st, app2 = post("/api/skills/review-approve", {"file": str(file)})
                self.assertEqual(st, 200, app2)
                st, read2 = post("/api/claude/read", {"path": str(file)})
                self.assertEqual(st, 200, read2)
                self.assertNotEqual(read2["batch"], read1["batch"])
                st, enq2 = post("/api/jobs", {
                    "prompts": read2["prompts"], "cost": 1, "mode": "text", "batch": read2["batch"],
                    "images": read2["images"], "options": {"folder": read2["name"]},
                })
                self.assertEqual(st, 200, enq2)

                # 4. Hàng đợi nhận việc chạy được ngay (không bị chặn vì thiếu trường hay thiếu ảnh)
                claimed = store.claim(1)
                self.assertIsNotNone(claimed)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class SimplePromptGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication
        except Exception as exc:
            raise unittest.SkipTest(f"PySide6 unavailable: {exc}") from exc
        cls.app = QApplication.instance() or QApplication([])

    def test_prompt_studio_only_has_prompt_and_reference_images(self):
        from hanaqt.pages.studio import PromptStudio

        posted = []
        fake_page = mock.MagicMock()
        fake_page.api = mock.MagicMock()
        fake_page.provider = "muse"
        fake_page.state = {"accounts": [], "engine": {"enabled": False}}
        fake_page._jobs.return_value = []
        fake_page.post.side_effect = lambda path, body, **kw: posted.append((path, body))

        studio = PromptStudio(fake_page)
        self.assertTrue(hasattr(studio, "prompt"))
        self.assertTrue(hasattr(studio, "ref_grid"))
        for removed in ("camera", "setting", "action", "duration", "aspect", "resolution", "account"):
            self.assertFalse(hasattr(studio, removed), f"PromptStudio should not have extra field '{removed}'")

        tok = "a" * 32
        studio.load({"id": "b" * 32, "prompt": "Tiger in mist", "status": "waiting", "images": [tok], "cost": 1.0, "ordinal": 0})
        studio.prompt.setPlainText("Updated tiger prompt")
        studio.save()
        self.assertEqual(len(posted), 1)
        path, body = posted[0]
        self.assertEqual(path, "/api/jobs/update")
        self.assertEqual(body["prompt"], "Updated tiger prompt")
        self.assertEqual(body["images"], [tok])
        self.assertNotIn("details", body)
        self.assertNotIn("video", body)

    def test_script_review_gui_shows_only_prompt_and_reference_images(self):
        from PySide6.QtWidgets import QDoubleSpinBox, QLabel, QPlainTextEdit
        from hanaqt.pages.script.review import ReviewPanel

        fake_win = mock.MagicMock()
        fake_win.api = mock.MagicMock()
        fake_win.state = {"license": {"role": "super_admin", "permissions": ["edit_script", "run_workflow"]}}
        page = ReviewPanel(fake_win)
        page.info = {"allowed": ["edit_script", "run_workflow"]}
        page.ui["review"] = "/tmp/demo/hanamedia_demo.json"
        page.ui["scene"] = 0

        review_payload = {
            "list": {"items": [{"name": "demo", "file": "/tmp/demo/hanamedia_demo.json", "state": "Reviewing", "updated": 1}]},
            "review": {
                "file": "/tmp/demo/hanamedia_demo.json",
                "name": "demo",
                "state": "Reviewing",
                "version": 0,
                "approved": None,
                "versions": [{"v": 0, "at": 1, "by": "Agent", "note": "Bản Agent viết"}],
                "scenes": [
                    {"scene": 1, "prompt": "Wide shot of eagle soaring.", "images": ["anh-tham-chieu/eagle.png"],
                     "problems": {"blocking": [], "warnings": []}},
                ],
                "blocking": 0,
                "warnings": 0,
            },
            "missing": False,
        }
        widget = page.build(review_payload)
        # No QDoubleSpinBox (duration) in the per-scene editor
        self.assertEqual(widget.findChildren(QDoubleSpinBox), [])
        # Prompt editor is directly present with the prompt text
        editors = widget.findChildren(QPlainTextEdit)
        self.assertTrue(any(ed.toPlainText() == "Wide shot of eagle soaring." for ed in editors))
        # Old extra field labels are gone; Prompt & Ảnh tham chiếu labels are present
        labels = [lb.text() for lb in widget.findChildren(QLabel)]
        self.assertTrue(any("Ảnh tham chiếu" in t for t in labels))
        for removed_label in ("Tiêu đề", "Thời lượng", "Máy quay", "Nội dung cảnh", "Lời thoại"):
            self.assertFalse(any(removed_label == t.strip() for t in labels), f"Found removed label: {removed_label}")


if __name__ == "__main__":
    unittest.main()
