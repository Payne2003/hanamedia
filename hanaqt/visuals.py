"""Thành phần hình ảnh dùng chung: khung ảnh cảnh (vẽ minh họa hoặc ảnh thật), tải ảnh nền, hộp chọn ảnh thư viện."""
import hashlib

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QListWidget, QListWidgetItem,
                               QVBoxLayout, QWidget)

from . import icons
from .api import run_async
from .widgets import colors, label

# Bảng màu trời / núi cho ảnh minh họa khi chưa có ảnh thật (ổn định theo id).
SCENES = [
    ("#d9a066", "#7a5a3a", "#3b2c22", "#f5d9a0"),   # hoàng hôn cam
    ("#7fb3ad", "#4d7470", "#2a3d3c", "#f2dfa0"),   # xanh ngọc
    ("#a7b4d8", "#5e6890", "#30364f", "#f4dd9a"),   # núi tím xanh
    ("#c98b8b", "#7c5163", "#3b2a33", "#f2cfa0"),   # hồng chiều
    ("#a58bd6", "#6b55a3", "#352a55", "#f5dca0"),   # tím huyền ảo
]

_PIXMAPS = {}


def seed_index(seed, n=len(SCENES)):
    return int(hashlib.md5(str(seed).encode()).hexdigest()[:6], 16) % n


def load_pixmap(api, path, callback):
    """Tải ảnh qua backend (có khóa phiên) ở luồng nền, gọi callback(QPixmap) trên luồng giao diện; có cache."""
    if path in _PIXMAPS:
        callback(_PIXMAPS[path])
        return

    def done(data):
        px = QPixmap()
        if px.loadFromData(data):
            _PIXMAPS[path] = px
            callback(px)
    run_async(lambda: api.get_bytes(path), done, lambda _e: None)


class SceneArt(QWidget):
    """Khung ảnh của thẻ cảnh: ảnh thật (nếu có), ảnh minh họa, hoặc icon trạng thái; chữ phủ góc dưới."""

    def __init__(self, height=113, radius=12, round_bottom=False):
        super().__init__()
        self.setFixedHeight(height)
        self.radius = radius
        self.round_bottom = round_bottom
        self.mode = "status"
        self.seed = ""
        self.pixmap = None
        self.status_icon = "zap"
        self.status_text = ""
        self.caption = ""
        self.caption2 = ""
        self.badge = ""
        self.play = False

    def set(self, mode="status", seed="", status_icon="zap", status_text="", caption="", caption2="", badge="", play=False,
            pixmap=None):
        self.mode, self.seed, self.status_icon, self.status_text = mode, seed, status_icon, status_text
        self.caption, self.caption2, self.badge, self.play = caption, caption2, badge, play
        self.pixmap = pixmap
        self.update()

    def set_pixmap(self, px):
        self.pixmap = px
        self.mode = "image"
        self.update()

    def _clip(self):
        r = QRectF(self.rect())
        path = QPainterPath()
        rad = self.radius
        if self.round_bottom:
            path.addRoundedRect(r, rad, rad)
            return path
        path.moveTo(r.left(), r.bottom())
        path.lineTo(r.left(), r.top() + rad)
        path.quadTo(r.left(), r.top(), r.left() + rad, r.top())
        path.lineTo(r.right() - rad, r.top())
        path.quadTo(r.right(), r.top(), r.right(), r.top() + rad)
        path.lineTo(r.right(), r.bottom())
        path.closeSubpath()
        return path

    def _draw_art(self, p, w, h):
        sky, hill, ground, sun = SCENES[seed_index(self.seed)]
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, QColor(sky))
        g.setColorAt(1, QColor(hill))
        p.fillRect(QRectF(0, 0, w, h), g)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(sun))
        p.drawEllipse(QPointF(w * 0.76, h * 0.22), h * 0.16, h * 0.16)
        p.setBrush(QColor(hill).darker(115))
        p.drawPolygon(QPolygonF([QPointF(-10, h * 0.75), QPointF(w * 0.25, h * 0.38), QPointF(w * 0.55, h * 0.72),
                                 QPointF(w * 0.8, h * 0.45), QPointF(w + 10, h * 0.7), QPointF(w + 10, h), QPointF(-10, h)]))
        p.setBrush(QColor(ground))
        path = QPainterPath()
        path.moveTo(-10, h * 0.86)
        path.cubicTo(w * 0.3, h * 0.72, w * 0.65, h * 0.95, w + 10, h * 0.8)
        path.lineTo(w + 10, h)
        path.lineTo(-10, h)
        path.closeSubpath()
        p.drawPath(path)

    def paintEvent(self, _e):
        c = colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        p.setClipPath(self._clip())
        dark_overlay = True
        if self.mode == "image" and self.pixmap and not self.pixmap.isNull():
            scaled = self.pixmap.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            p.drawPixmap(int((w - scaled.width()) / 2), int((h - scaled.height()) / 2), scaled)
        elif self.mode in ("art", "image"):
            self._draw_art(p, w, h)
        else:
            dark_overlay = False
            p.fillRect(QRectF(0, 0, w, h), QColor(c["panel2"]))
            ic = icons.pixmap(self.status_icon, c["muted"], 20)
            p.drawPixmap(int(w / 2 - 10), int(h / 2 - 26), ic)
            p.setPen(QColor(c["muted"]))
            f = QFont(self.font())
            f.setPointSizeF(max(7.5, f.pointSizeF() * 0.85))
            p.setFont(f)
            p.drawText(QRectF(0, h / 2 + 2, w, 18), Qt.AlignHCenter | Qt.AlignTop, self.status_text)
        if dark_overlay:
            g = QLinearGradient(0, h * 0.5, 0, h)
            g.setColorAt(0, QColor(0, 0, 0, 0))
            g.setColorAt(1, QColor(0, 0, 0, 150))
            p.fillRect(QRectF(0, 0, w, h), g)
        if self.play:
            p.setPen(QPen(QColor(255, 255, 255, 120), 1))
            p.setBrush(QColor(20, 22, 35, 170))
            p.drawEllipse(QPointF(w / 2, h / 2 - 2), 16, 16)
            p.drawPixmap(int(w / 2 - 6), int(h / 2 - 8), icons.pixmap("play", "#ffffff", 12))
        if self.badge:
            f = QFont(self.font())
            f.setPointSizeF(max(7.0, f.pointSizeF() * 0.8))
            f.setBold(True)
            p.setFont(f)
            tw = p.fontMetrics().horizontalAdvance(self.badge) + 16
            box = QRectF(w - tw - 10, 10, tw, 22)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(20, 22, 35, 190))
            p.drawRoundedRect(box, 11, 11)
            p.setPen(QColor("#ffffff"))
            p.drawText(box, Qt.AlignCenter, self.badge)
        if self.caption:
            f = QFont(self.font())
            f.setBold(True)
            f.setPointSizeF(max(7.5, f.pointSizeF() * 0.86))
            p.setFont(f)
            p.setPen(QColor("#ffffff") if dark_overlay else QColor(c["text"]))
            p.drawText(QRectF(11, h - 26, w - 22, 20), Qt.AlignLeft | Qt.AlignVCenter, self.caption)
        p.end()


class ImagePicker(QDialog):
    """Chọn ảnh trong Thư viện Video & Ảnh (GET /api/library), có ảnh thu nhỏ."""
    picked = Signal(list)

    def __init__(self, parent, api, title="Chọn ảnh từ thư viện", multi=True, exclude=(), selected=()):
        super().__init__(parent)
        self.api = api
        self.setWindowTitle(title)
        self.resize(760, 560)
        lay = QVBoxLayout(self)
        self.info = label("Đang tải thư viện…", "muted")
        lay.addWidget(self.info)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(icons.qsize(132))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setSpacing(8)
        self.list.setSelectionMode(QAbstractItemView.MultiSelection if multi else QAbstractItemView.SingleSelection)
        lay.addWidget(self.list, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Chọn")
        buttons.button(QDialogButtonBox.Cancel).setText("Hủy")
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.exclude = set(exclude)
        self.preselect = list(selected)
        run_async(lambda: api.get("/api/library"), self._got, lambda e: self.info.setText(str(e)))

    def _got(self, data):
        images = [i for i in (data or {}).get("images") or [] if i.get("token") not in self.exclude]
        self.info.setText(f"{len(images)} ảnh trong thư viện. Bấm để chọn." if images else
                          "Thư viện chưa có ảnh. Thêm ảnh ở trang Thư viện Video & Ảnh.")
        for img in images:
            item = QListWidgetItem(img.get("name") or "Ảnh")
            item.setData(Qt.UserRole, {"token": img["token"], "name": img.get("name") or "Ảnh"})
            item.setSizeHint(QSize(150, 170))
            self.list.addItem(item)
            if img["token"] in self.preselect:
                item.setSelected(True)
            load_pixmap(self.api, f"/api/media/item/{img['token']}/thumbnail", lambda px, it=item: it.setIcon(QIcon(px)))

    def _ok(self):
        self.picked.emit([i.data(Qt.UserRole) for i in self.list.selectedItems()])
        self.accept()
