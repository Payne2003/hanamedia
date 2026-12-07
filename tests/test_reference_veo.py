"""Reference Studio tạo ảnh bằng Veo 3 (Google API / Google Flow): không gọi Google thật, không tốn tín dụng."""
import base64
import io
import json
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from runner import reference_veo
from runner.engine import Engine
from tests.test_references import Base, png


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.requests = reply, error, []

    def open(self, req, timeout=0):
        self.requests.append((req.full_url, json.loads(req.data), dict(req.header_items())))
        if self.error:
            raise self.error
        return FakeResponse(json.dumps(self.reply).encode())


class GoogleApiImageTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = Path(tempfile.mkdtemp())
        self.master = self.dir / "master.png"
        self.master.write_bytes(png())

    def test_sends_prompt_master_images_and_aspect_and_returns_image(self):
        image = png(300, 200)
        opener = FakeOpener({"candidates": [{"content": {"parts": [{"text": "ok"}, {"inlineData": {
            "mimeType": "image/png", "data": base64.b64encode(image).decode()}}]}}]})
        data = reference_veo.generate_api("KEY", "a leopard", [self.master], "9:16", "nano-banana", opener=opener)
        self.assertEqual(data, image)
        url, body, headers = opener.requests[0]
        self.assertTrue(url.endswith("models/gemini-2.5-flash-image:generateContent"))
        parts = body["contents"][0]["parts"]
        self.assertEqual(parts[0], {"text": "a leopard"})
        self.assertEqual(base64.b64decode(parts[1]["inline_data"]["data"]), self.master.read_bytes())
        self.assertEqual(body["generationConfig"]["imageConfig"], {"aspectRatio": "9:16"})
        self.assertEqual(headers.get("X-goog-api-key"), "KEY")

    def test_clear_refusal_is_rejected_and_lost_connection_is_unknown(self):
        blocked = FakeOpener({"promptFeedback": {"blockReason": "SAFETY"}})
        with self.assertRaises(reference_veo.Rejected) as caught:
            reference_veo.generate_api("KEY", "x", opener=blocked)
        self.assertIn("SAFETY", str(caught.exception))
        http = FakeOpener(error=urllib.error.HTTPError("u", 429, "quota", {}, io.BytesIO(b'{"error":{"message":"slow down"}}')))
        with self.assertRaises(reference_veo.Rejected) as caught:
            reference_veo.generate_api("KEY", "x", opener=http)
        self.assertIn("429", str(caught.exception))
        with self.assertRaises(reference_veo.Unknown):
            reference_veo.generate_api("KEY", "x", opener=FakeOpener(error=TimeoutError()))
        with self.assertRaises(reference_veo.Rejected):
            reference_veo.generate_api("", "x")


class VeoEngineTests(Base):
    def setUp(self):
        super().setUp()
        with self.store.connect() as db:
            db.execute("DELETE FROM accounts")  # Veo 3 không cần tài khoản Muse
        self.refs.set_engine("veo")
        self.refs.start(self.project)

    def task(self, task_id):
        with self.store.connect() as db:
            return dict(db.execute("SELECT * FROM reference_tasks WHERE id=?", (task_id,)).fetchone())

    def test_claim_without_muse_accounts(self):
        task, account = self.refs.claim(1)
        self.assertIsNone(account)
        self.assertEqual((self.task(task["id"])["engine"], self.task(task["id"])["status"]), ("veo", "running"))
        self.refs.set_engine("muse")
        self.refs.fail(task["id"], "x", unsent=True)
        self.assertIsNone(self.refs.claim(1))  # Muse cần tài khoản: không có thì không nhận

    def engine(self):
        self.store.claim_reference = lambda limit=1: None
        self.refs.stop_all()  # chặn luồng nền nhận tác vụ trong lúc Engine vừa khởi động (trước khi tắt reference_ok)
        engine = Engine(self.store, self.root / "engine-data")
        engine.google_key = lambda: "KEY"
        engine.reference_ok = lambda: False  # luồng điều phối nền không tự nhận; test tự gọi
        self.refs.resume_all()
        return engine

    def test_api_worker_saves_image_or_marks_uncertain_or_error(self):
        engine = self.engine()
        try:
            results = [png(), reference_veo.Unknown("mất mạng"), reference_veo.Rejected("SAFETY")]

            def fake(key, prompt, files, aspect, model):
                self.assertEqual(key, "KEY")
                r = results.pop(0)
                if isinstance(r, Exception):
                    raise r
                return r
            states = []
            with patch.object(reference_veo, "generate_api", fake):
                for _ in range(3):
                    task, _ = self.refs.claim(5)
                    engine.work_reference_api(task)
                    states.append(self.task(task["id"])["status"])
            self.assertEqual(states, ["candidate", "uncertain", "error"])
        finally:
            engine.shutdown()

    def test_api_mode_dispatches_without_accounts(self):
        engine = self.engine()
        try:
            self.store.save_setting("veo_method", "api")
            ran = []
            engine.work_reference_api = lambda task: ran.append(task["id"])
            claimed = engine.claim_reference_work()
            self.assertIsNone(claimed[1])
            for _ in range(50):
                if ran:
                    break
                threading.Event().wait(.05)
            self.assertEqual(ran, [claimed[0]["id"]])
        finally:
            engine.shutdown()


class FakeFlow:
    """Trang Google Flow giả: ghi lại các lệnh, 'download' ghi một ảnh PNG vào thư mục tải."""

    def __init__(self, folder, after_click="done", state=None):
        self.folder, self.after_click, self.calls = folder, after_click, []
        self.page = {"login": False, "captcha": False, "quota": False, "onProject": True, "url": "https://flow.google.com/project/p1"}
        self.page.update(state or {})
        self.chips = 0
        me = self

        class Driver:
            def execute_async_script(self, script, payload):
                me.calls.append(("upload", len(payload)))
                me.chips += len(payload)
                return {"ok": True}
        self.driver = Driver()

    def call(self, name, *args):
        self.calls.append((name,) + args)
        if name == "state":
            return self.page
        if name == "openNewProject":
            return {"ok": True, "url": self.page["url"]}
        if name == "promptChips":
            return self.chips
        if name in ("applySettings", "setPrompt"):
            return {"ok": True}
        if name == "snapshot":
            return {"count": 0, "keys": []}
        if name == "clickGenerateAndConfirm":
            if self.after_click == "noclick":
                return {"ok": False, "unknown": False, "detail": "Nút Tạo đang bị vô hiệu hoá"}
            return {"ok": True, "evidence": {"new_tiles": [{"key": "m1"}]}}
        if name == "watch":
            if self.after_click == "fail":
                return {"state": "failed", "detail": "Không thể tạo"}
            if self.after_click == "lost":
                raise RuntimeError("Chrome đã đóng")
            return {"state": "done", "tile": {"key": "m1"}}
        if name == "download":
            (self.folder / "image.png").write_bytes(png())
            return {"ok": True}
        raise AssertionError(name)


class FlowImageTests(Base):
    def setUp(self):
        super().setUp()
        with self.store.connect() as db:
            db.execute("DELETE FROM accounts")
        self.refs.set_engine("veo")
        self.refs.start(self.project)
        self.folder = self.root / "flow"
        self.folder.mkdir()

    def run_one(self, flow, with_master=False):
        if with_master:
            self.drain_masters()
        task, _ = self.refs.claim(5)
        runner = reference_veo.FlowImages(self.refs, None, None)
        runner.one(flow, self.folder, task, "")
        with self.store.connect() as db:
            return task, dict(db.execute("SELECT * FROM reference_tasks WHERE id=?", (task["id"],)).fetchone())

    def drain_masters(self):
        # Master trước: tạo + duyệt 3 Master để có tác vụ ảnh cảnh kèm ảnh Master
        for _ in range(6):
            self.refs._planned = 0
            claimed = self.refs.claim(5)
            if not claimed:
                break
            self.refs.submitting(claimed[0]["id"])
            self.refs.complete(claimed[0]["id"], png())
        self.approve_all()
        self.refs._planned = 0

    def test_image_mode_upload_masters_generate_and_download(self):
        flow = FakeFlow(self.folder)
        task, row = self.run_one(flow, with_master=True)
        self.assertEqual(row["status"], "candidate")
        settings = next(c for c in flow.calls if c[0] == "applySettings")[1]
        self.assertEqual(settings["kind"], ["Hình ảnh", "Image"])
        self.assertTrue(task["input_files"])
        self.assertIn(("upload", len(task["input_files"])), flow.calls)
        names = [c[0] for c in flow.calls]
        self.assertLess(names.index("upload"), names.index("setPrompt"))
        self.assertLess(names.index("setPrompt"), names.index("clickGenerateAndConfirm"))

    def test_login_before_submit_requeues_and_stops(self):
        flow = FakeFlow(self.folder, state={"login": True})
        task, _ = self.refs.claim(5)
        with self.assertRaises(reference_veo.Blocked):
            reference_veo.FlowImages(self.refs, None, None).one(flow, self.folder, task, "")
        with self.store.connect() as db:
            row = db.execute("SELECT status,submitted,attempts FROM reference_tasks WHERE id=?", (task["id"],)).fetchone()
        self.assertEqual((row["status"], row["submitted"]), ("waiting", 0))
        self.assertNotIn("clickGenerateAndConfirm", [c[0] for c in flow.calls])

    def test_after_click_failures(self):
        _, row = self.run_one(FakeFlow(self.folder, "lost"))
        self.assertEqual(row["status"], "uncertain")  # đã bấm Tạo: không tự gửi lại
        self.assertIn("flow.google.com/project/p1", row["error"])
        _, row = self.run_one(FakeFlow(self.folder, "fail"))
        self.assertEqual(row["status"], "error")
        _, row = self.run_one(FakeFlow(self.folder, "noclick"))
        self.assertEqual(row["status"], "waiting")  # chưa gửi được: chờ chạy lại (tối đa 3 lần)


class EngineSettingHTTPTests(Base):
    def test_switch_engine_via_api(self):
        from tests.test_references import ReferenceHTTPTests
        case = ReferenceHTTPTests("test_choose_accounts_via_api")
        case.setUp()
        try:
            status, data = case.request("POST", "/api/references/engine", {"engine": "veo", "model": "nano-banana-pro"})
            self.assertEqual((status, data["engine"], data["veo_model"]), (200, "veo", "nano-banana-pro"))
            status, data = case.request("GET", "/api/references/projects")
            self.assertEqual((data["engine"], data["veo_method"]), ("veo", "chrome"))
            self.assertEqual(case.request("POST", "/api/references/engine", {"engine": "midjourney"})[0], 400)
            self.assertEqual(case.store.references.engine(), "veo")
        finally:
            case.tearDown()


if __name__ == "__main__":
    unittest.main()
