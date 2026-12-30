"""WIBI và các lỗi nhỏ sửa cùng đợt: không trừ tiền hai lần, không mất video đã trả tiền."""
import http.client
import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from runner import muse_api, wibi_api
from runner.engine import Engine
from tests.test_sangtao_api import FakeResponse

DONE = {"status": "succeeded", "outputs": [{"kind": "video", "url": "https://media.example/v.mp4"},
                                           {"kind": "image", "url": "https://media.example/i.png"}]}


def http_error(req, status, code="busy"):
    return urllib.error.HTTPError(req.full_url, status, "x", {}, io.BytesIO(json.dumps({"error": {"code": code}}).encode()))


class WibiPaidJobTests(unittest.TestCase):
    def test_busy_or_offline_while_waiting_keeps_the_paid_job(self):
        steps = [429, 503, "offline", DONE]

        def opener(req, timeout=None):
            step = steps.pop(0)
            if step == "offline":
                raise http.client.IncompleteRead(b"")
            if isinstance(step, int):
                raise http_error(req, step)
            return FakeResponse(json.dumps(step).encode())
        self.assertEqual(wibi_api.wait_video("k", "job", opener=opener, sleep=lambda _: None)["status"], "succeeded")

    def test_errors_after_submit_are_never_reported_as_unsent(self):
        def opener(req, timeout=None):
            raise http_error(req, 401)
        for call in (lambda: wibi_api.wait_video("k", "job", opener=opener),
                     lambda: wibi_api.download_video("k", "job", "x.mp4", opener=opener)):
            with self.assertRaises(muse_api.MuseAPIError) as raised:
                call()
            self.assertFalse(raised.exception.unsent)  # unsent=True: bộ chạy gửi lại và trừ tiền lần hai

    def test_dropped_download_is_retried(self):
        files = [urllib.error.URLError("rớt mạng"), FakeResponse(b"v" * 2048)]

        def opener(req, timeout=None):
            if req.full_url.startswith(wibi_api.BASE_URL):
                return FakeResponse(json.dumps(DONE).encode())
            step = files.pop(0)
            if isinstance(step, Exception):
                raise step
            return step
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(muse_api, "RETRY_WAITS", (0, 0)):
            target = wibi_api.download_video("k", "job", Path(folder) / "v.mp4", opener=opener)
            self.assertEqual(target.stat().st_size, 2048)

    def test_out_of_credit_is_clear_and_rests_longer(self):
        def opener(req, timeout=None):
            raise http_error(req, 402, "insufficient_credits")
        with self.assertRaises(muse_api.MuseAPIError) as raised:
            wibi_api.create_video("k", "p", opener=opener)
        self.assertTrue(raised.exception.unsent)
        self.assertIn("Hết Credit", str(raised.exception))
        self.assertGreater(Engine.quota_wait(raised.exception), Engine.quota_wait(SimpleNamespace(status=429)))

    def test_text_balance_does_not_break_the_settings_page(self):
        for raw, shown in (("1250", 1250), (12.5, 12.5), (None, None)):
            result = wibi_api.check_key("k", opener=lambda req, timeout=None: FakeResponse(
                json.dumps({"creditBalance": raw}).encode()))
            self.assertEqual(result["balance"]["credits"], shown)


class ClaimAspectTests(unittest.TestCase):
    def test_portrait_project_runs_portrait(self):
        from runner.claim_studio.flow_driver import FlowClaimDriver
        from runner.claim_studio.service import ClaimStudioService
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "du_an.json").write_text('{"ti_le": "9:16"}', encoding="utf-8")
            self.assertEqual(ClaimStudioService._aspect(Path(folder)), "9:16")
        driver = SimpleNamespace(driver=SimpleNamespace(execute_script=lambda _js: "Nano Banana 2.1 crop_9_16 x1"))
        self.assertTrue(FlowClaimDriver._settings_match(driver, "9:16"))
        self.assertFalse(FlowClaimDriver._settings_match(driver, "16:9"))


try:
    import PySide6  # noqa: F401
    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, "cần PySide6")
class ReferencePageTests(unittest.TestCase):
    def test_image_studio_is_usable_without_a_project(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from hanaqt.pages.references import ReferencesPage
        page = mock.MagicMock(projects=[], project_id="")
        page.project_box.findData.return_value = -1
        ReferencesPage.apply_projects(page, [])
        page.stack.setVisible.assert_called_with(True)
        page.show_tab.assert_called_with("studio")


if __name__ == "__main__":
    unittest.main()
