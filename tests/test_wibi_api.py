import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from runner import muse_api, wibi_api
from tests.test_sangtao_api import FakeResponse


class WibiTests(unittest.TestCase):
    def test_video_upload_poll_download(self):
        requests = []
        statuses = iter(["queued", "running", "succeeded", "succeeded"])

        def opener(req, timeout=None):
            requests.append(req)
            if req.full_url.endswith("/v1/uploads"):
                return FakeResponse(b'{"id":"upload-1"}')
            if req.get_method() == "POST":
                body = json.loads(req.data)
                self.assertEqual(body["references"], [{"role": "reference", "uploadId": "upload-1"}])
                self.assertEqual(body["output"]["durationS"], 8)
                self.assertEqual(body["model"], "muse-video")
                self.assertTrue(req.get_header("Idempotency-key"))
                return FakeResponse(b'{"id":"job-1"}')
            if req.full_url.startswith(wibi_api.BASE_URL):
                return FakeResponse(json.dumps({"status": next(statuses), "outputs": [
                    {"kind": "video", "url": "https://media.example/video.mp4"}]}).encode())
            self.assertIsNone(req.get_header("Authorization"))
            return FakeResponse(b"v" * 2048)

        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "ref.png"
            image.write_bytes(b"image")
            job = wibi_api.create_video("key", "@Image1 walking", [image], "8s", opener=opener)
            wibi_api.wait_video("key", job["id"], opener=opener, sleep=lambda _: None)
            target = wibi_api.download_video("key", job["id"], Path(folder) / "video.mp4", opener=opener)
            self.assertEqual(target.stat().st_size, 2048)

    def test_submit_uncertainty_and_quota(self):
        for status, code, unsent in [(503, "unavailable", False), (429, "too_many_in_flight", True),
                                     (503, "maintenance", True), (503, "model_unavailable", True)]:
            def opener(req, timeout=None):
                raise urllib.error.HTTPError(req.full_url, status, "error", {},
                                             io.BytesIO(json.dumps({"error": {"code": code}}).encode()))
            with self.assertRaises(muse_api.MuseAPIError) as raised:
                wibi_api.create_video("key", "prompt", opener=opener)
            self.assertEqual(raised.exception.unsent, unsent)
            self.assertEqual(raised.exception.code, code)
            with self.assertRaises(muse_api.MuseAPIError) as poll:
                wibi_api.wait_video("key", "paid", opener=opener, timeout=0)
            self.assertFalse(poll.exception.unsent)

    def test_failed_and_stopped_jobs(self):
        def opener(req, timeout=None):
            return FakeResponse(b'{"status":"failed","error":{"code":"blocked"}}')
        with self.assertRaises(muse_api.MuseAPIError) as raised:
            wibi_api.wait_video("key", "job", opener=opener)
        self.assertEqual(raised.exception.code, "blocked")
        with self.assertRaises(muse_api.MuseAPIError) as raised:
            wibi_api.wait_video("key", "job", stop=lambda: True)
        self.assertFalse(raised.exception.unsent)

    def test_image_and_balance(self):
        def opener(req, timeout=None):
            if req.full_url.endswith("/v1/me"):
                return FakeResponse(b'{"creditBalance":42}')
            if req.get_method() == "POST":
                self.assertEqual(json.loads(req.data)["model"], "muse-image")
                return FakeResponse(b'{"id":"image-job"}')
            if req.full_url.startswith(wibi_api.BASE_URL):
                return FakeResponse(b'{"status":"succeeded","outputs":[{"kind":"image","url":"https://media.example/img.png"}]}')
            return FakeResponse(b"png data")
        self.assertEqual(wibi_api.generate_image("key", "prompt", opener=opener), b"png data")
        self.assertEqual(wibi_api.check_key("key", opener=opener)["balance"]["credits"], 42)

    def test_dispatch_and_key_isolation(self):
        self.assertIs(muse_api.client("wibi").module, wibi_api)
        self.assertEqual(muse_api.record_for("wibi"), "_wibi_api")
        self.assertIn("wibi", dict(muse_api.CHOICES))
