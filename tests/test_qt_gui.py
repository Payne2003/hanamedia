"""Kiểm thử giao diện Qt (hanaqt/): hàm phụ trợ + smoke mở mọi trang trên backend thật với dữ liệu tạm.

Smoke chạy ở tiến trình con (QT_QPA_PLATFORM=offscreen, HOME tạm): không gọi AI / Muse, không gửi câu hỏi hỗ trợ,
không tạo video. Bỏ qua khi máy không cài PySide6.
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HAS_QT = importlib.util.find_spec("PySide6") is not None

SMOKE = textwrap.dedent(r'''
    import os, sys, threading, traceback
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, sys.argv[1]); os.chdir(sys.argv[1])
    errors = []
    sys.excepthook = lambda t, v, tb: errors.append("".join(traceback.format_exception(t, v, tb)))
    import app as backend
    server, engine, instance = backend.start_runner(port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from hanaqt.api import ApiClient
    from hanaqt.app import MainWindow
    qapp = QApplication(sys.argv)
    w = MainWindow(ApiClient(server.origin), "HANA MEDIA test", os.path.join(sys.argv[1], "web", "logo.png"))
    w.resize(1500, 950); w.show()
    keys = list(w.pages)
    def step(i=0):
        if i == len(keys):
            from hanaqt.support import SupportDialog
            d = SupportDialog(w); d.show()
            sk = w.pages["skills"]; w.show_page("skills")
            from hanaqt.pages.skills import TABS
            tabs = [k for k, _ in TABS]
            def tab(j=0):
                if j == len(tabs):
                    d.close(); print("PAGES", ",".join(keys)); qapp.exit(0); return
                sk._tab_clicked(tabs[j]); QTimer.singleShot(700, lambda: tab(j + 1))
            QTimer.singleShot(500, tab)
            return
        w.show_page(keys[i]); QTimer.singleShot(900, lambda: step(i + 1))
    QTimer.singleShot(2000, step)
    QTimer.singleShot(60000, lambda: (print("TIMEOUT"), qapp.exit(1)))
    qapp.exec()
    server.shutdown()  # dừng serve_forever trước khi đóng socket (Windows: luồng phục vụ báo lỗi nếu socket đóng trước)
    backend.stop_runner(server, engine, instance, wait=2)
    for e in errors:
        print("UNCAUGHT", e)
    sys.stdout.flush()
    os._exit(0)
''')


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class QtHelpers(unittest.TestCase):
    def test_cause_items_accepts_list_and_dict(self):
        from hanaqt.pages.skills import cause_items
        self.assertEqual(cause_items(["prompt", "lạ"])[0], ("prompt", "Prompt"))
        self.assertEqual(cause_items(["lạ"]), [("lạ", "lạ")])
        self.assertEqual(cause_items({"a": "A"}), [("a", "A")])
        self.assertEqual(cause_items(None), [])

    def test_media_aspect_text(self):
        from hanaqt.pages.media import aspect_text
        self.assertEqual(aspect_text(1920, 1080), "16:9")
        self.assertEqual(aspect_text(1080, 1920), "9:16")

    def test_license_months_and_money(self):
        from hanaqt.pages.license import add_months, dmy, vnd
        self.assertEqual(add_months("2026-01-31", 1), "2026-02-28")
        self.assertEqual(dmy("2026-12-04"), "04/12/2026")
        self.assertEqual(vnd(1500000), "1.500.000 đ")


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class QtPackaging(unittest.TestCase):
    def test_gui_package_name_does_not_clash_with_qt_on_case_insensitive_disks(self):
        # macOS/Windows không phân biệt hoa/thường: gói "qtgui" trùng framework QtGui trong bản .app và không nạp được.
        import PySide6
        qt = {p.stem.lower() for p in Path(PySide6.__file__).parent.iterdir() if p.stem.startswith("Qt")}
        ours = {p.name.lower() for p in ROOT.iterdir() if (p / "__init__.py").is_file()}
        self.assertFalse(qt & ours, qt & ours)
        self.assertIn("hanaqt", (ROOT / "packaging" / "HanaMedia.spec").read_text(encoding="utf-8"))


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class QtSmoke(unittest.TestCase):
    def test_every_page_and_skill_tab_opens_without_errors(self):
        with tempfile.TemporaryDirectory(prefix="hana-qt-test-") as home:
            script = Path(home) / "smoke.py"
            script.write_text(SMOKE, encoding="utf-8")
            env = {**os.environ, "HOME": home, "USERPROFILE": home, "HANAMEDIA_DATA": os.path.join(home, "data"),
                   "QT_QPA_PLATFORM": "offscreen"}
            out = subprocess.run([sys.executable, str(script), str(ROOT)], env=env, capture_output=True, text=True, timeout=150)
        text = out.stdout
        self.assertIn("PAGES", text, out.stderr[-3000:])
        self.assertNotIn("UNCAUGHT", text, text[-4000:])
        self.assertNotIn("Traceback", out.stderr, out.stderr[-4000:])
        pages = text.split("PAGES", 1)[1].split()[0].split(",")
        for key in ("studio", "agents", "narration", "voice", "media", "accounts", "skills", "license", "settings"):
            self.assertIn(key, pages)


if __name__ == "__main__":
    unittest.main()
