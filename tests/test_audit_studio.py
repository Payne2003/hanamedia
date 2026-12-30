"""Hồi quy cho đợt rà soát Studio: Xưởng ảnh, Thư viện, Lịch sử, Dựng lại theo mẫu, AI Autopilot, nhắc đệ, lấy lại video.

Không mở app thật, không gọi mạng: API giả hoặc dữ liệu tạm."""
import importlib.util
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from runner import muse_image, style_remake
from runner.engine import Engine
from runner.schemas import ImageGeneratePayload, parse_payload
from runner.store import Store
from tests.test_media import png

HAS_QT = importlib.util.find_spec("PySide6") is not None


class ReminderIsReallySent(unittest.TestCase):
    """Các đệ im lặng: câu nhắc phải được gửi qua type_and_send (hàm thật luôn gọi before_submit())."""

    def test_reminder_reaches_the_send_step(self):
        from tests.test_muse_network_live_fixes import _FakeAsyncSideChatBrowser
        clock = [1000.0]

        def fake_monotonic():
            clock[0] += 60.0
            return clock[0]
        empty = {"found": True, "images": [], "videos": 0, "tail": "Đang làm"}
        done = {"found": True, "videos": 0, "tail": "Ảnh số 1 xong rồi", "images": [
            {"src": "https://cdn.muse.test/1.png", "alt": "Ảnh số 1", "context": "Đệ 1 | Ảnh số 1 xong rồi", "done": True}]}
        sent = []
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            browser = _FakeAsyncSideChatBrowser(Path(tmp) / "dl", [{**empty, "found": False}] + [empty] * 60 + [done])

            def type_and_send(_box, request, _full, _marker, _images, before_submit, _automatic):
                before_submit()  # như MuseBrowser.type_and_send: gọi vô điều kiện ngay trước khi bấm gửi
                sent.append(request)
            browser.type_and_send = type_and_send
            with (mock.patch.object(muse_image.time, "sleep", return_value=None),
                  mock.patch.object(muse_image.time, "monotonic", side_effect=fake_monotonic)):
                muse_image.generate_image_batch(browser, [(1, "Prompt một")], agent_count=1, aspect="16:9", timeout=36000)
        reminders = [r for r in sent if r.startswith("Các đệ ơi")]
        self.assertTrue(reminders, sent)
        self.assertIn("ảnh số: 1", reminders[0])


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.store = Store(self.root / "t.db")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def done_job(self, name):
        with self.store.connect() as db:
            job = db.execute("SELECT id FROM jobs").fetchone()[0]
            file = self.root / name
            file.write_bytes(name.encode())
            db.execute("UPDATE jobs SET status='done',output=? WHERE id=?", (str(file), job))
        return job


class RerunVideoShowsInLibrary(StoreCase):
    def test_new_file_of_same_job_is_added_once(self):
        self.store.enqueue(["Báo chạy"], 1, "b" * 20)
        self.done_job("Cảnh 01.mp4")
        self.assertEqual(self.store.media.sync_generated(), 1)
        self.done_job("Cảnh 01 (2).mp4")  # chạy lại: file mới, tên mới
        self.assertEqual(self.store.media.sync_generated(), 1)
        self.assertEqual(self.store.media.sync_generated(), 0)
        with self.store.connect() as db:
            files = {r[0] for r in db.execute("SELECT relative_path FROM media WHERE media_type='video'")}
        self.assertEqual(files, {"Cảnh 01.mp4", "Cảnh 01 (2).mp4"})


class LateFetchIsReviewed(StoreCase):
    def test_fetch_work_queues_video_review_like_complete(self):
        engine = Engine(self.store, self.root / "engine")
        try:
            file = self.root / "late.mp4"
            file.write_bytes(b"late")
            browser = SimpleNamespace(set_download_directory=lambda p: None, fetch_existing=lambda *a, **k: file)
            queued = []
            with (mock.patch.object(engine, "download_dir", return_value=self.root),
                  mock.patch.object(engine, "session", return_value=browser),
                  mock.patch.object(engine, "place", return_value=file),
                  mock.patch.object(engine, "release_tab"),
                  mock.patch.object(engine.store, "finish"),
                  mock.patch.object(engine.store, "batch_stitch", return_value=False),
                  mock.patch.object(engine.store.video_review, "enqueue", side_effect=lambda j: queued.append(j) or True)):
                engine.fetch_work({"id": "j1", "source_url": "u", "prompt": "p", "batch": "b"}, {"id": "a"}, True, "")
            self.assertEqual(queued, ["j1"])
        finally:
            engine.shutdown()


class StyleRemakeGate(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_new_setup_cancels_the_old_approval(self):
        hana, clips = self.root / "hana", self.root / "clips"
        hana.mkdir()
        clips.mkdir()
        sample = self.root / "mau" / "mau.mp4"
        sample.parent.mkdir()
        sample.write_bytes(b"x")
        (clips / "Cảnh 01.mp4").write_bytes(b"x")
        (hana / "hanamedia_bao.json").write_text('{"project":"bao","scenes":[{"scene":1,"duration":2}]}', encoding="utf-8")
        kw = dict(sample=sample, hana_dir=hana, clips_dir=clips, work_root=self.root / "Edit")
        first = style_remake.setup_hana_job(**kw)
        marker = self.root / "Edit" / "Final" / first["project"] / "preview" / ".approved"
        marker.parent.mkdir(parents=True)
        marker.write_text("ok", encoding="utf-8")
        second = style_remake.setup_hana_job(**kw)
        self.assertFalse(marker.exists())
        with self.assertRaisesRegex(RuntimeError, "Chưa duyệt"):
            style_remake.assemble_final(second["job_path"], work_root=self.root / "Edit")

    def test_ffmpeg_timeout_has_its_own_message(self):
        job = self.root / "Kịch bản" / "bao" / "hana_job.json"
        job.parent.mkdir(parents=True)
        job.write_text('{"project":"bao","sample":"x.mp4","scenes":[]}', encoding="utf-8")
        with mock.patch.object(style_remake, "load_style_dna", side_effect=subprocess.TimeoutExpired("ffmpeg", 300)):
            with self.assertRaisesRegex(RuntimeError, "300 giây"):
                style_remake.generate_previews(job, work_root=self.root)


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from hanaqt import visuals
        for cache in (visuals._PIXMAPS, visuals._MISSING, visuals._PENDING):
            cache.clear()

    def wait(self, cond, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not cond():
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(cond())

    def window(self, api):
        win = SimpleNamespace(api=api, toasts=[], shown=[], refresh=lambda: None)
        win.toast = lambda text, error=False: win.toasts.append((text, error))
        win.show_page = win.shown.append
        return win


CAPS = {"providers": [
    {"id": "muse", "name": "Muse", "aspect_ratios": ["16:9", "9:16"], "supports_negative_prompt": False},
    {"id": "veo", "name": "Veo", "aspect_ratios": ["16:9", "9:16"], "supports_negative_prompt": True}],
    "prompt_modes": [{"id": "enhance_details", "vi": "A", "en": "A"}, {"id": "cinematic", "vi": "B", "en": "B"}],
    "camera_angles": ["", "Low angle"], "lighting_styles": ["", "Golden hour"], "compositions": [""], "lens_styles": [""]}


class ImageApi:
    def __init__(self):
        self.posts, self.fail = [], False

    def get(self, path, timeout=None):
        if self.fail:
            raise RuntimeError("Mất kết nối")
        if path.endswith("capabilities"):
            return CAPS
        # đúng dạng /api/library thật: không có đường dẫn file
        return {"images": [{"token": "a" * 32, "name": "Báo", "created": 1, "type": "image/png"}]}

    def get_bytes(self, path, timeout=None):
        if path != "/api/library/image/" + "a" * 32:
            raise RuntimeError("404 " + path)
        return png()

    def post(self, path, body=None, timeout=None):
        self.posts.append((path, body))
        return {"ok": True}


class ImageStudio(QtCase):
    def setUp(self):
        super().setUp()
        from hanaqt.base import Page
        from hanaqt.pages.image_studio_tab import ImageStudioTab
        self.api = ImageApi()
        self.win = self.window(self.api)
        self.page = Page(self.win)
        self.tab = ImageStudioTab(self.page)
        self.tab._on_caps(CAPS)

    def test_gallery_shows_thumbnail_and_canvas_from_token(self):
        self.tab.refresh_gallery()
        self.wait(lambda: self.tab.gal_list.count() == 1 and not self.tab.gal_list.item(0).icon().isNull())
        self.tab.gal_list.setCurrentRow(0)
        self.wait(lambda: self.tab._raw_pixmap is not None)
        self.assertEqual(self.tab._raw_pixmap.width(), 32)

    def test_reopening_page_keeps_selections(self):
        self.tab.provider_cb.setCurrentIndex(1)
        self.tab.pa_mode.setCurrentIndex(1)
        self.tab.pa_camera.setCurrentIndex(1)
        self.tab._on_caps(CAPS)
        self.assertEqual([self.tab.provider_cb.currentData(), self.tab.pa_mode.currentData(), self.tab.pa_camera.currentData()],
                         ["veo", "cinematic", "Low angle"])
        self.assertFalse(self.tab.neg_edit.isHidden())

    def generate(self):
        self.tab._generate_image()
        self.wait(lambda: self.api.posts)
        return parse_payload(ImageGeneratePayload, self.api.posts[-1][1])

    def test_provider_is_sent_and_muse_choice_says_flow_is_used(self):
        toasts = []
        self.tab.window = SimpleNamespace(toast=lambda message, *a, **k: toasts.append(message))
        self.tab.prompt_edit.setPlainText("báo trên đồi")
        self.assertEqual(self.generate().provider, "google_flow")
        self.wait(lambda: toasts)
        self.assertIn("Google Flow", toasts[-1])
        self.api.posts.clear()
        self.tab.provider_cb.setCurrentIndex(1)
        self.assertEqual(self.generate().provider, "veo")

    def test_result_of_the_image_job_is_reported(self):
        self.tab._watch_job({"job_id": "aj_1"})
        self.tab._job_state("aj_1", {"state": "GENERATING"})
        self.assertEqual(self.win.toasts, [])
        self.tab._job_state("aj_1", {"state": "AUTH_REQUIRED", "error_detail": "Chưa đăng nhập Google"})
        self.assertEqual(self.win.toasts, [("Không tạo được ảnh: Chưa đăng nhập Google", True)])
        self.assertEqual(self.tab._watching, {})
        self.tab._watch_timer.stop()

    def test_favorites_are_kept_after_restart(self):
        from hanaqt.pages import image_studio_tab
        saved = {}
        fake = SimpleNamespace(get_json=lambda name, default=None: saved.get(name, default), set_json=saved.__setitem__)
        with mock.patch.object(image_studio_tab, "prefs", fake):
            self.tab._current_item = {"token": "a" * 32}
            self.tab._toggle_fav()
            again = image_studio_tab.ImageStudioTab(self.tab.page)
        self.assertEqual(again._favorites, {"a" * 32})

    def test_character_and_negative_prompt_are_sent(self):
        self.tab.provider_cb.setCurrentIndex(1)
        self.tab.prompt_edit.setPlainText("báo trên đồi")
        self.tab.char_ctx.setText("vằn cam")
        self.tab.neg_edit.setText("watermark")
        prompt = self.generate().prompt
        self.assertIn("vằn cam", prompt)
        self.assertIn("Avoid: watermark", prompt)

    def test_load_failure_is_reported(self):
        self.api.fail = True
        self.tab.refresh_gallery()
        self.wait(lambda: self.win.toasts)
        self.assertEqual(self.win.toasts[0], ("Mất kết nối", True))


class SlowFirstApi:
    """Lần hỏi đầu trả lời sau lần hỏi thứ hai."""

    def __init__(self):
        self.gate, self.calls, self.posts = threading.Event(), 0, []

    def get(self, path, timeout=None):
        self.calls += 1
        if self.calls == 1:
            self.gate.wait(5)
            return self.answer("cu")
        return self.answer("moi")

    def post(self, path, body=None, timeout=None):
        self.posts.append(path)
        return {"ok": True}

    def answer(self, name):
        return {"items": [{"kind": "image", "title": name, "path": "", "updated": 1}]}


class HistoryTab(QtCase):
    def page_for(self, api):
        from hanaqt.pages import history
        cls = next(c for c in vars(history).values() if isinstance(c, type) and "_open_selected" in vars(c))
        page = cls(self.window(api))
        return page

    def test_late_answer_of_old_search_is_dropped(self):
        api = SlowFirstApi()
        page = self.page_for(api)
        page.refresh()
        self.wait(lambda: api.calls == 1)
        page.refresh()
        self.wait(lambda: page._items)
        api.gate.set()
        time.sleep(0.2)
        self.app.processEvents()
        self.assertEqual(page._items[0]["title"], "moi")

    def test_load_failure_is_reported(self):
        def boom(path, timeout=None):
            raise RuntimeError("Mất kết nối")
        page = self.page_for(SimpleNamespace(get=boom))
        page.refresh()
        self.wait(lambda: page.window.toasts)
        self.assertEqual(page.window.toasts[0], ("Mất kết nối", True))

    def test_open_folder_of_image_opens_library(self):
        api = SlowFirstApi()
        page = self.page_for(api)
        page._render(api.answer("anh"))
        page.table.setCurrentCell(0, 0)
        page._open_selected()
        self.wait(lambda: api.posts)
        self.assertEqual(api.posts, ["/api/media/open-folder"])


class MediaLibrary(QtCase):
    def page_for(self, api):
        from hanaqt.pages import media
        cls = next(c for c in vars(media).values() if isinstance(c, type) and "upload_files" in vars(c))
        return cls(self.window(api))

    def test_late_answer_of_old_filter_is_dropped(self):
        api = SlowFirstApi()
        api.answer = lambda name: {"items": [], "totals": {"all": name}}
        page = self.page_for(api)
        got = []
        page._got = lambda data: got.append(data["totals"]["all"])
        page.load()
        self.wait(lambda: api.calls == 1)
        page.load()
        self.wait(lambda: got)
        api.gate.set()
        time.sleep(0.2)
        self.app.processEvents()
        self.assertEqual(got, ["moi"])

    def test_missing_file_card_ignores_previous_thumbnail(self):
        from hanaqt.pages import media
        page = self.page_for(SlowFirstApi())
        card, waiting = page.cards[0], []
        item = {"id": "a" * 32, "media_type": "image", "display_name": "x.png", "available": True}
        with mock.patch.object(media, "load_pixmap", lambda api, path, cb, **k: waiting.append(cb)):
            card.show_item(item, False)
            card.show_item({**item, "id": "b" * 32, "available": False}, False)
        with mock.patch.object(card.art, "set_pixmap") as paint:
            waiting[0](object())
        paint.assert_not_called()

    def test_dropping_wrong_file_type_is_explained(self):
        from PySide6.QtCore import QUrl
        page = self.page_for(SlowFirstApi())
        page.load = lambda: None
        page.dropEvent(SimpleNamespace(mimeData=lambda: SimpleNamespace(urls=lambda: [QUrl.fromLocalFile("C:/x/tai-lieu.pdf")])))
        self.wait(lambda: page.window.toasts)
        self.assertIn("chỉ nhận JPG", page.window.toasts[0][0])

    def test_unreadable_file_does_not_abort_the_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad, good = Path(tmp) / "a.png", Path(tmp) / "b.png"
            bad.write_bytes(b"x")
            good.write_bytes(b"x")
            real = Path.read_bytes

            def read(path):
                if path.name == "a.png":
                    raise PermissionError("khóa")
                return real(path)
            page = self.page_for(SimpleNamespace(call=lambda *a, **k: {"duplicate": False}))
            page.load = lambda: None
            with mock.patch.object(Path, "read_bytes", read):
                page.upload_files([str(bad), str(good)])
                self.wait(lambda: page.window.toasts)
        self.assertIn("1 ảnh mới", page.window.toasts[0][0])
        self.assertIn("a.png: không đọc được file", page.window.toasts[0][0])


class LongDialogs(QtCase):
    """Hai hộp thoại chạy lâu: chờ đủ thời gian máy chủ cần, và đóng giữa chừng vẫn báo kết quả."""

    def make(self, module, name):
        from PySide6.QtWidgets import QWidget
        host = QWidget()
        self.addCleanup(host.deleteLater)
        self.timeouts, self.pending = {}, []
        host.toasts = []
        host.toast = lambda text, error=False: host.toasts.append((text, error))
        host.api = SimpleNamespace(get=lambda p, timeout=None: {},
                                   post=lambda p, b=None, timeout=None: self.timeouts.update({p: timeout}) or {})
        patcher = mock.patch.object(module, "run_async", lambda fn, ok=None, err=None: self.pending.append((fn, ok, err)))
        patcher.start()
        self.addCleanup(patcher.stop)
        dialog = getattr(module, name)(host)
        self.pending.clear()
        return host, dialog

    def test_style_remake_waits_long_enough_and_reports_after_close(self):
        import shiboken6
        from hanaqt import style_remake_dialog as module
        host, dialog = self.make(module, "StyleRemakeDialog")
        dialog.ed_sample.setText("a.mp4")
        dialog.ed_hana.setText("d")
        dialog.btn_approve_render.setEnabled(True)
        dialog.do_setup()
        self.assertFalse(dialog.btn_approve_render.isEnabled())
        self.pending[0][2]("lỗi")
        self.assertTrue(dialog.btn_approve_render.isEnabled())  # job cũ vẫn còn dùng được
        dialog.job_path = "job.json"
        dialog.do_preview()
        self.pending[1][1]({"previews": [f"scene_{i}.jpg" for i in range(12)], "plan": {}})
        self.assertEqual(dialog.preview_grid.count(), 12)
        dialog.do_approve_and_render()
        for fn, _ok, _err in self.pending:
            fn()
        self.assertGreaterEqual(self.timeouts["/api/style-remake/setup"], 300)
        self.assertGreaterEqual(self.timeouts["/api/style-remake/preview"], 600)
        self.assertGreaterEqual(self.timeouts["/api/style-remake/render"], 3600)
        shiboken6.delete(dialog)
        host.toasts.clear()
        self.pending[2][1]({"output": "D:/Final/bao_v01.mp4"})
        self.pending[2][2]("Lỗi ghép")
        self.assertEqual(host.toasts, [("Đã xuất video: bao_v01.mp4", False), ("Lỗi ghép", True)])

    def test_autopilot_waits_for_slow_downloads(self):
        from hanaqt import autopilot_dialog as module
        _host, dialog = self.make(module, "AutopilotDialog")
        dialog.ed_url.setText("https://example.test/v")
        dialog.do_run()
        self.pending[0][0]()
        self.assertGreaterEqual(self.timeouts["/api/autopilot/run"], 900)


@unittest.skipUnless(HAS_QT, "chưa cài PySide6")
class MissingImageTests(unittest.TestCase):
    def test_unreadable_image_is_reported_to_the_card(self):
        from PySide6.QtWidgets import QApplication
        from hanaqt import visuals
        app = QApplication.instance() or QApplication([])
        for name, api in (("bytes", SimpleNamespace(get_bytes=lambda _p: b"not an image")),
                          ("error", SimpleNamespace(get_bytes=mock.Mock(side_effect=OSError("mất file"))))):
            missing, drawn = [], []
            path = f"/audit/{name}"
            visuals.load_pixmap(api, path, drawn.append, on_missing=lambda: missing.append(1))
            deadline = time.time() + 5
            while not missing and time.time() < deadline:
                app.processEvents()
                time.sleep(0.01)
            visuals.load_pixmap(api, path, drawn.append, on_missing=lambda: missing.append(1))  # lần sau, trong 60 giây
            self.assertEqual((len(missing), drawn), (2, []))


if __name__ == "__main__":
    unittest.main()
