"""Lớp nền cho một trang (tương ứng một view của bản web)."""
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from .api import run_async


class Page(QWidget):
    key = ""      # tên view (studio, agents, …)
    title = ""    # chữ trên menu trái

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.api = window.api
        self.state = None
        self.visible_now = False

    # gọi bởi MainWindow
    def on_state(self, state):
        self.state = state

    def on_show(self):
        self.visible_now = True

    def on_hide(self):
        self.visible_now = False

    # tiện ích
    def toast(self, message, error=False):
        self.window.toast(message, error)

    def call(self, fn, done=None, ok_message=None, refresh=True, *, on_error=None, quiet=False):
        """Chạy fn() ở nền; lỗi hiện toast (trừ khi quiet=True). refresh=True thì tải lại /api/state sau khi xong."""
        def finished(result):
            if ok_message:
                self.toast(ok_message(result) if callable(ok_message) else ok_message)
            if done:
                done(result)
            if refresh and not quiet:
                self.window.refresh()

        def failed(err):
            if callable(on_error):
                on_error(err)
            elif not quiet:
                self.toast(err, True)

        return run_async(fn, finished, failed)

    def post(self, path, body=None, done=None, ok_message=None, refresh=True, timeout=None):
        return self.call(lambda: self.api.post(path, body or {}, timeout=timeout), done, ok_message, refresh)


def scroll(inner):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(inner)
    return area


def scroll_page(page):
    """Bọc nội dung trang trong vùng cuộn; trả về layout để thêm widget."""
    inner = QWidget()
    inner.setObjectName("pageInner")
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(28, 24, 28, 22)
    lay.setSpacing(14)
    outer = QVBoxLayout(page)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.addWidget(scroll(inner))
    return lay
