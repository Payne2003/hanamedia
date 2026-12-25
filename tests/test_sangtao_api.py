"""SangTaoAI (sangtaoai.pro): HTTP giả theo tài liệu api-docs, không gửi gì lên máy chủ thật, không tốn Credit."""
import base64
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from runner import muse_api, sangtao_api
from runner.engine import Engine
from runner.store import Store
from tests.test_references import png

PNG = png()
FILE = "https://sangtaoai.pro/uploads/ai/outputs/abc.mp4"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    def __init__(self, routes):
        self.routes, self.requests = routes, []

    def __call__(self, req, timeout=None):
        path = req.full_url.replace(sangtao_api.BASE_URL, "")
        try:
            body = json.loads(req.data) if req.data else None
        except (ValueError, UnicodeDecodeError):  # body multipart (tải ảnh lên)
            body = req.data
        self.requests.append((req.get_method(), path, body, dict(req.header_items())))
        answer = self.routes[(req.get_method(), path)]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return FakeResponse(answer if isinstance(answer, bytes) else json.dumps(answer).encode())


def http_error(status, body):
    return urllib.error.HTTPError("u", status, "x", {}, io.BytesIO(json.dumps(body).encode()))


class SangTaoClientTests(unittest.TestCase):
    def setUp(self):
        self.img = Path(tempfile.mkdtemp()) / "Báo mẹ.png"
        self.img.write_bytes(PNG)

    def test_create_video_with_refs_and_pass(self):
        op = FakeOpener({("POST", "/v1/videos"): {"id": "s1", "status": "queued"}})
        job = sangtao_api.create_video("nov_KEY123", "@Image1 runs, @Image2 waits.", [self.img, self.img], "7s", "9:16",
                                       opener=op, resolution="1080p", use_pass=True)
        self.assertEqual(job["id"], "s1")
        _m, _p, body, headers = op.requests[0]
        self.assertEqual(headers["Authorization"], "Bearer nov_KEY123")
        self.assertEqual((body["model"], body["seconds"], body["aspect_ratio"]), ("grok-imagine-video-1.5", "8", "9:16"))
        self.assertEqual((body["resolution"], body["use_pass"]), ("720p", True))
        self.assertIn("<IMAGE_1>", body["prompt"])
        self.assertTrue(body["reference_images"][0]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(sangtao_api.seconds_for(20), 15)
        with self.assertRaises(muse_api.MuseAPIError) as ctx:
            sangtao_api.create_video("nov_KEY123", "x", [self.img] * 6, opener=FakeOpener({}))
        self.assertTrue(ctx.exception.unsent)

    def test_errors(self):
        cases = [(401, {"statusCode": 401, "message": "Invalid key"}, "auth"),
                 (400, {"statusCode": 400, "message": "Số dư không đủ"}, "quota"),
                 (409, {"statusCode": 409, "code": "server_maintenance", "message": "SV bảo trì"}, "quota"),
                 (400, {"statusCode": 400, "message": "duration sai"}, "rejected"), (502, {"message": "x"}, "server")]
        for status, body, kind in cases:
            op = FakeOpener({("POST", "/v1/videos"): http_error(status, body)})
            with self.assertRaises(muse_api.MuseAPIError) as ctx:
                sangtao_api.create_video("nov_KEY123", "x", [], opener=op)
            self.assertEqual(ctx.exception.kind, kind, body)

    def test_wait_download_no_key_to_file_host(self):
        done = {"id": "s1", "status": "completed", "video_url": FILE}
        op = FakeOpener({("GET", "/v1/videos/s1"): [{"status": "queued"}, {"status": "in_progress", "progress": 40}, done,
                                                    done], ("GET", FILE): b"V" * 3000})
        seen = []
        sangtao_api.wait_video("nov_KEY123", "s1", opener=op, progress=lambda p, s: seen.append((p, s)), sleep=lambda _: 0)
        self.assertEqual(seen[1], (40, "in_progress"))
        out = sangtao_api.download_video("nov_KEY123", "s1", Path(tempfile.mkdtemp()) / "v.mp4", opener=op)
        self.assertEqual(out.read_bytes(), b"V" * 3000)
        self.assertNotIn("Authorization", [r for r in op.requests if r[1] == FILE][0][3])
        op = FakeOpener({("GET", "/v1/videos/s2"): {"status": "failed", "error": {"message": "nội dung bị chặn"}}})
        with self.assertRaises(muse_api.MuseAPIError) as ctx:
            sangtao_api.wait_video("nov_KEY123", "s2", opener=op, sleep=lambda _: 0)
        self.assertIn("hoàn tiền", str(ctx.exception))

    def test_check_key_and_images(self):
        op = FakeOpener({("GET", "/account/credits"): {"credits": 54000, "concurrency": 15},
                         ("GET", "/account/ai/grok-pass"): {"active": True, "threads": 2, "expiresInSec": 7200}})
        bal = sangtao_api.check_key("nov_KEY123", opener=op)["balance"]
        self.assertEqual((bal["credits"], bal["pass_threads"], bal["pass_hours"]), (54000, 2, 2.0))
        b64 = base64.b64encode(PNG).decode()
        op = FakeOpener({("POST", "/v1/images/generations"): {"data": [{"b64_json": b64}]},
                         ("POST", "/v1/images/edits"): {"data": [{"b64_json": b64}]}})
        self.assertEqual(sangtao_api.generate_image("nov_KEY123", "fox", [], "9:16", opener=op), PNG)
        self.assertEqual(sangtao_api.generate_image("nov_KEY123", "fox @Image1", [self.img], opener=op), PNG)
        self.assertEqual(op.requests[0][2]["model"], "nano-banana-pro")
        self.assertTrue(op.requests[1][2]["images"][0]["image_url"].startswith("data:image/png"))

    def test_client_and_own_key(self):
        c = muse_api.client("sangtao", use_pass=True, image_model="gpt-image-2")
        self.assertEqual((c.name, c.extra["use_pass"], c.extra["image_model"]), ("SangTaoAI", True, "gpt-image-2"))

        class Vault:
            records = {muse_api.SANGTAO_RECORD: {"key": "nov_ST"}, muse_api.VAULT_RECORD: {"key": "KV-1"}}

            def private_record(self, name):
                return self.records.get(name)

        store = Store(Path(tempfile.mkdtemp()) / "q.db")
        store.save_setting("muse_api_provider", "sangtao")
        with patch.dict("os.environ", {"SANGTAOAI_API_KEY": ""}):
            self.assertEqual(muse_api.credential_for(store, Vault())[0], "nov_ST")


class SangTaoEngineTests(unittest.TestCase):
    def test_engine_runs_video(self):
        root = Path(tempfile.mkdtemp())
        store = Store(root / "queue.db")
        (root / "out").mkdir()
        store.save_setting("output_folder", str(root / "out"))
        store.save_setting("muse_method", "api")
        store.save_setting("muse_api_provider", "sangtao")
        store.save_setting("sangtao_use_pass", True)
        with store.connect() as db:
            db.execute("DELETE FROM accounts")
        store.enqueue(["Leopard walks at dawn."], 1, "a" * 32)
        done = {"status": "completed", "video_url": FILE}
        op = FakeOpener({("POST", "/v1/videos"): {"id": "e1", "status": "queued"}, ("GET", "/v1/videos/e1"): [done, done],
                         ("GET", FILE): b"V" * 5000})
        import urllib.request
        engine = Engine(store, root / "engine-data")
        engine.muse_key = lambda: "nov_KEY123"
        try:
            with patch.object(urllib.request, "urlopen", op), patch("time.sleep", lambda _s: None):
                job = store.claim_api(1)
                engine.work_api(job, str(root / "out"))
        finally:
            engine.shutdown()
        with store.connect() as db:
            row = db.execute("SELECT status,source_url,error FROM jobs WHERE id=?", (job["id"],)).fetchone()
        self.assertEqual((row["status"], row["source_url"]), ("done", "muse-api:e1"), row["error"])
        self.assertTrue(op.requests[0][2]["use_pass"])

class MuseVideoTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.a = self.dir / "1.jpg"
        self.b = self.dir / "2.png"
        self.a.write_bytes(b"\xff\xd8JPG" + b"0" * 2000)
        self.b.write_bytes(PNG)

    def test_create_uploads_in_order_then_posts_generation(self):
        op = FakeOpener({("POST", "/account/ai/uploads"): [{"url": "https://sangtaoai.pro/u/1.jpg"},
                                                           {"url": "https://sangtaoai.pro/u/2.png"}],
                         ("POST", "/v1/generations"): {"id": "m1", "status": "queued"}})
        job = sangtao_api.create_video("nov_KEY123", "Giữ @Image1 và thay áo @Image2", [self.a, self.b], 3, "9:16",
                                       opener=op, model="muse-video", resolution="1080p")
        self.assertEqual(job["id"], "m1")
        uploads = [r for r in op.requests if r[1] == "/account/ai/uploads"]
        self.assertEqual(len(uploads), 2)
        self.assertIn(b'filename="image1.jpg"', uploads[0][2])  # tên ASCII, giữ đúng thứ tự
        self.assertIn("multipart/form-data", uploads[0][3]["Content-type"])
        method, path, body, headers = [r for r in op.requests if r[1] == "/v1/generations"][0]
        self.assertEqual((body["model"], body["server"], body["ref_type"]), ("muse-video", "sv59", "image"))
        self.assertEqual((body["duration"], body["aspect_ratio"], body["upscale4k"]), (3, "9:16", "2k"))
        self.assertEqual(body["image_urls"], ["https://sangtaoai.pro/u/1.jpg", "https://sangtaoai.pro/u/2.png"])
        self.assertIn("@Ảnh 1", body["prompt"])
        self.assertIn("Idempotency-key", headers)

    def test_poll_and_download_use_generations_endpoint(self):
        done = {"id": "m1", "status": "succeeded", "output": {"files": [{"url": "https://sangtaoai.pro/o/m1.mp4"}]}}
        op = FakeOpener({("GET", "/v1/generations/m1"): [{"status": "processing", "progress": 50}, done, done],
                         ("GET", "https://sangtaoai.pro/o/m1.mp4"): b"V" * 3000})
        seen = []
        sangtao_api.wait_video("nov_KEY123", "m1", opener=op, progress=lambda p, s: seen.append((p, s)),
                               sleep=lambda _: 0, model="muse-video")
        self.assertEqual(seen[0], (50, "in_progress"))
        out = sangtao_api.download_video("nov_KEY123", "m1", self.dir / "m.mp4", opener=op, model="muse-video")
        self.assertEqual(out.read_bytes(), b"V" * 3000)

    def test_choice_roundtrip(self):
        store = Store(Path(tempfile.mkdtemp()) / "q.db")
        self.assertEqual(muse_api.choice_of(store), "kvapi-muse-2")
        self.assertTrue(muse_api.apply_choice(store, "sangtao-muse"))
        self.assertEqual((muse_api.choice_of(store), store.setting("sangtao_video_model")), ("sangtao-muse", "muse-video"))
        muse_api.apply_choice(store, "sangtao-grok")
        self.assertEqual(muse_api.choice_of(store), "sangtao-grok")
        self.assertFalse(muse_api.apply_choice(store, "bogus"))
        muse_api.apply_choice(store, "kvapi-muse-1")
        self.assertEqual((muse_api.choice_of(store), store.setting("muse_api_model")), ("kvapi-muse-1", "muse-1"))


class ProviderLabelTests(unittest.TestCase):
    def test_labels_follow_saved_provider(self):
        store = Store(Path(tempfile.mkdtemp()) / "q.db")
        self.assertEqual(muse_api.provider_name(store), "KVAPI")
        store.save_setting("muse_api_provider", "sangtao")
        self.assertEqual(muse_api.provider_name(store), "SangTaoAI (Grok)")
        store.save_setting("muse_api_provider", "grok")
        self.assertEqual(muse_api.provider_name(store), "Grok API (xAI)")


if __name__ == "__main__":
    unittest.main()
