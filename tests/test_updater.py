"""Tự cập nhật: tìm bản mới qua trang github.com/<kho>/releases/latest (không dùng API bị giới hạn), tải bộ cài có
kiểm tra SHA-256, không cài khi đang có tác vụ chạy; chạy bộ cài rồi tắt app; nhật ký từng bước."""
import hashlib
import io
import shutil
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path

from runner.updater import Updater, newer, parse_version

REPO = "Owner/app"
BASE = f"https://github.com/{REPO}/releases"
BODY = b"MZ fake installer " * 1000


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url
        self.headers = {"Content-Length": str(len(data))}

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.files, self.redirect, self.seen = {}, {}, []
        self.launched, self.exited, self.busy = [], [], False

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def opener(self, url, timeout=20, headers=None):
        self.seen.append(url)
        final = self.redirect.get(url, url)
        if final not in self.files:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return Response(self.files[final], final)

    def publish(self, tag="v1.1.60", payload=BODY, sha=True, api_digest=None):
        self.redirect[f"{BASE}/latest"] = f"{BASE}/tag/{tag}"
        self.files[f"{BASE}/tag/{tag}"] = b"<html>"
        name = f"HanaMedia-Setup-{tag.lstrip('v')}.exe"
        self.files[f"{BASE}/download/{tag}/{name}"] = payload
        if sha:
            self.files[f"{BASE}/download/{tag}/{name}.sha256"] = f"{hashlib.sha256(BODY).hexdigest()}  {name}".encode()
        if api_digest:
            self.files[f"https://api.github.com/repos/{REPO}/releases/tags/{tag}"] = (
                '{"assets":[{"name":"%s","digest":"sha256:%s"}]}' % (name, api_digest)).encode()

    def make(self, opener=None, curl=None):
        u = Updater(self.root, busy=lambda: self.busy, exit_app=lambda: self.exited.append(1), repo=REPO,
                    opener=opener or self.opener, launcher=lambda path: self.launched.append(Path(path)),
                    sleep=lambda s: None, curl=curl or self.no_curl)
        u.state["supported"] = True
        u.state["manual"] = False  # luồng Windows: tải bộ cài và tự cài (macOS kiểm tra riêng bên dưới)
        return u

    @staticmethod
    def no_curl(*args, **kwargs):
        raise OSError("Máy không có curl.exe")

    def wait(self, u):
        for _ in range(200):
            if self.exited or u.status()["phase"] == "error":
                break
            time.sleep(0.02)

    def test_versions(self):
        self.assertEqual(parse_version("v1.1.45"), (1, 1, 45))
        self.assertTrue(newer("v1.1.45", "1.0.1"))
        self.assertTrue(newer("1.1.10", "1.1.9"))
        self.assertFalse(newer("1.1", "1.1.0"))
        self.assertFalse(newer("v1.0.1", "1.0.1"))
        self.assertFalse(newer("bad", "1.0.1"))

    def test_check_without_github_api_then_install(self):
        self.publish()
        u = self.make()
        status = u.check()
        self.assertEqual((status["available"], status["latest"], status["error"]), (True, "1.1.60", ""))
        self.assertFalse(any("api.github.com" in url for url in self.seen))  # không đụng API bị giới hạn
        u.start_install()
        self.wait(u)
        self.assertEqual(u.status()["phase"], "installing")
        self.assertEqual(self.launched[0].read_bytes(), BODY)
        self.assertEqual(self.exited, [1])
        u.clean_old()
        self.assertEqual([p.name for p in (self.root / "updates").iterdir()], ["pending.json"])
        again = Updater(self.root, repo=REPO, opener=self.opener)  # mở lại mà vẫn là bản cũ
        self.assertEqual(again.status()["phase"], "error")
        self.assertIn("chưa thành công", again.status()["error"])
        log = (self.root / "logs" / "update.log").read_text(encoding="utf-8")
        for step in ("bản mới nhất v1.1.60", "Đã tải và kiểm tra SHA-256", "Đã chạy bộ cài", "cài không thành công"):
            self.assertIn(step, log)

    def test_old_release_without_sha_file_uses_api_digest(self):
        self.publish(sha=False, api_digest=hashlib.sha256(BODY).hexdigest())
        u = self.make()
        u.check()
        self.assertTrue(u.asset["digest"].startswith("sha256:"))

    def test_tampered_download_is_rejected(self):
        self.publish(payload=b"evil" * 10)
        u = self.make()
        u.check()
        u.start_install()
        self.wait(u)
        self.assertIn("mã kiểm tra", u.status()["error"])
        self.assertEqual(self.launched, [])

    def test_same_version_busy_and_unsupported(self):
        self.publish(tag="v1.0.1")
        self.assertFalse(self.make().check()["available"])
        self.publish()
        u = self.make()
        u.check()
        self.busy = True
        with self.assertRaisesRegex(ValueError, "tác vụ chạy"):
            u.start_install()
        self.busy = False
        u.state["supported"] = False
        with self.assertRaisesRegex(ValueError, "Windows"):
            u.start_install()

    def test_no_release_yet(self):
        self.files[f"{BASE}/latest"] = b"<html>"  # không chuyển tới /tag/
        u = Updater(self.root, repo=REPO, opener=self.opener)
        self.assertIn("Chưa có bản phát hành", u.check()["error"])


    def test_mac_update_opens_download_page_instead_of_installing(self):
        from unittest.mock import patch
        self.publish()
        u = self.make()
        u.state["manual"] = True
        u.check()
        with patch("webbrowser.open") as opened:
            status = u.start_install()
        opened.assert_called_once_with(f"https://github.com/{REPO}/releases/latest")
        self.assertEqual(status["phase"], "idle")
        self.assertEqual(self.launched, [])  # không tải/chạy bộ cài Windows trên Mac

    # ---- VPN / đổi mạng --------------------------------------------------------------------------------------------
    def test_network_drop_during_check_is_retried(self):
        self.publish()
        failures = [2]

        def flaky(url, timeout=20, headers=None):
            if failures[0]:
                failures[0] -= 1
                raise urllib.error.URLError(ConnectionResetError("VPN vừa đổi"))
            return self.opener(url, timeout)
        status = self.make(flaky).check()
        self.assertTrue(status["available"])
        self.assertFalse(status["error"])

    def test_download_resumes_after_connection_drop(self):
        self.publish()
        u = self.make()
        u.check()
        url = u.asset["browser_download_url"]
        calls = []

        def dropping(request_url, timeout=20, headers=None):
            calls.append(headers)
            if request_url != url:
                return self.opener(request_url, timeout)
            if not headers:
                response = Response(BODY[:5000], url)
                response.headers = {"Content-Length": str(len(BODY))}  # mạng rớt giữa chừng
                return response
            start = int(headers["Range"].split("=")[1].rstrip("-"))
            response = Response(BODY[start:], url)
            response.status = 206
            return response
        u.opener = dropping
        installer = u.download()
        self.assertEqual(installer.read_bytes(), BODY)
        self.assertEqual(calls, [None, {"Range": "bytes=5000-"}])

    def test_windows_curl_is_used_when_python_cannot_connect(self):
        self.publish()
        tag, name = "v1.1.60", "HanaMedia-Setup-1.1.60.exe"
        used = []

        def offline(url, timeout=20, headers=None):
            raise urllib.error.URLError(TimeoutError("timed out"))

        def curl(url, target, timeout=60, resume=False):
            used.append(url)
            final = self.redirect.get(url, url)
            Path(target).write_bytes(self.files[final])
            return final
        u = self.make(offline, curl)
        status = u.check()
        self.assertTrue(status["available"], status)
        self.assertTrue(u.asset["digest"].startswith("sha256:"))
        self.assertEqual(u.download().read_bytes(), BODY)
        self.assertIn(f"{BASE}/download/{tag}/{name}", used)
        self.assertIn("curl.exe", (self.root / "logs" / "update.log").read_text(encoding="utf-8"))

    def test_curl_download_with_wrong_hash_is_not_installed(self):
        self.publish(payload=b"MZ tampered")

        def offline(url, timeout=20, headers=None):
            raise urllib.error.URLError(TimeoutError("timed out"))

        def curl(url, target, timeout=60, resume=False):
            final = self.redirect.get(url, url)
            Path(target).write_bytes(self.files[final])
            return final
        u = self.make(offline, curl)
        u.check()
        with self.assertRaisesRegex(ValueError, "không khớp"):
            u.download()
        self.assertFalse(list((self.root / "updates").glob("*.exe")))

    def test_offline_without_curl_explains_vpn(self):
        def offline(url, timeout=20, headers=None):
            raise urllib.error.URLError(TimeoutError("timed out"))
        status = self.make(offline).check()
        self.assertFalse(status["available"])
        self.assertIn("VPN", status["error"])


if __name__ == "__main__":
    unittest.main()


class FallbackTests(UpdaterTests):
    def test_web_blocked_falls_back_to_api(self):
        self.publish(tag="v1.1.70")
        del self.redirect[f"{BASE}/latest"]  # trang web bị chặn / lỗi
        self.files[f"https://api.github.com/repos/{REPO}/releases/latest"] = b'{"tag_name":"v1.1.70"}'
        status = self.make().check()
        self.assertEqual((status["latest"], status["available"]), ("1.1.70", True))

    def test_check_clears_stale_error_phase_and_banner_never_shows_blank_error(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from hanaqt.app import MainWindow
        from hanaqt.api import ApiClient
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication, QMessageBox

        self.publish(tag="v1.1.80")
        u = self.make()
        u.set(phase="error", error="Lần cập nhật trước lỗi")
        status = u.check()
        self.assertEqual(status["phase"], "idle")
        self.assertEqual(status["error"], "")
        self.assertTrue(status["available"])

        app = QApplication.instance() or QApplication([])
        assert app is not None
        win = MainWindow(ApiClient("http://127.0.0.1:8765"))
        try:
            win._render_update({
                "app_version": "1.1.70",
                "update": {"supported": True, "available": True, "latest": "1.1.80", "phase": "error", "error": ""},
            })
            txt = win.update_banner.label.text()
            self.assertNotIn("Cập nhật lỗi:", txt)
            self.assertIn("Có bản mới 1.1.80", txt)
        finally:
            win.timer.stop()
            win.feature_timer.stop()
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                win.close()
            win.deleteLater()

    def test_curl_resume_failure_retries_cleanly_without_resume(self):
        self.publish()
        u = self.make()
        u.check()
        url = u.asset["browser_download_url"]
        calls = []

        def flaky_opener(request_url, timeout=20, headers=None):
            if request_url != url:
                return self.opener(request_url, timeout)
            raise urllib.error.URLError(ConnectionResetError("drop"))

        def curl_with_resume_error(target_url, target, timeout=60, resume=False):
            calls.append(resume)
            if resume:
                raise OSError("curl mã 33: HTTP server doesn't seem to support byte ranges")
            Path(target).write_bytes(BODY)
            return target_url

        u.opener = flaky_opener
        u.curl = curl_with_resume_error
        # Simulate pre-existing partial chunk before curl fallback
        part = self.root / "updates" / (u.asset["name"] + ".part")
        part.parent.mkdir(parents=True, exist_ok=True)

        def drop_then_fail(request_url, timeout=20, headers=None):
            if not headers:
                r = Response(BODY[:1000], url)
                r.headers = {"Content-Length": str(len(BODY))}
                return r
            raise urllib.error.URLError(ConnectionResetError("drop2"))

        u.opener = drop_then_fail
        installer = u.download()
        self.assertEqual(installer.read_bytes(), BODY)
        self.assertEqual(calls, [True, False])

    def test_curl_digest_creates_missing_dir_and_parses_tag_url(self):
        from runner.updater import _tag_from_url

        tag, name = "v1.1.60", "HanaMedia-Setup-1.1.60.exe"
        expected_sha = hashlib.sha256(BODY).hexdigest()
        updates_dir = self.root / "updates"
        self.assertFalse(updates_dir.exists())

        def curl(url, target, timeout=60, resume=False):
            target_path = Path(target)
            if not target_path.parent.is_dir():
                raise OSError(f"missing parent dir: {target_path.parent}")
            target_path.write_text(f"{expected_sha}  {name}\n", encoding="ascii")
            return url

        u = self.make(curl=curl)
        self.assertEqual(u.curl_digest(BASE, tag, name), f"sha256:{expected_sha}")
        self.assertTrue(updates_dir.is_dir())
        self.assertEqual(_tag_from_url(f"{BASE}/tag/{tag}/?from=latest#notes"), tag)
        self.assertEqual(_tag_from_url("https://github.com/Payne2003/hanamedia/releases"), "")

    def test_installer_force_close_and_inno_setup_wait(self):
        from unittest import mock

        u = self.make()
        installer = self.root / "updates" / "HanaMedia-Setup-1.1.60.exe"
        with mock.patch("runner.updater.subprocess.Popen") as popen:
            u.launch_installer(installer)
        cmd = popen.call_args.args[0]
        for flag in ("/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                     "/FORCECLOSEAPPLICATIONS", "/RELAUNCH=1"):
            self.assertIn(flag, cmd)

        iss = (Path(__file__).resolve().parent.parent / "packaging" / "HanaMedia.iss").read_text(encoding="utf-8")
        self.assertIn("CloseApplications=force", iss)
        self.assertIn("function PrepareToInstall", iss)
        self.assertIn("taskkill.exe", iss)
        self.assertIn("HanaMedia.exe", iss)


class WhatsNewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_release_notes_store_and_http_dismiss(self):
        import json
        import threading
        import urllib.request
        from unittest.mock import patch

        import app as backend
        from runner import paths
        from runner.release_notes import CURRENT_RELEASE, LATEST_RELEASE_ID, mark_whats_new_seen, whats_new_payload
        from runner.store import Store

        store = Store(self.root / "state.db")
        first = whats_new_payload(store, "2.0.516")
        self.assertEqual(first["id"], LATEST_RELEASE_ID)
        self.assertEqual(first["version"], "2.0.516")
        self.assertTrue(first["unseen"])
        self.assertGreaterEqual(len(first["items"]), 2)
        for item in first["items"]:
            self.assertTrue(item.get("title"))
            self.assertTrue(item.get("steps"))

        mark_whats_new_seen(store, LATEST_RELEASE_ID)
        second = whats_new_payload(store, "2.0.516")
        self.assertFalse(second["unseen"])

        srv_dir = self.root / "srv"
        with patch.object(backend, "DATA", srv_dir), patch.object(paths, "data_root", return_value=srv_dir):
            server, engine, instance = backend.start_runner(0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                def req(method, path, body=None):
                    headers = {"Origin": server.origin, "X-Runner-Key": server.secret}
                    data = None
                    if body is not None:
                        data = json.dumps(body).encode("utf-8")
                        headers["Content-Type"] = "application/json"
                    r = urllib.request.Request(server.origin + path, data=data, headers=headers, method=method)
                    with urllib.request.urlopen(r, timeout=5) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                state = req("GET", "/api/state")
                self.assertTrue(state["whats_new"]["unseen"])
                self.assertEqual(state["whats_new"]["id"], CURRENT_RELEASE["id"])

                res = req("POST", "/api/whats-new/dismiss", {"id": CURRENT_RELEASE["id"]})
                self.assertTrue(res["ok"])
                self.assertEqual(res["id"], CURRENT_RELEASE["id"])

                state2 = req("GET", "/api/state")
                self.assertFalse(state2["whats_new"]["unseen"])
            finally:
                server.shutdown()
                backend.stop_runner(server, engine, instance, wait=5)

    def test_whats_new_dialog_builds_and_navigates(self):
        import os
        from unittest.mock import patch
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QMessageBox
        from hanaqt.api import ApiClient
        from hanaqt.app import MainWindow, WhatsNewDialog
        from runner.release_notes import CURRENT_RELEASE

        app = QApplication.instance() or QApplication([])
        assert app is not None
        win = MainWindow(ApiClient("http://127.0.0.1:8765"))
        try:
            navigated = []
            dismissed = []
            dlg = WhatsNewDialog(
                win,
                dict(CURRENT_RELEASE, version="2.0.516"),
                on_navigate=navigated.append,
                on_dismiss=dismissed.append,
            )
            self.assertEqual(len(dlg.item_cards), len(CURRENT_RELEASE["items"]))
            dlg._jump("accounts")
            self.assertEqual(navigated, ["accounts"])
            self.assertEqual(dismissed, [CURRENT_RELEASE["id"]])
            dlg.close()

            # Button in Settings -> open_whats_new(force=True)
            opened = win.open_whats_new(force=True)
            self.assertIsNotNone(opened)
            opened.close()
        finally:
            win.timer.stop()
            win.feature_timer.stop()
            if hasattr(win, "events"):
                win.events.stop()
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                win.close()
            win.deleteLater()


class MultiNicheGuideTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_niche_guide_defaults_persistence_and_http_api(self):
        import json
        import threading
        import urllib.request
        from unittest.mock import patch

        import app as backend
        from runner import paths
        from runner.niche_guides import DEFAULT_NICHE_ID, NICHE_GUIDES, niche_guide_payload, save_niche_guide_pref
        from runner.store import Store

        store = Store(self.root / "state.db")
        payload = niche_guide_payload(store)
        self.assertTrue(payload["show_on_startup"])
        self.assertEqual(payload["default_niche"], DEFAULT_NICHE_ID)
        self.assertGreaterEqual(len(payload["niches"]), 4)
        dv = next(n for n in NICHE_GUIDES if n["id"] == "dong-vat")
        self.assertIn("Ngách Động Vật", dv["tab_label"])
        self.assertTrue(any("NotebookLM" in (s.get("copy_label") or "") for s in dv["sections"]))
        self.assertTrue(any("Envato" in (s.get("title") or "") for s in dv["sections"]))
        self.assertTrue(any("AI33" in (s.get("title") or "") for s in dv["sections"]))
        # Must never contain leaked credentials from source screenshots
        raw_dump = json.dumps(NICHE_GUIDES, ensure_ascii=False)
        self.assertNotIn("85.195.81.167", raw_dump)
        self.assertNotIn("toan59.site", raw_dump)
        # Proxy setup must point to Tài khoản Muse -> Proxy hàng loạt -> Chạy theo lượt (not Cài đặt, không còn Tự xoay Pool)
        self.assertIn("Proxy hàng loạt", raw_dump)
        self.assertIn("Chạy theo lượt", raw_dump)
        self.assertNotIn("Tự xoay Pool", raw_dump)
        self.assertNotIn("Lưu proxy", raw_dump)
        self.assertNotIn("Mở Cài đặt (Proxy)", raw_dump)

        updated = save_niche_guide_pref(store, show_on_startup=False, last_niche="shorts-reels")
        self.assertFalse(updated["show_on_startup"])
        self.assertEqual(updated["default_niche"], "shorts-reels")

        srv_dir = self.root / "srv"
        with patch.object(backend, "DATA", srv_dir), patch.object(paths, "data_root", return_value=srv_dir):
            server, engine, instance = backend.start_runner(0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                def req(method, path, body=None):
                    headers = {"Origin": server.origin, "X-Runner-Key": server.secret}
                    data = None
                    if body is not None:
                        data = json.dumps(body).encode("utf-8")
                        headers["Content-Type"] = "application/json"
                    r = urllib.request.Request(server.origin + path, data=data, headers=headers, method=method)
                    with urllib.request.urlopen(r, timeout=5) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                st = req("GET", "/api/state")
                self.assertTrue(st["niche_guide"]["show_on_startup"])
                self.assertEqual(st["niche_guide"]["default_niche"], "dong-vat")

                res = req("POST", "/api/settings/niche-guide", {"show_on_startup": False, "last_niche": "tai-lieu"})
                self.assertTrue(res["ok"])
                self.assertFalse(res["show_on_startup"])
                self.assertEqual(res["default_niche"], "tai-lieu")

                st2 = req("GET", "/api/state")
                self.assertFalse(st2["niche_guide"]["show_on_startup"])
                self.assertEqual(st2["niche_guide"]["default_niche"], "tai-lieu")
            finally:
                server.shutdown()
                backend.stop_runner(server, engine, instance, wait=5)

    def test_multi_niche_guide_dialog_switches_tabs_copies_and_navigates(self):
        import os
        from unittest.mock import patch
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QMessageBox
        from hanaqt.api import ApiClient
        from hanaqt.app import MainWindow
        from hanaqt.guide_dialog import MultiNicheGuideDialog
        from runner.niche_guides import DEFAULT_NICHE_ID, NICHE_GUIDES
        from runner.release_notes import CURRENT_RELEASE

        app = QApplication.instance() or QApplication([])
        assert app is not None
        win = MainWindow(ApiClient("http://127.0.0.1:8765"))
        try:
            navigated = []
            prefs_saved = []
            toasts = []
            wn_opened = []
            dlg = MultiNicheGuideDialog(
                win,
                {"show_on_startup": True, "default_niche": DEFAULT_NICHE_ID, "niches": NICHE_GUIDES},
                app_version="2.0.519",
                whats_new=dict(CURRENT_RELEASE, unseen=True),
                on_navigate=navigated.append,
                on_pref_change=lambda **kw: prefs_saved.append(kw),
                on_open_whats_new=lambda: wn_opened.append(True),
                on_toast=toasts.append,
            )
            self.assertIsNotNone(dlg.whats_new_banner)
            self.assertTrue(dlg.show_startup_cb.isChecked())
            self.assertGreaterEqual(len(dlg.section_cards), 5)

            dlg.select_niche("shorts-reels")
            self.assertEqual(dlg.current_niche_id, "shorts-reels")
            self.assertTrue(any(p.get("last_niche") == "shorts-reels" for p in prefs_saved))

            dlg._copy_snippet("sample prompt", "NotebookLM")
            self.assertTrue(toasts)

            dlg._open_whats_new()
            self.assertEqual(wn_opened, [True])

            dlg._jump("studio")
            self.assertEqual(navigated, ["studio"])
            dlg.close()

            # MainWindow quick open button
            opened = win.open_niche_guide(force=True)
            self.assertIsNotNone(opened)
            opened.close()
        finally:
            win.timer.stop()
            win.feature_timer.stop()
            if hasattr(win, "events"):
                win.events.stop()
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                win.close()
            win.deleteLater()


