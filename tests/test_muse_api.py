"""Muse API (Meta Model API): gọi HTTP giả, không gửi gì lên Meta, không tốn tiền."""
import base64
import io
import json
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from runner import muse_api
from runner.engine import Engine
from runner.store import Store
from tests.test_references import Base, png


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    """Trả lời theo (method, đường dẫn); ghi lại mọi yêu cầu."""

    def __init__(self, routes):
        self.routes, self.requests = routes, []

    def __call__(self, req, timeout=None):
        path = req.full_url.replace(muse_api.BASE_URL, "")
        body = json.loads(req.data) if req.data else None
        self.requests.append((req.get_method(), path, body, dict(req.header_items())))
        answer = self.routes[(req.get_method(), path)]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return FakeResponse(answer if isinstance(answer, bytes) else json.dumps(answer).encode())


def http_error(status, body):
    return urllib.error.HTTPError("u", status, "x", {}, io.BytesIO(json.dumps(body).encode()))


class MuseApiClientTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.master = self.dir / "BAO_ME - Báo mẹ.png"
        self.master.write_bytes(png())

    def test_video_job_sends_references_polls_and_downloads(self):
        opener = FakeOpener({
            ("POST", "/videos"): {"id": "video_abc", "status": "queued"},
            ("GET", "/videos/video_abc"): [{"status": "queued", "progress": 0}, {"status": "in_progress", "progress": 40},
                                           {"status": "completed", "progress": 100}],
            ("GET", "/videos/video_abc/content"): b"\x00" * 4096,
        })
        job = muse_api.create_video("KEY-1234567890abcdef", "Báo mẹ from @Image1 hunts.", [self.master], "8 giây", "9:16",
                                    opener=opener)
        method, path, body, headers = opener.requests[0]
        self.assertEqual((method, path, job["id"]), ("POST", "/videos", "video_abc"))
        self.assertEqual((body["model"], body["duration"], body["ratio"]), ("muse-video-2.0", 8, "9:16"))
        self.assertEqual(headers.get("Authorization"), "Bearer KEY-1234567890abcdef")
        url = body["reference_images"][0]["image_url"]
        self.assertTrue(url.startswith("data:image/png;base64,"))
        self.assertEqual(base64.b64decode(url.split(",", 1)[1]), self.master.read_bytes())
        seen = []
        muse_api.wait_video("KEY-1234567890abcdef", "video_abc", opener=opener, progress=lambda v, s: seen.append((v, s)),
                            sleep=lambda _s: None)
        self.assertEqual(seen, [(0, "queued"), (40, "in_progress")])
        out = muse_api.download_video("KEY-1234567890abcdef", "video_abc", self.dir / "x.mp4", opener=opener)
        self.assertEqual(out.stat().st_size, 4096)
        self.assertEqual((muse_api.duration_for(2), muse_api.duration_for(99), muse_api.duration_for(None)), (4, 30, 10))
        self.assertEqual(muse_api.ratio_for("2:3"), "16:9")

    def test_errors_say_whether_meta_received_the_job(self):
        cases = [(401, {"error": {"message": "bad key"}}, "auth", True),
                 (429, {"error": {"message": "slow"}}, "quota", True),
                 (400, {"error": {"message": "nope", "code": "content_policy_violation"}}, "rejected", True),
                 (500, {"error": {"message": "boom"}}, "server", False),
                 (503, {"error": {"message": "busy"}}, "server", True)]
        for status, body, kind, unsent in cases:
            opener = FakeOpener({("POST", "/videos"): http_error(status, body)})
            with self.assertRaises(muse_api.MuseAPIError) as caught:
                muse_api.create_video("KEY-1234567890abcdef", "x", opener=opener)
            self.assertEqual((caught.exception.kind, caught.exception.unsent), (kind, unsent), status)
        lost = FakeOpener({("POST", "/videos"): TimeoutError()})
        with self.assertRaises(muse_api.MuseAPIError) as caught:
            muse_api.create_video("KEY-1234567890abcdef", "x", opener=lost)
        self.assertEqual((caught.exception.kind, caught.exception.unsent), ("network", False))  # có thể đã nhận: không gửi lại
        blocked = FakeOpener({("GET", "/videos/v1"): {"status": "failed", "error": {"code": "content_policy_violation",
                                                                                   "message": "known_entity"}}})
        with self.assertRaises(muse_api.MuseAPIError) as caught:
            muse_api.wait_video("KEY-1234567890abcdef", "v1", opener=blocked, sleep=lambda _s: None)
        self.assertEqual(caught.exception.kind, "rejected")

    def test_image_uses_edits_with_masters_and_generations_without(self):
        image = png(64, 64)
        answer = {"data": [{"b64_json": base64.b64encode(image).decode()}]}
        opener = FakeOpener({("POST", "/images/edits"): answer, ("POST", "/images/generations"): answer})
        self.assertEqual(muse_api.generate_image("KEY-1234567890abcdef", "sheet", [self.master], "9:16", opener=opener), image)
        self.assertEqual(muse_api.generate_image("KEY-1234567890abcdef", "sheet", [], "1:1", opener=opener), image)
        (_, p1, b1, _), (_, p2, b2, _) = opener.requests
        self.assertEqual((p1, b1["model"], b1["size"], len(b1["images"])), ("/images/edits", "muse-image-2.0", "1024x1536", 1))
        self.assertEqual((p2, b2["size"], "images" in b2), ("/images/generations", "1024x1024", False))

    def test_check_key_is_free_models_list(self):
        opener = FakeOpener({("GET", "/models"): {"data": [{"id": "muse-video-2.0"}, {"id": "muse-image-2.0"}]}})
        self.assertEqual(muse_api.check_key("KEY-1234567890abcdef", opener=opener)["video"], True)
        self.assertEqual([r[0] for r in opener.requests], ["GET"])


class MuseApiEngineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.store = Store(self.root / "queue.db")
        self.out = self.root / "out"
        self.out.mkdir()
        self.store.save_setting("output_folder", str(self.out))
        self.store.save_setting("muse_api_provider", "meta")  # file này kiểm tra Meta Model API; KVAPI ở test_kvapi.py
        with self.store.connect() as db:
            db.execute("DELETE FROM accounts")  # Muse API không cần tài khoản Muse
        self.store.enqueue(["Leopard walks at dawn.", "Leopard rests."], 1, "a" * 32)

    def engine(self):
        engine = Engine(self.store, self.root / "engine-data")
        engine.muse_key = lambda: "KEY-1234567890abcdef"
        return engine

    def jobs(self):
        with self.store.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM jobs ORDER BY ordinal")]

    def test_claim_api_runs_without_accounts_and_respects_parallel_limit(self):
        first = self.store.claim_api(1)
        self.assertEqual((first["prompt"], first["account_id"]), ("Leopard walks at dawn.", None))
        self.assertIsNone(self.store.claim_api(1))  # đã đủ 1 video cùng lúc
        self.assertEqual(self.store.claim_api(2)["prompt"], "Leopard rests.")
        self.assertIsNone(self.store.claim(1))  # không có tài khoản Muse: cách cũ không nhận gì

    def test_worker_creates_video_saves_mp4_and_never_resends_after_lost_connection(self):
        engine = self.engine()
        try:
            created = []

            def create(key, prompt, images, duration, ratio, **kw):
                created.append(prompt)
                if len(created) == 2:
                    raise muse_api.MuseAPIError("mất mạng", "network")
                return {"id": f"video_{len(created)}"}

            def download(key, video_id, target, **kw):
                Path(target).write_bytes(b"\x00" * 2048)
                return Path(target)
            with patch.object(muse_api, "create_video", create), \
                    patch.object(muse_api, "wait_video", lambda *a, **k: {"status": "completed"}), \
                    patch.object(muse_api, "download_video", download):
                engine.work_api(self.store.claim_api(2), str(self.out))
                engine.work_api(self.store.claim_api(2), str(self.out))
            done, lost = self.jobs()
            self.assertEqual((done["status"], done["source_url"]), ("done", "muse-api:video_1"))
            self.assertTrue(Path(done["output"]).is_file())
            self.assertEqual((lost["status"], lost["submitted"]), ("error", 1))
            self.assertIn("không tự gửi lại", lost["error"])
        finally:
            engine.shutdown()

    def test_rate_limit_puts_prompt_back_and_restart_resumes_sent_video(self):
        engine = self.engine()
        try:
            def limited(*a, **k):
                raise muse_api.MuseAPIError("429", "quota", unsent=True)
            with patch.object(muse_api, "create_video", limited):
                engine.work_api(self.store.claim_api(2), str(self.out))
            first = self.jobs()[0]
            self.assertEqual((first["status"], first["submitted"], first["source_url"]), ("waiting", 0, ""))
            job = self.store.claim_api(2)
            self.store.submitting(job["id"])
            self.store.api_started(job["id"], "video_9")
        finally:
            engine.shutdown()
        self.store.recover()  # app tắt khi đang chờ video đã gửi
        self.assertEqual([j["id"] for j in self.store.api_resumable()], [job["id"]])
        self.assertEqual(self.jobs()[0]["status"], "running")

    def test_dispatcher_uses_api_only_when_chosen_and_key_saved(self):
        engine = self.engine()
        try:
            self.assertFalse(engine.api_mode())
            self.store.save_setting("muse_method", "api")
            self.assertTrue(engine.api_mode())
            engine.muse_key = lambda: ""
            self.assertFalse(engine.api_mode())  # chưa có khóa: không chạy API dù đã chọn
        finally:
            engine.shutdown()


class MuseApiReferenceTests(Base):
    def setUp(self):
        super().setUp()
        self.store.save_setting("muse_api_provider", "meta")
        with self.store.connect() as db:
            db.execute("DELETE FROM accounts")
        self.refs.start(self.project)

    def test_reference_images_via_muse_api_without_accounts(self):
        self.store.claim_reference = lambda limit=1: None
        self.refs.stop_all()
        engine = Engine(self.store, self.root / "engine-data")
        engine.muse_key = lambda: "KEY-1234567890abcdef"
        engine.reference_ok = lambda: False
        self.refs.resume_all()
        try:
            self.store.save_setting("muse_method", "api")
            ran = []
            engine.work_reference_muse_api = lambda task: ran.append(task)
            claimed = engine.claim_reference_work()
            self.assertIsNone(claimed[1])
            for _ in range(50):
                if ran:
                    break
                threading.Event().wait(.05)
            self.assertEqual(ran[0]["engine"], "muse-api")
            del engine.work_reference_muse_api
            with patch.object(muse_api, "generate_image", lambda *a, **k: png()):
                task, _ = self.refs.claim(5, "muse-api")
                engine.work_reference_muse_api(task)
            with self.store.connect() as db:
                status = db.execute("SELECT status FROM reference_tasks WHERE id=?", (task["id"],)).fetchone()[0]
            self.assertIn(status, ("candidate", "approved", "done"))
        finally:
            engine.shutdown()


from tests import test_references


class MuseApiSettingsHTTPTests(Base):
    request = test_references.ReferenceHTTPTests.request

    def setUp(self):
        super().setUp()
        from app import AppServer
        engine = type("Idle", (), {"snapshot": lambda self: {}, "changed": threading.Event()})()
        self.server = AppServer(0, self.store, engine)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        super().tearDown()

    def test_key_saved_encrypted_never_returned_and_method_needs_key(self):
        with patch.dict("os.environ", {"MODEL_API_KEY": "", "HANAMEDIA_MUSE_API_KEY": ""}):
            status, data = self.request("POST", "/api/muse-api", {"method": "api"})
            self.assertEqual(status, 400)  # chưa có khóa thì không chuyển sang API
            status, data = self.request("POST", "/api/muse-api", {"key": "bad key with spaces"})
            self.assertEqual(status, 400)
            secret = "MK-" + "x1" * 20
            status, data = self.request("POST", "/api/muse-api", {"key": secret, "threads": 3, "provider": "meta"})
            self.assertEqual((status, data["configured"], data["threads"]), (200, True, 3))
            self.assertNotIn(secret, json.dumps(data))
            self.assertNotIn(secret.encode(), (self.store.path and Path(self.store.path).read_bytes()))
            with patch.object(muse_api, "check_key", lambda key: {"ok": True, "video": True, "image": True, "models": []}):
                status, data = self.request("POST", "/api/muse-api", {"test": True, "method": "api"})
            self.assertEqual((status, data["method"], data["checked"]["ok"]), (200, "api", True))
            status, data = self.request("GET", "/api/muse-api")
            self.assertNotIn(secret, json.dumps(data))
            state = self.request("GET", "/api/state")[1]
            self.assertEqual(state["muse_method"], "api")
            self.assertNotIn("tài khoản Muse đều", state["assign_hint"])  # chạy API: không báo lỗi tài khoản Muse
            status, data = self.request("POST", "/api/muse-api", {"remove": True})
            self.assertEqual((data["configured"], data["method"]), (False, "browser"))  # xóa khóa: về tài khoản Muse

    def test_grok_provider_keeps_its_own_key_and_settings(self):
        with patch.dict("os.environ", {"MODEL_API_KEY": "", "HANAMEDIA_MUSE_API_KEY": "", "XAI_API_KEY": ""}):
            kv = "KV-" + "k1" * 10
            self.request("POST", "/api/muse-api", {"key": kv, "provider": "kvapi"})
            grok = "xai-" + "g1" * 20
            status, data = self.request("POST", "/api/muse-api", {"provider": "grok", "key": grok,
                                                                 "grok_model": "grok-imagine-video-1.5-lite",
                                                                 "grok_resolution": "1080p"})
            self.assertEqual((status, data["provider"], data["configured"]), (200, "grok", True))
            self.assertEqual((data["grok_model"], data["grok_resolution"]), ("grok-imagine-video-1.5-lite", "1080p"))
            self.assertNotIn(grok, json.dumps(data))
            self.assertEqual(muse_api.credential_for(self.store, self.server.key_vault)[0], grok)
            status, _ = self.request("POST", "/api/muse-api", {"grok_model": "grok-9"})
            self.assertEqual(status, 400)
            status, data = self.request("POST", "/api/muse-api", {"provider": "kvapi"})
            self.assertEqual(muse_api.credential_for(self.store, self.server.key_vault)[0], kv)  # khóa KVAPI vẫn còn


if __name__ == "__main__":
    unittest.main()
