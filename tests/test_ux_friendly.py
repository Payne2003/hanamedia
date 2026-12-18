"""Thông báo dễ hiểu + hỏi lại trước khi xóa: lỗi mất kết nối / lỗi máy chủ nói rõ cách xử lý,
thông báo lỗi bấm để đóng và chép được, các nút xóa khó lấy lại phải hỏi lại trước."""
import importlib.util
import os
import socket
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

HAS_QT = importlib.util.find_spec("PySide6") is not None
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Empty500(BaseHTTPRequestHandler):
    def do_GET(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self.send_response(500)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    do_POST = do_GET

    def log_message(self, *_a):
        pass


@unittest.skipUnless(HAS_QT, "cần PySide6")
class FriendlyApiErrors(unittest.TestCase):
    def test_offline_message_has_no_technical_text_and_says_what_to_do(self):
        from hanaqt.api import ApiClient, ApiError
        from hanaqt.api import offline_message
        self.assertIn("Không kết nối được bộ chạy HanaMedia", offline_message(ConnectionRefusedError(10061, "refused")))
        # Windows thử lại kết nối tới cổng đóng ~2 giây nên có thể ra câu «quá lâu»: câu nào cũng phải dễ hiểu
        client = ApiClient(f"http://127.0.0.1:{free_port()}", timeout=2)
        with self.assertRaises(ApiError) as caught:
            client.get("/api/state")
        text = str(caught.exception)
        self.assertIn("bộ chạy HanaMedia", text.replace("Bộ", "bộ"))
        self.assertIn("mở lại ứng dụng", text)
        for raw in ("urlopen", "WinError", "Errno", "refused", "timed out"):
            self.assertNotIn(raw, text)

    def test_timeout_has_its_own_message(self):
        from hanaqt.api import offline_message
        self.assertIn("quá lâu", offline_message(TimeoutError("timed out")))
        self.assertIn("quá lâu", offline_message(OSError("The read operation timed out")))

    def test_server_error_without_message_explains_and_suggests_retry(self):
        from hanaqt.api import ApiClient, ApiError
        server = HTTPServer(("127.0.0.1", 0), _Empty500)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        client = ApiClient(f"http://127.0.0.1:{server.server_port}", timeout=5)
        for call in (lambda: client.get("/x"), lambda: client.post("/x", {}, retry=False), lambda: client.get_bytes("/x")):
            with self.assertRaises(ApiError) as caught:
                call()
            text = str(caught.exception)
            self.assertNotIn("Yêu cầu thất bại", text)
            self.assertNotEqual(text, "Lỗi 500")
            self.assertIn("mã 500", text)
            self.assertIn("Thử lại", text)
            self.assertEqual(caught.exception.status, 500)

    def test_connection_dropped_while_reading_error_body_still_gives_status_message(self):
        from hanaqt import api
        error = api.urllib.error.HTTPError("http://x", 500, "err", {}, None)
        with mock.patch.object(error, "read", side_effect=ConnectionResetError(54, "reset")), \
                mock.patch.object(api.urllib.request.OpenerDirector, "open", side_effect=error):
            client = api.ApiClient("http://127.0.0.1:9", timeout=2)
            with self.assertRaises(api.ApiError) as caught:
                client.post("/x", {}, retry=False)
        self.assertIn("mã 500", str(caught.exception))

    def test_status_messages(self):
        from hanaqt.api import status_message
        self.assertIn("Tải lại", status_message(404))
        self.assertIn("hết hạn", status_message(403))
        self.assertIn("mã 422", status_message(422))


@unittest.skipUnless(HAS_QT, "cần PySide6")
class ToastAndConfirms(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_toast_click_closes_and_text_is_selectable(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QWidget
        from hanaqt.widgets import Toast
        host = QWidget()
        host.resize(900, 600)
        toast = Toast(host)
        toast.show_message("Bộ chạy gặp lỗi", error=True)
        self.assertTrue(toast.isVisible() or not host.isVisible())
        self.assertTrue(toast.text.textInteractionFlags() & Qt.TextSelectableByMouse)
        host.show()
        toast.show_message("Bộ chạy gặp lỗi", error=True)
        self.assertTrue(toast.isVisible())
        QTest.mouseClick(toast, Qt.LeftButton, pos=QPoint(4, 4))
        self.assertFalse(toast.isVisible())
        self.assertFalse(toast.timer.isActive())
        host.close()

    def test_toast_long_errors_stay_longer_with_cap(self):
        from hanaqt.widgets import Toast
        self.assertEqual(Toast.duration("ok"), 5500)
        self.assertEqual(Toast.duration("lỗi", error=True), 12000)
        self.assertGreater(Toast.duration("x" * 200, error=True), 12000)
        self.assertEqual(Toast.duration("x" * 5000, error=True), 30000)

    def test_delete_failed_proxies_asks_first(self):
        from hanaqt.pages import accounts
        page = types.SimpleNamespace(post=mock.Mock())
        fake = types.SimpleNamespace(page=page)
        with mock.patch.object(accounts, "confirm", return_value=False) as asked:
            accounts.BulkProxyDialog.delete_failed(fake)
        asked.assert_called_once()
        page.post.assert_not_called()
        with mock.patch.object(accounts, "confirm", return_value=True):
            accounts.BulkProxyDialog.delete_failed(fake)
        self.assertEqual(page.post.call_args[0][0], "/api/proxies/delete-failed")

    def test_remove_saved_google_key_asks_first(self):
        from hanaqt.pages import settings
        fake = types.SimpleNamespace(call=mock.Mock(), veo_method=mock.Mock(currentData=lambda: "api_key"))
        with mock.patch.object(settings, "confirm", return_value=False) as asked:
            settings.SettingsPage.remove_veo(fake)
        asked.assert_called_once()
        fake.call.assert_not_called()
        with mock.patch.object(settings, "confirm", return_value=True):
            settings.SettingsPage.remove_veo(fake)
        fake.call.assert_called_once()


if __name__ == "__main__":
    unittest.main()
