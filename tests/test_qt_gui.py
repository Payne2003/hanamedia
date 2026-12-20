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
    from PySide6.QtCore import QEvent, QObject
    from hanaqt.api import ApiClient
    from hanaqt.app import MainWindow
    client = ApiClient(server.origin)
    # Bản quyền chế độ Super Admin có bảng tài khoản (khóa ký + tài khoản chỉ tạo trong thư mục tạm, không gọi mạng)
    client.post("/api/license/init-signing", {"confirm": True})
    client.post("/api/license/accounts", {"id": None, "name": "Khach test", "email": "k@example.test", "role": "user", "plan": "1y",
                                          "start": "2026-12-01", "expires": "2027-12-01", "devices": "", "quota": 0, "amount": 0,
                                          "permissions": []})
    qapp = QApplication(sys.argv)

    class StrayWindows(QObject):
        """Widget chưa gắn cha mà bị hiện thì Qt mở nó thành cửa sổ riêng (ô trống có ─ □ ✕ trên Windows)."""
        def eventFilter(self, obj, event):
            if (event.type() == QEvent.Show and getattr(obj, "isWindow", lambda: False)() and obj is not globals().get("w")
                    and type(obj).__name__ not in ("QMenu", "QToolTip", "SupportDialog", "QComboBoxPrivateContainer")):
                print("STRAYWIN", type(obj).__name__, obj.objectName())
            return False
    stray = StrayWindows()
    qapp.installEventFilter(stray)
    w = None
    w = MainWindow(client, "HANA MEDIA test", os.path.join(sys.argv[1], "hanaqt", "assets", "logo.png"))
    w.resize(1500, 950); w.show()
    keys = list(w.pages)
    def step(i=0):
        if i == len(keys):
            from hanaqt.support import SupportDialog
            d = SupportDialog(w); d.show()
            sk = w.pages["skills"]; w.show_page("skills")
            from hanaqt.pages.skills import TAB_GROUP
            tabs = ["library"] + list(TAB_GROUP)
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
class StudioImageAssignments(unittest.TestCase):
    def test_images_follow_their_prompt_when_lines_are_added_or_removed(self):
        from types import SimpleNamespace
        from hanaqt.pages.studio import StudioPage
        text = {"v": "a\nb\nc"}
        page = SimpleNamespace(prompts=SimpleNamespace(toPlainText=lambda: text["v"]),
                               separator=SimpleNamespace(currentData=lambda: "line"))
        img = lambda t: {"assets": [{"token": t, "name": t}]}
        page.prompt_images = {0: {"prompt": "a", **img("A")}, 2: {"prompt": "c", **img("C")}}
        text["v"] = "c\nnew\na"  # đổi chỗ + thêm dòng
        StudioPage.remap_assignments(page)
        self.assertEqual({k: v["prompt"] for k, v in page.prompt_images.items()}, {0: "c", 2: "a"})
        text["v"] = "a"  # xóa dòng: ảnh của prompt còn lại vẫn đúng, ảnh của prompt đã xóa bị bỏ
        StudioPage.remap_assignments(page)
        self.assertEqual({k: v["prompt"] for k, v in page.prompt_images.items()}, {0: "a"})
        text["v"] = "a sửa"  # sửa chữ: giữ ở chỗ cũ để hiện cảnh báo gắn lại
        StudioPage.remap_assignments(page)
        self.assertEqual(page.prompt_images[0]["prompt"], "a")


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class QtWidgetsLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_long_file_name_never_widens_compose_panel(self):
        """Tên ảnh nhân vật dài không dấu cách: cắt "…" thay vì đẩy khung Tạo video rộng ra (các ô bên phải bị mất)."""
        from hanaqt.pages.studio import Elided, StudioPage
        name = Elided("h3")
        name.set_full("Tiger_standing_on_rocky_ledge_6d1a90b8c3e44f2a9b.png")
        from PySide6.QtWidgets import QSizePolicy
        self.assertEqual(name.sizePolicy().horizontalPolicy(), QSizePolicy.Ignored)  # layout không lấy bề rộng chữ làm tối thiểu
        name.resize(120, 20)
        name.show()
        self.app.processEvents()
        self.assertTrue(name.text().endswith("…"))
        self.assertGreaterEqual(StudioPage.COMPOSE_COMPACT, 340)

    def test_outline_act_header_opens_on_click(self):
        """Bấm vào thẻ hồi ở Sườn kịch bản phải mở phần sửa (trước đây chữ cho bôi đen nuốt cú bấm)."""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from hanaqt.components.skill_panel import ClickRow
        row = ClickRow()
        hits = []
        row.clicked.connect(lambda: hits.append(1))
        event = QMouseEvent(QEvent.MouseButtonPress, QPointF(5, 5), QPointF(5, 5), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(row, event)
        self.assertEqual(hits, [1])
        self.assertTrue(event.isAccepted())

    def test_window_fits_small_or_scaled_screens(self):
        """Màn hình 1366×768 / phóng to 150% (1280×680): cửa sổ nằm gọn trong màn hình, không tràn mất mép."""
        from PySide6.QtCore import QRect
        from PySide6.QtWidgets import QMainWindow
        from hanaqt.app import fit_to_screen
        for area in (QRect(0, 0, 1280, 680), QRect(1920, 0, 1366, 728), QRect(0, 0, 900, 560), QRect(0, 0, 2560, 1400)):
            window = QMainWindow()
            fit_to_screen(window, area)
            frame = window.geometry()
            self.assertTrue(area.contains(frame), (area, frame))
            self.assertLessEqual(window.width(), 1600)
        self.assertEqual((window.width(), window.height()), (1600, 1000))  # màn hình lớn: giữ cỡ mặc định

    def test_fit_stack_is_as_tall_as_the_open_page_only(self):
        from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
        from hanaqt.widgets import FitStack
        tall, short = QWidget(), QWidget()
        tall.setMinimumHeight(500)
        QVBoxLayout(short).addWidget(QLabel("Chưa mở dự án nào " * 20, wordWrap=True))
        stack = FitStack()
        stack.addWidget(tall)
        stack.addWidget(short)
        stack.setCurrentIndex(1)
        stack.resize(900, 10)
        self.assertLess(stack.sizeHint().height(), 200)
        self.assertLess(stack.layout().totalHeightForWidth(900), 200)
        stack.setCurrentIndex(0)
        self.assertGreaterEqual(stack.minimumSizeHint().height(), 500)

    def test_pill_and_stat_card_never_pop_up_as_windows(self):
        from hanaqt.widgets import Pill, StatCard
        pill, card = Pill("Đang hoạt động", "ok"), StatCard("users", "Khách", "3", "Tổng 3 tài khoản")
        self.assertFalse(pill.isVisible())
        self.assertFalse(card.sub.isVisible())
        self.assertFalse(card.sub.isWindow())

    def test_reference_cards_never_pop_up_as_windows(self):
        from PySide6.QtCore import QEvent, QObject
        from hanaqt.pages.references import CardGrid

        shown = []

        class Spy(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Show and type(obj).__name__ == "RefCard" and obj.isWindow():
                    shown.append(obj)
                return False

        class FakePage:
            api = None
        spy = Spy()
        self.app.installEventFilter(spy)
        try:
            grid = CardGrid(FakePage())
            grid.show()
            item = dict(title="A", state=("Chờ tạo", "muted"), sub="", token=None, actions=(("Tạo", lambda: None, True),))
            grid.set_items([item, dict(item, title="B")])
            self.app.processEvents()
        finally:
            self.app.removeEventFilter(spy)
            grid.close()
        self.assertEqual(len(grid.cards), 2)
        self.assertEqual(shown, [], "thẻ ảnh bật thành cửa sổ trống riêng")
        for card in grid.cards:
            self.assertIs(card.parentWidget(), grid)

    def test_reference_studio_picks_up_new_projects_while_open(self):
        """Dự án mới nhập từ workflow phải hiện ở trang Tạo ảnh khi trang đang mở (trước đây phải mở lại trang, và trang
        trống thì không bao giờ tự nạp lại)."""
        from hanaqt.pages.references import ReferencesPage

        class FakeWindow:
            api, toasts = None, []

            def toast(self, message, error=False):
                self.toasts.append(message)
        window = FakeWindow()
        page = ReferencesPage(window)
        opened, polled = [], []
        page.load = lambda: opened.append(page.project_id)
        page.load_queue = lambda: polled.append(1)
        page.apply_projects([], force=True)
        self.assertTrue(page.empty.isVisibleTo(page) or not page.stack.isVisibleTo(page))
        page.tick()
        self.assertEqual(polled, [1], "trang trống vẫn phải hỏi lại danh sách dự án")
        first = {"id": "a" * 32, "name": "Cop tuyet", "scenes": 12}
        page.render_queue([], [first])  # lượt làm mới định kỳ thấy dự án đầu tiên
        self.assertEqual(page.project_id, first["id"])
        self.assertEqual(page.project_box.count(), 1)
        self.assertFalse(page.empty.isVisibleTo(page))
        second = {"id": "b" * 32, "name": "Gau truc", "scenes": 8}
        page.render_queue([], [second, first])
        self.assertEqual(page.project_box.count(), 2, "ô Dự án phải có dự án mới")
        self.assertEqual(page.project_id, first["id"], "giữ dự án đang xem")
        self.assertEqual(page.project_box.currentData(), first["id"])
        self.assertTrue(any("Gau truc" in t for t in window.toasts))
        page.render_queue([], [second])  # dự án đang xem bị xóa: chuyển sang dự án còn lại
        self.assertEqual(page.project_id, second["id"])
        page.close()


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
        self.assertNotIn("STRAYWIN", text, text[-4000:])
        self.assertNotIn("Traceback", out.stderr, out.stderr[-4000:])
        pages = text.split("PAGES", 1)[1].split()[0].split(",")
        for key in ("studio", "agents", "narration", "voice", "media", "accounts", "skills", "license", "settings"):
            self.assertIn(key, pages)


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class StudioFixedImagesApplyToQueue(unittest.TestCase):
    """Chọn / bỏ ảnh nhân vật cố định ở Studio: gọi API áp cho prompt đang chờ (chỉ ảnh), báo rõ prompt vượt 10 ảnh."""

    def test_fixed_images_are_applied_to_waiting_prompts_and_overflow_is_named(self):
        from types import SimpleNamespace
        from unittest import mock
        from hanaqt.pages import studio as studio_mod
        calls, toasts, refreshed = [], [], []

        class Api:
            def post(self, path, body):
                calls.append((path, body))
                return {"updated": 2, "over": [{"id": "x", "name": "Prompt 3", "folder": "Phim"}]}
        page = SimpleNamespace(provider="muse", fixed=[{"token": "a" * 32}, {"token": "b" * 32}], api=Api(),
                               toast=lambda text, error=False: toasts.append((text, error)),
                               window=SimpleNamespace(refresh=lambda: refreshed.append(1)),
                               over_text=studio_mod.StudioPage.over_text)
        with mock.patch.object(studio_mod, "run_async", lambda work, ok, fail: ok(work())):
            studio_mod.StudioPage.apply_fixed_to_queue(page)
        self.assertEqual(calls, [("/api/jobs/apply-settings", {"options": {"characters": ["a" * 32, "b" * 32]},
                                                                "images_only": True})])
        self.assertEqual(page.fixed_over[0]["name"], "Prompt 3")
        self.assertTrue(toasts[0][1] and "Phim · Prompt 3" in toasts[0][0])
        self.assertEqual(refreshed, [1])

    def test_scene_label_hides_internal_hex_scene_ids(self):
        from hanaqt.pages.studio import scene_label
        self.assertEqual(scene_label({"scene_id": "a" * 32}, 7), "SCENE 007")
        self.assertEqual(scene_label({"scene_id": "SCENE_012"}, 1), "SCENE_012")


class StudioRunWithEmptyComposer(unittest.TestCase):
    """Prompt đưa từ Không gian Agent / nơi khác vào hàng đợi: ô nhập trống, bấm "Chạy ngay" vẫn phải bật bộ chạy."""

    def page(self, jobs):
        from types import SimpleNamespace
        calls = []
        page = SimpleNamespace(busy=False, provider="muse", state={"jobs": jobs},
                               prompts=SimpleNamespace(toPlainText=lambda: "  \n"),
                               separator=SimpleNamespace(currentData=lambda: "line"),
                               run=lambda: calls.append("run"), toast=lambda text, error=False: calls.append(("toast", text)))
        return page, calls

    def test_run_now_starts_queued_prompts_when_composer_is_empty(self):
        from hanaqt.pages.studio import StudioPage
        page, calls = self.page([{"id": "1", "status": "waiting"}])
        StudioPage.add_jobs(page, True)
        self.assertEqual(calls, ["run"])

    def test_add_only_or_empty_queue_still_asks_for_a_prompt(self):
        from hanaqt.pages.studio import StudioPage
        page, calls = self.page([{"id": "1", "status": "waiting"}])
        StudioPage.add_jobs(page, False)
        page2, calls2 = self.page([{"id": "1", "status": "done"}])
        StudioPage.add_jobs(page2, True)
        self.assertEqual([c[0] for c in calls + calls2], ["toast", "toast"])


if __name__ == "__main__":
    unittest.main()
