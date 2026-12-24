"""Grok API (xAI): gọi HTTP giả theo đúng tài liệu docs.grok.com, không gửi gì lên máy chủ thật, không tốn tiền."""
import base64
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from runner import grok_api, muse_api
from runner.engine import Engine
from runner.store import Store
from tests.test_references import png

PNG = png()
CDN = "https://vidgen.x.ai/abc/video.mp4"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    def __init__(self, routes):
        self.routes, self.requests = routes, []

    def __call__(self, req, timeout=None):
        path = req.full_url.replace(grok_api.BASE_URL, "")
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


class GrokClientTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.img = self.dir / "BAO_ME - Báo mẹ.png"
        self.img.write_bytes(PNG)

    def test_create_video_follows_spec(self):
        op = FakeOpener({("POST", "/videos/generations"): {"request_id": "r1"}})
        job = grok_api.create_video("xai-KEY12345", "Báo mẹ from @Image1 runs. @Image2 watches.", [self.img, self.img],
                                    "20s", "9:16", opener=op, model="grok-imagine-video-1.5", resolution="1080p")
        self.assertEqual(job["id"], "r1")
        method, path, body, headers = op.requests[0]
        self.assertEqual((method, path), ("POST", "/videos/generations"))
        self.assertEqual(headers["Authorization"], "Bearer xai-KEY12345")
        self.assertEqual((body["model"], body["duration"], body["aspect_ratio"]), ("grok-imagine-video-1.5", 15, "9:16"))
        self.assertEqual(body["resolution"], "720p")  # có ảnh tham chiếu: tối đa 720p
        self.assertIn("<IMAGE_0>", body["prompt"])
        self.assertIn("<IMAGE_1>", body["prompt"])
        url = body["reference_images"][0]["url"]
        self.assertTrue(url.startswith("data:image/png;base64,"))
        self.assertEqual(base64.b64decode(url.split(",", 1)[1]), PNG)

    def test_lite_refuses_reference_images_before_sending(self):
        op = FakeOpener({})
        with self.assertRaises(muse_api.MuseAPIError) as ctx:
            grok_api.create_video("xai-KEY12345", "x", [self.img], 8, "16:9", opener=op, model="grok-imagine-video-1.5-lite")
        self.assertTrue(ctx.exception.unsent)
        self.assertEqual(op.requests, [])

    def test_error_mapping(self):
        cases = [(401, {"error": "Incorrect API key"}, "auth"), (403, {"error": "Your team has run out of credits"}, "quota"),
                 (429, {"error": "rate limit"}, "quota"), (400, {"error": "bad duration"}, "rejected"),
                 (500, {"error": "boom"}, "server")]
        for status, body, kind in cases:
            op = FakeOpener({("POST", "/videos/generations"): http_error(status, body)})
            with self.assertRaises(muse_api.MuseAPIError) as ctx:
                grok_api.create_video("xai-KEY12345", "x", [], 8, "16:9", opener=op)
            self.assertEqual(ctx.exception.kind, kind, status)

    def test_wait_and_download_without_sending_key_to_cdn(self):
        done = {"status": "done", "video": {"url": CDN, "duration": 8}}
        op = FakeOpener({("GET", "/videos/r1"): [{"status": "pending"}, done, done], ("GET", CDN): b"V" * 4000})
        seen = []
        grok_api.wait_video("xai-KEY12345", "r1", opener=op, progress=lambda v, s: seen.append(s), sleep=lambda _s: None)
        target = grok_api.download_video("xai-KEY12345", "r1", self.dir / "v.mp4", opener=op)
        self.assertEqual(target.read_bytes(), b"V" * 4000)
        self.assertEqual(seen, ["in_progress"])
        cdn = [r for r in op.requests if r[1] == CDN][0]
        self.assertNotIn("Authorization", cdn[3])

    def test_failed_job_explains_code(self):
        op = FakeOpener({("GET", "/videos/r1"): {"status": "failed", "error": {"code": "invalid_argument", "message": "blocked"}}})
        with self.assertRaises(muse_api.MuseAPIError) as ctx:
            grok_api.wait_video("xai-KEY12345", "r1", opener=op, sleep=lambda _s: None)
        self.assertIn("kiểm duyệt", str(ctx.exception))
        self.assertFalse(ctx.exception.unsent)

    def test_image_generation_and_edit(self):
        b64 = base64.b64encode(PNG).decode()
        op = FakeOpener({("POST", "/images/generations"): {"data": [{"b64_json": b64}]},
                         ("POST", "/images/edits"): {"data": [{"b64_json": b64}]}})
        self.assertEqual(grok_api.generate_image("xai-KEY12345", "a fox", [], "3:4", opener=op), PNG)
        self.assertEqual(grok_api.generate_image("xai-KEY12345", "fox like @Image1", [self.img], "16:9", opener=op), PNG)
        gen, edit = op.requests[0][2], op.requests[1][2]
        self.assertEqual((gen["model"], gen["aspect_ratio"], gen["response_format"]), ("grok-imagine-image-2.0", "3:4", "b64_json"))
        self.assertNotIn("images", gen)
        self.assertEqual(len(edit["images"]), 1)
        self.assertIn("<IMAGE_0>", edit["prompt"])
        with self.assertRaises(muse_api.MuseAPIError):
            grok_api.generate_image("xai-KEY12345", "x", [self.img] * 6, opener=op)

    def test_check_key_and_fallback(self):
        op = FakeOpener({("GET", "/api-key"): {"name": "hana", "redacted_api_key": "xai-…abcd", "api_key_blocked": False}})
        self.assertEqual(grok_api.check_key("xai-KEY12345", opener=op)["balance"]["name"], "hana")
        op = FakeOpener({("GET", "/api-key"): http_error(404, {"error": "nf"}), ("GET", "/models"): {"data": []}})
        self.assertTrue(grok_api.check_key("xai-KEY12345", opener=op)["ok"])
        op = FakeOpener({("GET", "/api-key"): {"api_key_blocked": True}})
        with self.assertRaises(muse_api.MuseAPIError):
            grok_api.check_key("xai-KEY12345", opener=op)

    def test_client_dispatch_and_cost(self):
        c = muse_api.client("grok", "grok-imagine-video-1.5-lite", resolution="480p")
        self.assertEqual((c.name, c.extra["model"], c.extra["resolution"]), ("Grok API", "grok-imagine-video-1.5-lite", "480p"))
        self.assertEqual(muse_api.client("grok", "nope").extra["model"], "grok-imagine-video-1.5")
        self.assertEqual(grok_api.cost("grok-imagine-video-1.5", 10), 0.8)
        self.assertEqual(grok_api.cost("grok-imagine-video-1.5-lite", 10), 0.2)


class GrokKeyTests(unittest.TestCase):
    def test_each_provider_has_its_own_key(self):
        class Vault:
            def __init__(self):
                self.records = {}

            def private_record(self, name):
                return self.records.get(name)

        root = Path(tempfile.mkdtemp())
        store, vault = Store(root / "q.db"), Vault()
        vault.records[muse_api.VAULT_RECORD] = {"key": "KV-KEY-123"}
        vault.records[muse_api.GROK_RECORD] = {"key": "xai-GROK-123"}
        with patch.dict("os.environ", {}, clear=False):
            for name in muse_api.ENV_KEYS + muse_api.GROK_ENV_KEYS:
                __import__("os").environ.pop(name, None)
            self.assertEqual(muse_api.credential_for(store, vault)[0], "KV-KEY-123")
            store.save_setting("muse_api_provider", "grok")
            self.assertEqual(muse_api.credential_for(store, vault)[0], "xai-GROK-123")


class GrokEngineTests(unittest.TestCase):
    def test_engine_runs_video_through_grok(self):
        root = Path(tempfile.mkdtemp())
        store = Store(root / "queue.db")
        (root / "out").mkdir()
        store.save_setting("output_folder", str(root / "out"))
        store.save_setting("muse_method", "api")
        store.save_setting("muse_api_provider", "grok")
        store.save_setting("grok_api_model", "grok-imagine-video-1.5-lite")
        with store.connect() as db:
            db.execute("DELETE FROM accounts")
        store.enqueue(["Leopard walks at dawn."], 1, "a" * 32)
        done = {"status": "done", "video": {"url": CDN}}
        op = FakeOpener({("POST", "/videos/generations"): {"request_id": "g1"},
                         ("GET", "/videos/g1"): [done, done], ("GET", CDN): b"V" * 5000})
        import urllib.request
        engine = Engine(store, root / "engine-data")
        engine.muse_key = lambda: "xai-KEY12345"
        try:
            with patch.object(urllib.request, "urlopen", op), patch("time.sleep", lambda _s: None):
                job = store.claim_api(1)
                engine.work_api(job, str(root / "out"))
        finally:
            engine.shutdown()
        with store.connect() as db:
            row = db.execute("SELECT status,source_url,error FROM jobs WHERE id=?", (job["id"],)).fetchone()
        self.assertEqual((row["status"], row["source_url"]), ("done", "muse-api:g1"), row["error"])
        body = op.requests[0][2]
        self.assertEqual((body["model"], body["resolution"]), ("grok-imagine-video-1.5-lite", "720p"))


if __name__ == "__main__":
    unittest.main()
