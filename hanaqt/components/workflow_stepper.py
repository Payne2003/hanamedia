"""Thanh bước ngang dùng chung (Viết kịch bản 01–05, Tạo video hàng loạt 01–04).

Mỗi bước là một nút bấm được (nhảy tự do giữa các bước, dữ liệu không mất vì mỗi bước giữ widget riêng) kèm nhãn trạng thái:
current (đang xem) · done · pending · running · error · review (cần duyệt). Không có sidebar dọc.
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from .. import icons
from ..widgets import Pill, colors

STATE_TEXT = {"done": ("Hoàn tất", "ok"), "pending": ("Chưa làm", "muted"), "running": ("Đang chạy", "accent"),
              "error": ("Có lỗi", "danger"), "review": ("Cần duyệt", "warn"), "current": ("Đang xem", "accent")}
STATE_ICON = {"done": "check", "running": "refresh", "error": "alert", "review": "shield"}


class WorkflowStepper(QWidget):
    step_clicked = Signal(str)

    def __init__(self, steps, parent=None):
        """steps: [(key, tiêu đề)]"""
        super().__init__(parent)
        self.keys = [k for k, _ in steps]
        self.titles = dict(steps)
        self.states = {k: "pending" for k in self.keys}
        self.current = self.keys[0] if self.keys else ""
        self.buttons, self.pills = {}, {}
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for i, (key, title) in enumerate(steps, 1):
            col = QVBoxLayout()
            col.setSpacing(3)
            b = QPushButton(f"{i:02d}  {title}".replace("&", "&&"))
            b.setProperty("tab", True)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setObjectName(f"step_{key}")
            b.clicked.connect(lambda _=False, k=key: self.step_clicked.emit(k))
            group.addButton(b)
            pill = Pill(*STATE_TEXT["pending"])
            col.addWidget(b)
            col.addWidget(pill, 0, Qt.AlignHCenter)
            lay.addLayout(col, 1)
            self.buttons[key], self.pills[key] = b, pill
        self.set_current(self.current)

    def set_current(self, key):
        if key not in self.buttons:
            return
        self.current = key
        self.buttons[key].setChecked(True)
        self._paint()

    def set_state(self, key, state, detail=""):
        """state ∈ done / pending / running / error / review."""
        if key in self.states:
            self.states[key] = state
            self.pills[key].setToolTip(detail)
            self.buttons[key].setToolTip(detail or self.titles[key])
            self._paint()

    def state_of(self, key):
        return self.states.get(key, "pending")

    def _paint(self):
        c = colors()
        for key in self.keys:
            state = self.states[key]
            text, kind = STATE_TEXT.get(state, STATE_TEXT["pending"])
            self.pills[key].set(text, kind)
            ic = STATE_ICON.get(state)
            self.buttons[key].setIcon(icons.icon(ic, c["muted"]) if ic else icons.icon("dot", c["border2"]))
            self.buttons[key].setIconSize(icons.qsize(14))
