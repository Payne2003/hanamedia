"""Hạ tầng giao diện dùng chung cho các bảng Skill (Sườn kịch bản, Duyệt kịch bản, Skill Center…).

Trước đây các hàm này nằm trong SkillsPage; tách ra để không sao chép sang trang Viết kịch bản.
Mọi quyền vẫn được kiểm ở backend (SkillCenter.handle); giao diện chỉ khóa nút cho dễ nhìn.
"""
import html
import json
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from .. import icons
from ..api import run_async
from ..widgets import Pill, button, colors, field, fill, label, row, table

STATE_LABEL = {"Draft": "Nháp", "Testing": "Đang kiểm thử", "Approved": "Đã duyệt", "Published": "Đang dùng", "Disabled": "Tắt",
               "Rejected": "Bị loại", "Pending": "Chờ", "Ready": "Sẵn sàng", "Running": "Đang chạy", "Reviewing": "Chờ duyệt",
               "Completed": "Hoàn thành", "Failed": "Lỗi", "Blocked": "Bị chặn", "Cancelled": "Đã hủy"}
NO_PERM = "Vai trò của bạn không có quyền này"


def esc(v):
    return html.escape(str(v if v is not None else ""))



def when(t):
    try:
        return time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(float(t))) if t else ""
    except (TypeError, ValueError):
        return ""


def fmt_num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v or "")
    return str(int(f)) if f == int(f) else f"{f:g}"


def st(s):
    return STATE_LABEL.get(s, s or "—")


def fmt(v):
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v if v is not None else "")


def rich(text, kind=None):
    w = label(text, kind)
    w.setTextFormat(Qt.RichText)
    return w


def textedit(text="", height=80, readonly=False, placeholder=""):
    t = QPlainTextEdit(text or "")
    t.setMinimumHeight(height)
    t.setReadOnly(readonly)
    if placeholder:
        t.setPlaceholderText(placeholder)
    return t


def line(text="", placeholder=""):
    w = QLineEdit(str(text if text is not None else ""))
    if placeholder:
        w.setPlaceholderText(placeholder)
    return w


def engine_combo(value="codex"):
    c = QComboBox()
    c.addItem("Claude Code", "claude")
    c.addItem("Codex", "codex")
    c.addItem("Gemini CLI", "gemini")
    c.setCurrentIndex(max(0, c.findData(value)))
    return c


class ClickRow(QWidget):
    """Hàng bấm được (đầu thẻ hồi ở Sườn kịch bản): phát clicked khi nhấn chuột trái."""
    clicked = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            event.accept()
            self.clicked.emit()
        else:
            super().mousePressEvent(event)

class SkillPanelMixin:
    """Các hàm dựng giao diện / gọi API dùng chung. Lớp dùng cần có: self.api, self.info (dict có 'allowed'), self.busy, self.toast()."""

    def c(self, action, body=None):
        return self.api.post("/api/skills/" + action, body or {})

    def can(self, perm):
        return perm in ((self.info or {}).get("allowed") or [])

    def pbtn(self, text, perm=None, slot=None, enabled=True, primary=False, danger=False):
        b = button(text, primary=primary, danger=danger, slot=slot)
        ok = enabled and (perm is None or self.can(perm))
        b.setEnabled(ok)
        if perm and not self.can(perm):
            b.setToolTip(NO_PERM)
        return b

    def run(self, fn, ok_message=None, after=None):
        """Một thao tác tại một thời điểm (giống run() của bản web)."""
        if self.busy:
            return self.toast("Đang xử lý thao tác trước. Đợi xong rồi bấm lại.", True)
        self.busy = True

        def ok(r):
            self.busy = False
            if ok_message:
                self.toast(ok_message(r) if callable(ok_message) else ok_message)
            if after:
                after(r)

        def fail(e):
            self.busy = False
            self.toast(e, True)
        run_async(fn, ok, fail)

    def install_tool(self, what):
        """Cài công cụ: Git / Node.js / Python cài nền (hiện từng bước + lỗi); Claude / Codex / Gemini mở cửa sổ cài."""
        from ..services.install_watch import ui_lang, watch_install

        def started(r):
            job = r.get("job")
            if not job:
                return self.toast(r.get("note") or "Đã mở trình cài.")

            def done(j):
                self.toast(str(j.get("message") or ""), j.get("state") == "error")
                if j.get("state") == "error" and j.get("log"):
                    from PySide6.QtWidgets import QMessageBox
                    QMessageBox.warning(self, str(j.get("name") or what), "\n".join(map(str, j["log"][-15:])))
                self.run(lambda: self.c("env", {"refresh": True}), None, lambda _r: self.render())
            watch_install(self, self.api, job, lambda j: self.toast(str(j.get("step") or "")), done)
        self.run(lambda: self.c("install", {"what": what, "lang": ui_lang()}), None, started)

    def wf_combo(self, value, short=False):
        cb = QComboBox()
        for w in (self.info or {}).get("workflows") or []:
            cb.addItem(str(w.get("name")) if short else f"{w.get('name')} ({w.get('slug')})", w.get("slug"))
        cb.setCurrentIndex(max(0, cb.findData(value)))
        return cb

    def _set_body(self, widget):
        old = self.area.takeWidget()
        if old is not None:
            old.deleteLater()
        self.area.setWidget(widget)

    def page(self):
        """Khung trống cho nội dung tab; trả về (widget, layout)."""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 8)
        lay.setSpacing(10)
        return w, lay

    def split(self, left, right):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 8)
        lay.addWidget(left, 2)
        lay.addWidget(right, 3)
        return w

    def pick_row(self, text, selected, slot, extra=""):
        b = QPushButton(text + (f"   {extra}" if extra else ""))
        b.setCheckable(True)
        b.setChecked(selected)
        b.setStyleSheet("text-align:left; padding:6px 8px;")
        b.clicked.connect(slot)
        return b

    @staticmethod
    def holder(widget, align=Qt.AlignLeft):
        h = QWidget()
        hl = QHBoxLayout(h)
        hl.setContentsMargins(8, 0, 8, 0)
        if align != Qt.AlignLeft:
            hl.addStretch(1)
        hl.addWidget(widget)
        hl.addStretch(1)
        return h

    def dtable(self, headers, rows, widths=None, row_h=44, select=None, selected=None, stretch=None, max_rows=None):
        """Bảng kiểu thiết kế: không lưới, tiêu đề chữ hoa trái, hàng 44px, cao vừa đủ; select(i) khi bấm một hàng."""
        t = table(headers, stretch_col=stretch if stretch is not None else 0)
        t.setShowGrid(False)
        t.setAlternatingRowColors(False)
        t.setWordWrap(False)
        t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if max_rows else Qt.ScrollBarAlwaysOff)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        cells = [[self.holder(v) if isinstance(v, (Pill, QPushButton)) else v for v in r] for r in rows]
        fill(t, cells)
        hh = t.horizontalHeader()
        if widths:
            for col, wd in widths.items():
                hh.setSectionResizeMode(col, QHeaderView.Fixed)
                t.setColumnWidth(col, wd)
        for i in range(len(rows)):
            t.setRowHeight(i, row_h)
        shown = min(len(rows), max_rows) if max_rows else len(rows)
        t.setFixedHeight(hh.height() + 4 + row_h * shown if rows else hh.height() + 4)
        if selected is not None and 0 <= selected < len(rows):
            t.selectRow(selected)
        if select:
            t.cellClicked.connect(lambda r, _c: select(r))
        return t

    @staticmethod
    def collapsible(text, widget, opened=False):
        """Nút 'Tùy chọn nâng cao' bật / tắt một khối (giữ chức năng cũ mà ảnh không vẽ)."""
        b = QPushButton(text)
        b.setCheckable(True)
        b.setChecked(opened)
        b.setProperty("ghost", True)
        b.setCursor(Qt.PointingHandCursor)
        b.setIcon(icons.icon("chevron-down", colors()["muted"]))
        widget.setVisible(opened)
        b.toggled.connect(widget.setVisible)
        return b

    def tile_button(self, tile, slot):
        tile.setCursor(Qt.PointingHandCursor)
        tile.mousePressEvent = lambda _e: slot()
        return tile

    def mono(self, text, height=200):
        t = QPlainTextEdit(text or "")
        t.setObjectName("log")
        t.setReadOnly(True)
        t.setMinimumHeight(height)
        return t

    def text_dialog(self, title, text):
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(820, 620)
        lay = QVBoxLayout(dlg)
        lay.addWidget(self.mono(text, 500))
        lay.addWidget(row(None, button("Đóng", slot=dlg.accept), stretch_end=False))
        dlg.exec()

    def form_dialog(self, title, fields, ok_text, on_ok, intro=""):
        """Hộp nhập nhỏ: fields = [(nhãn, widget)]; on_ok() chạy khi bấm nút chính."""
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.setMinimumWidth(560)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)
        lay.addWidget(label(title, "h2"))
        if intro:
            lay.addWidget(label(intro, "muted"))
        for cap, wdg in fields:
            lay.addWidget(field(cap, wdg) if cap else wdg)
        go = button(ok_text, primary=True)
        go.clicked.connect(lambda: (dlg.accept(), on_ok()))
        lay.addWidget(row(None, button("Hủy", slot=dlg.reject), go, stretch_end=False))
        dlg.exec()

    def grid2(self, *widgets):
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(14)
        for i, x in enumerate(widgets):
            g.addWidget(x, i // 2, i % 2)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 1)
        return w

    def hbox(self, *pairs, spacing=14):
        """[(widget, stretch)] cạnh nhau."""
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(spacing)
        for x, s in pairs:
            lay.addWidget(x, s)
        return w

    def _tile(self, icon_name, title, sub, pill=None):
        tile = QFrame()
        tile.setObjectName("sceneRow")
        tl = QHBoxLayout(tile)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(12)
        ic = QLabel()
        ic.setObjectName("statIcon")
        ic.setFixedSize(32, 32)
        ic.setAlignment(Qt.AlignCenter)
        ic.setPixmap(icons.pixmap(icon_name, colors()["accent_fg"], 16))
        tl.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label(title, "strong", wrap=False))
        sl = label(sub, "small", wrap=False)
        sl.setToolTip(sub)
        col.addWidget(sl)
        tl.addLayout(col, 1)
        if pill:
            tl.addWidget(Pill(*pill))
        return tile

class SkillPanel(SkillPanelMixin, QWidget):
    """Bảng Skill độc lập đặt được vào bất kỳ trang nào (không cần vào AI Skill Center).

    Lớp con cài `load_data()` (chạy ở luồng nền, trả dữ liệu) và `build(data)` (dựng widget ở luồng giao diện).
    Quyền ('allowed') lấy từ cùng nguồn với Skill Center (POST /api/skills/overview) nên nút bị khóa đúng như ở đó.
    """
    task_started = Signal(str)   # một tác vụ Agent chạy nền vừa được giao (id) — trang chủ chứa bảng tự hiện tiến độ
    data_changed = Signal()      # dữ liệu dự án thay đổi (lưu sườn, lưu / duyệt kịch bản…)

    def __init__(self, window):
        from PySide6.QtWidgets import QScrollArea
        super().__init__()
        self.window = window
        self.api = window.api
        self.info = None
        self.busy = False
        self.ui = {"outline": "", "review": "", "task": "", "scene": 0}
        self.f = {}
        self.visible_now = False
        self._loading = False
        self._again = None      # render() được gọi khi đang tải: tải lại ngay sau đó (giá trị quiet)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.tab_actions = QHBoxLayout()
        self.tab_actions.setSpacing(10)
        self.tab_actions.addStretch(1)
        lay.addLayout(self.tab_actions)
        self.area = QScrollArea()
        self.area.setObjectName("plainScroll")
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setWidgetResizable(True)
        lay.addWidget(self.area, 1)
        self._set_body(label("Đang tải…", "muted"))

    # ------------------------------------------------------------------ vòng đời
    def toast(self, message, error=False):
        self.window.toast(message, error)

    def on_show(self):
        self.visible_now = True
        self.load()

    def on_hide(self):
        self.visible_now = False

    def load(self, *_):
        """Tải quyền rồi dựng lại bảng. Quyền lỗi (chưa đăng nhập…) hiện lý do thay vì để trống."""
        def ok(info):
            self.info = info
            self.render()

        def fail(e):
            self._show_error(e)
        run_async(lambda: self.c("overview"), ok, fail)

    def _show_error(self, e):
        self.set_actions()
        w, lay = self.page()
        lay.addWidget(label(str(e), "error"))
        lay.addStretch(1)
        self._set_body(w)

    def render(self, quiet=False):
        if self.info is None:
            return
        if self._loading:
            # Dữ liệu đang tải có thể là của dự án / bộ lọc trước: bỏ kết quả đó và tải lại, không dựng bảng cũ lên
            # (bảng cũ + dự án mới = bấm Lưu ghi cảnh của dự án này đè sang dự án kia).
            self._again = quiet if self._again is None else (self._again and quiet)
            return
        self._loading = True

        def rerun():
            again, self._again = self._again, None
            if again is None:
                return False
            self.render(again)
            return True

        def ok(data):
            self._loading = False
            if rerun():
                return
            self.f = {}
            w = self.build(data)
            pos = self.area.verticalScrollBar().value() if quiet else 0
            self._set_body(w)
            if quiet:
                from PySide6.QtCore import QTimer
                QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(pos))

        def fail(e):
            self._loading = False
            if not rerun() and not quiet:
                self._show_error(e)
        run_async(self.load_data, ok, fail)

    def poll_task(self, tid, finished, text, tries=5):
        """Hỏi tác vụ Agent 3 giây một lần tới khi xong rồi gọi finished(tác vụ). Lỗi mạng thoáng qua thì hỏi tiếp;
        lỗi liên tiếp `tries` lần thì báo cho người dùng (trước đây bỏ theo dõi trong im lặng)."""
        from PySide6.QtCore import QTimer
        errors = [0]

        def tick():
            def got(t):
                errors[0] = 0
                if t.get("state") == "Running":
                    QTimer.singleShot(3000, tick)
                else:
                    finished(t)

            def fail(e):
                errors[0] += 1
                if errors[0] < tries:
                    QTimer.singleShot(3000, tick)
                else:
                    self.toast(f"{text}: không theo dõi được tác vụ ({e}). Xem Nhật ký chạy rồi mở lại bước này.", True)
            run_async(lambda: self.c("task", {"id": tid}), got, fail)
        QTimer.singleShot(3000, tick)

    refresh_tab = render

    def load_data(self):  # pragma: no cover - lớp con cài
        raise NotImplementedError

    def build(self, data):  # pragma: no cover - lớp con cài
        raise NotImplementedError

    # ------------------------------------------------------------------ khung
    def _set_body(self, widget):
        old = self.area.takeWidget()
        if old is not None:
            old.deleteLater()
        self.area.setWidget(widget)

    def set_actions(self, *widgets):
        """Nút bên phải thanh công cụ của bảng (So sánh diff, Duyệt, Đưa vào hàng đợi…)."""
        while self.tab_actions.count():
            it = self.tab_actions.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.tab_actions.addStretch(1)
        for x in widgets:
            if x is not None:
                self.tab_actions.addWidget(x, 0, Qt.AlignBottom)
