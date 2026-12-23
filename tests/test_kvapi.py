"""KVAPI: gọi HTTP giả theo đúng đặc tả tài liệu KVAPI, không gửi gì lên máy chủ thật, không tốn lượt."""
import base64
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from runner import kvapi, muse_api
from runner.engine import Engine
from runner.store import Store
from tests.test_references import png

PNG = png()

CDN = "https://scontent.xx.fbcdn.net/v/video.mp4?sig=1&dl=1"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    def __init__(self, routes):
        self.routes, self.requests = routes, []

    def __call__(self, req, timeout=None):
        url = req.full_url
        path = url.replace(kvapi.BASE_URL, "")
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


class KvapiClientTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.img = self.dir / "BAO_ME - Báo mẹ.png"
        self.img.write_bytes(PNG)

    def test_create_video_follows_spec(self):
        op = FakeOpener({("POST", "/v1/videos"): {"id": "v1", "status": "generating", "media_type": "video"}})
        job = kvapi.create_video("KEY12345", "Báo mẹ from @Image1 runs.", [self.img], "8s", "9:16", opener=op)
        self.assertEqual(job["id"], "v1")
        method, path, body, headers = op.requests[0]
        self.assertEqual((method, path), ("POST", "/v1/videos"))
        self.assertEqual(headers["Authorization"], "Bearer KEY12345")
        self.assertEqual((body["aspect_ratio"], body["model"], body["duration_seconds"]), ("9:16", "muse-2", 8))
        item = body["images"][0]
        self.assertEqual(item["mime_type"], "image/png")
        self.assertFalse(item["data_base64"].startswith("data:"))  # base64 thuần, không tiền tố
        self.assertEqual(base64.b64decode(item["data_base64"]), PNG)
        self.assertRegex(item["filename"], r"^[A-Za-z0-9._-]{1,80}$")

    def test_muse1_forces_10s_and_ratio_mapping(self):
        op = FakeOpener({("POST", "/v1/videos"): {"id": "v1"}})
        kvapi.create_video("KEY12345", "p", duration=25, ratio="1:1", model="muse-1", opener=op)
        body = op.requests[0][2]
        self.assertEqual((body["duration_seconds"], body["aspect_ratio"], body["model"]), (10, "16:9", "muse-1"))
        self.assertNotIn("images", body)

    def test_more_than_five_images_refused_before_sending(self):
        op = FakeOpener({})
        with self.assertRaises(muse_api.MuseAPIError) as ctx:
            kvapi.create_video("KEY12345", "p", [self.img] * 6, opener=op)
        self.assertTrue(ctx.exception.unsent)
        self.assertEqual(op.requests, [])

    def test_errors_map_to_kinds(self):
        cases = {401: ("auth", True), 402: ("quota", True), 429: ("quota", True), 400: ("rejected", True),
                 500: ("server", False)}
        for status, (kind, unsent) in cases.items():
            op = FakeOpener({("POST", "/v1/videos"): http_error(status, {"error": "x"})})
            with self.assertRaises(muse_api.MuseAPIError) as ctx:
                kvapi.create_video("KEY12345", "p", opener=op)
            self.assertEqual((ctx.exception.kind, ctx.exception.unsent), (kind, unsent), status)

    def test_wait_done_failed_and_download_without_api_key(self):
        op = FakeOpener({("GET", "/v1/videos/v1"): [{"status": "queued"}, {"status": "generating"},
                                                     {"status": "done", "download_url": CDN}],
                         ("GET", CDN): b"M" * 4096})
        seen = []
        kvapi.wait_video("KEY12345", "v1", opener=op, progress=lambda v, s: seen.append(s), sleep=lambda _s: None)
        self.assertEqual(seen, ["queued", "in_progress"])
        op.routes[("GET", "/v1/videos/v1")] = {"status": "done", "download_url": CDN}
        target = kvapi.download_video("KEY12345", "v1", self.dir / "out.mp4", opener=op)
        self.assertEqual(target.read_bytes(), b"M" * 4096)
        cdn = [r for r in op.requests if r[1] == CDN][0]
        self.assertNotIn("Authorization", cdn[3])  # không gửi khóa tới CDN
        op = FakeOpener({("GET", "/v1/videos/v2"): {"status": "failed", "error": "policy"}})
        with self.assertRaises(muse_api.MuseAPIError) as ctx:
            kvapi.wait_video("KEY12345", "v2", opener=op, sleep=lambda _s: None)
        self.assertIn("hoàn", str(ctx.exception))

    def test_image_generation_polls_and_downloads(self):
        url = "https://scontent.xx.fbcdn.net/img.png"
        op = FakeOpener({("POST", "/v1/images"): {"id": "i1", "status": "generating"},
                         ("GET", "/v1/images/i1"): [{"status": "generating"}, {"status": "done", "url": url}],
                         ("GET", url): PNG})
        data = kvapi.generate_image("KEY12345", "Master sheet", [self.img], "3:4", opener=op, sleep=lambda _s: None)
        self.assertEqual(data, PNG)
        body = op.requests[0][2]
        self.assertEqual((body["aspect_ratio"], body["model"], len(body["images"])), ("3:4", "muse-2", 1))

    def test_balance_check_and_base_url_validation(self):
        op = FakeOpener({("GET", "/v1/balance"): {"remaining_videos": 3, "remaining_videos_muse2": 12, "tier_name": "VIP"}})
        info = kvapi.check_key("KEY12345", opener=op)
        self.assertEqual(info["balance"]["remaining_videos_muse2"], 12)
        self.assertTrue(kvapi.base_ok("https://muse.careflow-demo.online"))
        for bad in ("http://x.com", "https://u:p@x.com", "https://x.com/v1", "ftp://x"):
            self.assertFalse(kvapi.base_ok(bad), bad)
        self.assertEqual(kvapi.clean_base("http://evil"), kvapi.BASE_URL)

    def test_client_dispatch(self):
        c = muse_api.client("kvapi", "muse-1", "")
        self.assertEqual((c.name, c.extra["model"], c.extra["base"]), ("KVAPI", "muse-1", kvapi.BASE_URL))
        self.assertEqual(muse_api.client("meta").name, "Meta Model API")
        self.assertEqual(muse_api.client("other").name, "KVAPI")


class KvapiEngineTests(unittest.TestCase):
    def test_engine_runs_video_through_kvapi(self):
        root = Path(tempfile.mkdtemp())
        store = Store(root / "queue.db")
        (root / "out").mkdir()
        store.save_setting("output_folder", str(root / "out"))
        store.save_setting("muse_method", "api")
        with store.connect() as db:
            db.execute("DELETE FROM accounts")
        store.enqueue(["Leopard walks at dawn."], 1, "a" * 32)
        op = FakeOpener({("POST", "/v1/videos"): {"id": "kv1", "status": "generating"},
                         ("GET", "/v1/videos/kv1"): {"status": "done", "download_url": CDN},
                         ("GET", CDN): b"V" * 5000})
        import urllib.request
        from unittest.mock import patch
        engine = Engine(store, root / "engine-data")
        engine.muse_key = lambda: "KEY12345"
        try:
            with patch.object(urllib.request, "urlopen", op), patch("time.sleep", lambda _s: None):
                job = store.claim_api(1)
                engine.work_api(job, str(root / "out"))
        finally:
            engine.shutdown()
        with store.connect() as db:
            row = db.execute("SELECT status,source_url,error FROM jobs WHERE id=?", (job["id"],)).fetchone()
        self.assertEqual((row["status"], row["source_url"]), ("done", "muse-api:kv1"), row["error"])
        self.assertEqual(op.requests[0][2]["model"], "muse-2")


if __name__ == "__main__":
    unittest.main()
