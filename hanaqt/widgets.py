"""Widget dùng chung: thẻ, nhãn, toast, hộp xác nhận, bảng, và bộ thành phần của design system
(tiêu đề trang, thẻ số liệu, nhãn trạng thái, tab segmented, công tắc, ghi chú)."""
import weakref

from PySide6.QtCore import Property, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QAbstractItemView,
                               QHeaderView)

from . import icons, theme

# ---- icon theo theme: đăng ký widget để vẽ lại khi đổi sáng/tối ----
_THEME = {"name": "dark"}
_THEMED = weakref.WeakKeyDictionary()   # widget -> callable(palette)


def colors():
    return theme.palette(_THEME["name"])


def set_theme(name):
    _THEME["name"] = name
    c = colors()
    for widget, apply in list(_THEMED.items()):
        try:
            apply(c)
        except RuntimeError:  # widget C++ đã bị xoá
            pass


def themed(widget, apply):
    """apply(palette) chạy ngay và mỗi lần đổi theme."""
    _THEMED[widget] = apply
    apply(colors())
    return widget


def set_icon(btn, name, role="text", active_role=None, size=16):
    """Gắn icon nét cho QPushButton/QToolButton; role là khoá màu trong palette."""
    btn.setIconSize(QSize(size, size))
    return themed(btn, lambda c: btn.setIcon(icons.icon(name, c[role], c[active_role] if active_role else None, size)))


def label(text="", kind=None, wrap=True):
    w = QLabel(text)
    if kind:
        w.setObjectName(kind)
    w.setWordWrap(wrap)
    w.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return w


def button(text, primary=False, danger=False, slot=None, tip=None, icon=None):
    b = QPushButton(("  " + text) if icon and text else text)
    if icon:
        set_icon(b, icon, "accent_text" if primary else ("danger" if danger else "text"))
    if primary:
        b.setProperty("primary", True)
    if danger:
        b.setProperty("danger", True)
    if slot:
        b.clicked.connect(slot)
    if tip:
        b.setToolTip(tip)
    return b


def card(layout_cls=QVBoxLayout):
    frame = QFrame()
    frame.setObjectName("card")
    lay = layout_cls(frame)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(9)
    return frame, lay


def section(title=None, *actions, subtitle=None):
    """Thẻ có tiêu đề lớn (h2) và nút bên phải, như các khối 'Hàng đợi', 'Chạy & nhật ký'."""
    frame, lay = card()
    frame.setObjectName("section")
    if title is not None:
        head = QHBoxLayout()
        head.setSpacing(8)
        frame.title = label(title, "h2", wrap=False)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(frame.title)
        if subtitle:
            frame.subtitle = label(subtitle, "muted")
            col.addWidget(frame.subtitle)
        head.addLayout(col, 1)
        for a in actions:
            if a is not None:
                head.addWidget(a)
        lay.addLayout(head)
    return frame, lay


def page_header(eyebrow, title, subtitle="", actions=()):
    """Khối đầu trang: dòng nhỏ chữ tím, tiêu đề lớn, mô tả, nút hành động bên phải."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 4)
    lay.setSpacing(8)
    col = QVBoxLayout()
    col.setSpacing(3)
    w.eyebrow = label(eyebrow.upper(), "eyebrow", wrap=False)
    w.title = label(title, "pageTitle", wrap=False)
    w.subtitle = label(subtitle, "pageSub")
    col.addWidget(w.eyebrow)
    col.addWidget(w.title)
    col.addWidget(w.subtitle)
    lay.addLayout(col, 1)
    w.subtitle.setVisible(bool(subtitle))  # sau khi gắn vào w: hiện widget chưa có cha sẽ thành cửa sổ riêng
    w.actions = QHBoxLayout()
    w.actions.setSpacing(8)
    for a in actions:
        w.actions.addWidget(a)
    lay.addLayout(w.actions)
    lay.setAlignment(w.actions, Qt.AlignVCenter)
    return w


class FitStack(QWidget):
    """Như QStackedWidget nhưng chỉ cao bằng trang đang mở: trang khác bị ẩn nên không tính vào bố cục
    (QStackedWidget lấy trang cao nhất → tab ngắn bị giãn, chừa khoảng trống lớn)."""
    currentChanged = Signal(int)

    def __init__(self):
        super().__init__()
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._pages = []
        self._index = -1

    def addWidget(self, page):
        self._pages.append(page)
        self._lay.addWidget(page)
        page.setVisible(len(self._pages) == 1)
        if self._index < 0:
            self._index = 0
            self.currentChanged.emit(0)
        return len(self._pages) - 1

    def count(self):
        return len(self._pages)

    def widget(self, index):
        return self._pages[index] if 0 <= index < len(self._pages) else None

    def currentIndex(self):
        return self._index

    def currentWidget(self):
        return self.widget(self._index)

    def setCurrentIndex(self, index):
        if index == self._index or not 0 <= index < len(self._pages):
            return
        for i, page in enumerate(self._pages):
            page.setVisible(i == index)
        self._index = index
        self.currentChanged.emit(index)

    def setCurrentWidget(self, page):
        if page in self._pages:
            self.setCurrentIndex(self._pages.index(page))


class DropZone(QFrame):
    """Ô nét đứt: bấm để chọn thư mục / file ZIP, hoặc kéo thả vào. self.path = đường dẫn đã chọn."""
    changed = Signal(str)

    def __init__(self, title="Chọn thư mục / ZIP kỹ năng", sub="Kiểm tra cấu trúc và an toàn trước khi nhập staging"):
        super().__init__()
        self.setObjectName("dropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(112)
        self.path = ""
        self.default_sub = sub
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(4)
        lay.addStretch(1)
        self.icon = QLabel()
        self.icon.setAlignment(Qt.AlignCenter)
        themed(self.icon, lambda c: self.icon.setPixmap(icons.pixmap("folder", c["accent_fg"], 20)))
        lay.addWidget(self.icon)
        self.title = label(title, "strong", wrap=False)
        self.title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title)
        self.sub = label(sub, "small")
        self.sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.sub)
        lay.addStretch(1)

    def set_path(self, path):
        self.path = str(path or "")
        self.sub.setText(self.path or self.default_sub)
        self.sub.setToolTip(self.path)
        self.changed.emit(self.path)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            from PySide6.QtGui import QCursor
            from PySide6.QtWidgets import QFileDialog, QMenu
            menu = QMenu(self)
            folder = menu.addAction("Chọn thư mục kỹ năng…")
            zipped = menu.addAction("Chọn file ZIP…")
            chosen = menu.exec(QCursor.pos())
            if chosen is folder:
                path = QFileDialog.getExistingDirectory(self, "Thư mục kỹ năng")
            elif chosen is zipped:
                path = QFileDialog.getOpenFileName(self, "Gói kỹ năng ZIP", "", "ZIP (*.zip)")[0]
            else:
                path = ""
            if path:
                self.set_path(path)
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.set_path(urls[0])
            event.acceptProposedAction()


class Pill(QLabel):
    """Nhãn trạng thái bo tròn: kind ∈ ok / warn / danger / info / accent / muted."""

    def __init__(self, text="", kind="muted"):
        super().__init__(text)
        self.setObjectName("pill")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.set(text, kind)

    def set(self, text, kind=None):
        self.setText(text)
        if kind and kind != self.property("kind"):
            self.setProperty("kind", kind)
            self.style().unpolish(self)
            self.style().polish(self)
        # Chưa có cha mà gọi setVisible(True) thì Qt hiện nó thành cửa sổ riêng (ô trống có nút ─ □ ✕ trên Windows).
        if text and self.parentWidget() is None:
            return
        self.setVisible(bool(text))


def pill(text="", kind="muted"):
    return Pill(text, kind)


class StatCard(QFrame):
    """Thẻ số liệu: icon vuông, nhãn nhỏ, số lớn, dòng phụ."""

    def __init__(self, icon_name, caption, value="—", sub=""):
        super().__init__()
        self.setObjectName("stat")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)
        self.icon = QLabel()
        self.icon.setObjectName("statIcon")
        self.icon.setFixedSize(36, 36)
        self.icon.setAlignment(Qt.AlignCenter)
        themed(self.icon, lambda c: self.icon.setPixmap(icons.pixmap(icon_name, c["accent_fg"], 18)))
        lay.addWidget(self.icon, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(1)
        self.caption = label(caption, "statLabel", wrap=False)
        self.value = label(str(value), "statValue", wrap=False)
        self.sub = label(sub, "statSub", wrap=False)
        for x in (self.caption, self.value, self.sub):
            col.addWidget(x)
        lay.addLayout(col, 1)
        self.sub.setVisible(bool(sub))  # sau khi gắn vào thẻ: hiện widget chưa có cha sẽ thành cửa sổ riêng

    def set(self, value, sub=None):
        self.value.setText(str(value))
        if sub is not None:
            self.sub.setText(sub)
            self.sub.setVisible(bool(sub))


def stat_row(*cards):
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(12)
    for x in cards:
        lay.addWidget(x, 1)
    return w


class Segmented(QFrame):
    """Nhóm tab dạng viên (Muse | Veo 3, Tất cả | Chờ | …). changed(key) khi đổi."""
    changed = Signal(str)

    def __init__(self, options, current=None):
        super().__init__()
        self.setObjectName("segmented")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(4, 4, 4, 4)
        self.lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        self.set_options(options, current)

    def set_options(self, options, current=None):
        """options: list (key, text) hoặc list text."""
        keep = current or self.current()
        for b in self.buttons.values():
            self.group.removeButton(b)
            b.deleteLater()
        self.buttons = {}
        for opt in options:
            key, text = opt if isinstance(opt, (tuple, list)) else (opt, opt)
            b = QPushButton(text)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
            self.group.addButton(b)
            self.lay.addWidget(b)
            self.buttons[key] = b
        if self.buttons:
            self.set_current(keep if keep in self.buttons else next(iter(self.buttons)))

    def set_text(self, key, text):
        if key in self.buttons:
            self.buttons[key].setText(text)

    def current(self):
        for k, b in getattr(self, "buttons", {}).items():
            if b.isChecked():
                return k
        return None

    def set_current(self, key):
        if key in self.buttons:
            self.buttons[key].setChecked(True)


class Switch(QAbstractButton):
    """Công tắc bật/tắt kiểu iOS; dùng như QCheckBox (isChecked/setChecked/toggled)."""

    def __init__(self, text="", checked=False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setText(text)
        self.setCursor(Qt.PointingHandCursor)
        self._pos = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(120)
        self.toggled.connect(self._animate)

    def _animate(self, on):
        self._anim.stop()
        if not self.isVisible():
            self._set(1.0 if on else 0.0)
            return
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def _get(self):
        return self._pos

    def _set(self, v):
        self._pos = v
        self.update()

    knob = Property(float, _get, _set)

    def sizeHint(self):
        w = 34 + (self.fontMetrics().horizontalAdvance(self.text()) + 10 if self.text() else 0)
        return QSize(w, 22)

    def paintEvent(self, _event):
        c = colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        x0 = self.width() - 34 if self.text() else 0
        track = QRectF(x0, 3, 34, 18)
        on = QColor(c["accent"])
        off = QColor(c["border2"])
        t = self._pos
        mix = QColor(int(off.red() + (on.red() - off.red()) * t), int(off.green() + (on.green() - off.green()) * t),
                     int(off.blue() + (on.blue() - off.blue()) * t))
        if not self.isEnabled():
            mix.setAlpha(110)
        p.setPen(Qt.NoPen)
        p.setBrush(mix)
        p.drawRoundedRect(track, 9, 9)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(x0 + 2 + t * 16, 5, 14, 14))
        if self.text():
            p.setPen(QColor(c["text"] if self.isEnabled() else c["faint"]))
            p.drawText(QRectF(0, 0, x0 - 8, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        p.end()


def switch_row(text, switch=None):
    """Dòng 'Nhãn ............ [công tắc]'."""
    sw = switch or Switch()
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 2, 0, 2)
    lay.addWidget(label(text, wrap=True), 1)
    lay.addWidget(sw)
    w.switch = sw
    return w


def note(text, kind="accent", icon_name="help"):
    """Hộp ghi chú một dòng có icon (ví dụ 'Kiểm thử là kiểm tra tĩnh/giả lập…')."""
    frame = QFrame()
    frame.setObjectName("note")
    frame.setProperty("kind", kind)
    lay = QHBoxLayout(frame)
    lay.setContentsMargins(12, 9, 12, 9)
    lay.setSpacing(9)
    ic = QLabel()
    ic.setFixedSize(16, 16)
    role = {"ok": "success", "warn": "warn", "danger": "danger", "info": "info"}.get(kind, "accent_fg")
    themed(ic, lambda c: ic.setPixmap(icons.pixmap(icon_name, c[role], 16)))
    frame.text = label(text)
    frame.text.setTextFormat(Qt.RichText)
    lay.addWidget(ic, 0, Qt.AlignTop)
    lay.addWidget(frame.text, 1)
    return frame


def field(caption, widget):
    """Nhãn nhỏ đậm phía trên + ô nhập (bố cục form trong ảnh)."""
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    lay.addWidget(label(caption, "fieldLabel", wrap=False))
    lay.addWidget(widget)
    w.input = widget
    return w


def kv_row(key, value_widget=None):
    """Dòng khoá–giá trị có gạch dưới (Chi tiết bản quyền, Thông tin kỹ năng)."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 6, 0, 6)
    lay.addWidget(label(key, "kv", wrap=False))
    lay.addStretch(1)
    v = value_widget if value_widget is not None else label("—", "kvValue", wrap=False)
    lay.addWidget(v)
    w.value = v
    return w


def hline():
    line = QFrame()
    line.setObjectName("hline")
    return line


def row(*widgets, stretch_end=True):
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    for x in widgets:
        if x is None:
            lay.addStretch(1)
        else:
            lay.addWidget(x)
    if stretch_end:
        lay.addStretch(1)
    return w


def confirm(parent, text, title="Xác nhận"):
    return QMessageBox.question(parent, title, text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes


def table(headers, stretch_col=None):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setAlternatingRowColors(True)
    t.setWordWrap(True)
    h = t.horizontalHeader()
    h.setSectionResizeMode(QHeaderView.ResizeToContents)
    if stretch_col is not None:
        h.setSectionResizeMode(stretch_col, QHeaderView.Stretch)
    return t


def fill(t, rows):
    """rows: list các list giá trị (str hoặc QWidget)."""
    sorting = t.isSortingEnabled()
    t.setSortingEnabled(False)
    try:
        t.setRowCount(len(rows))
        for r, values in enumerate(rows):
            for c, value in enumerate(values):
                if isinstance(value, QWidget):
                    t.setItem(r, c, None)
                    t.setCellWidget(r, c, value)
                else:
                    if t.cellWidget(r, c) is not None:
                        t.removeCellWidget(r, c)
                    item = QTableWidgetItem("" if value is None else str(value))
                    item.setToolTip(item.text() if len(item.text()) > 40 else "")
                    t.setItem(r, c, item)
        t.resizeRowsToContents()
    finally:
        t.setSortingEnabled(sorting)


class Toast(QFrame):
    """Thông báo nổi góc dưới, giống #toast của bản web."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("toast")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setMaximumWidth(520)
        # bôi đen / chép được nội dung lỗi để gửi hỗ trợ; bấm vào thông báo (ngoài chữ) để đóng
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Bấm để đóng · bôi đen chữ để sao chép")
        lay.addWidget(self.text)
        self.timer = QTimer(self, singleShot=True, timeout=self.hide)
        self.hide()

    @staticmethod
    def duration(message, error=False):
        """Thời gian hiện (ms): lỗi lâu hơn, câu dài thêm thời gian đọc (tối đa 30 giây)."""
        base = 12000 if error else 5500
        return min(30000, base + max(0, len(str(message)) - 80) * 60)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.timer.stop()
            self.hide()
        super().mousePressEvent(event)

    def show_message(self, message, error=False):
        self.text.setText(str(message))
        self.setProperty("error", bool(error))
        self.style().unpolish(self)
        self.style().polish(self)
        self.adjustSize()
        p = self.parentWidget()
        self.move(p.width() - self.width() - 24, p.height() - self.height() - 24)
        self.show()
        self.raise_()
        self.timer.start(self.duration(message, error))


class Stepper(QWidget):
    """Thanh bước 1…n (Nhận video → … → Hoàn tất): vòng tròn nối nhau, bước xong có dấu ✓, bước đang chạy tô tím.
    set_steps([(text, state)]) với state ∈ done / active / error / waiting."""

    def __init__(self):
        super().__init__()
        self.steps = []
        self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_steps(self, steps):
        self.steps = list(steps)
        self.update()

    def sizeHint(self):
        return QSize(600, 56)

    def paintEvent(self, _e):
        n = len(self.steps)
        if not n:
            return
        c = colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        slot = w / n
        cy, r = 16, 12
        xs = [slot * (i + .5) for i in range(n)]
        for i in range(n - 1):
            done = self.steps[i][1] == "done"
            p.setPen(QPen(QColor(c["success"] if done else c["border2"]), 1.2))
            p.drawLine(QPointF(xs[i] + r + 2, cy), QPointF(xs[i + 1] - r - 2, cy))
        f = QFont(self.font())
        for i, (text, state) in enumerate(self.steps):
            x = xs[i]
            if state == "done":
                p.setPen(QPen(QColor(c["success_line"]), 1.2))
                p.setBrush(QColor(c["success_soft"]))
                p.drawEllipse(QPointF(x, cy), r, r)
                p.drawPixmap(int(x - 7), int(cy - 7), icons.pixmap("check", c["success"], 14))
            elif state == "error":
                p.setPen(QPen(QColor(c["danger_line"]), 1.2))
                p.setBrush(QColor(c["danger_soft"]))
                p.drawEllipse(QPointF(x, cy), r, r)
                p.drawPixmap(int(x - 7), int(cy - 7), icons.pixmap("x", c["danger"], 14))
            else:
                active = state == "active"
                p.setPen(QPen(QColor(c["accent_line"] if active else c["border2"]), 3 if active else 1.2))
                p.setBrush(QColor(c["accent"] if active else c["panel2"]))
                p.drawEllipse(QPointF(x, cy), r, r)
                f.setPointSizeF(max(7.0, self.font().pointSizeF() * .78))
                f.setBold(True)
                p.setFont(f)
                p.setPen(QColor("#ffffff" if active else c["muted"]))
                p.drawText(QRectF(x - r, cy - r, 2 * r, 2 * r), Qt.AlignCenter, str(i + 1))
            f.setPointSizeF(max(7.5, self.font().pointSizeF() * .9))
            f.setBold(state == "active")
            p.setFont(f)
            p.setPen(QColor(c["accent"] if state == "active" else c["danger"] if state == "error" else c["muted"]))
            p.drawText(QRectF(x - slot / 2 + 2, cy + r + 6, slot - 4, 18), Qt.AlignHCenter | Qt.AlignTop,
                       p.fontMetrics().elidedText(text, Qt.ElideRight, int(slot - 6)))
        p.end()
