"""Lưới thẻ tự co giãn: số cột đổi theo bề rộng (không thanh cuộn ngang, không chừa khoảng trống thừa)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QWidget


class CardGrid(QWidget):
    def __init__(self, min_card=290, spacing=12, parent=None):
        super().__init__(parent)
        self.min_card = min_card
        self.spacing = spacing
        self.cards = []
        self.cols = 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(spacing)

    def set_widgets(self, widgets):
        for w in self.cards:
            w.setParent(None)
            w.deleteLater()
        self.cards = list(widgets)
        self.cols = 0
        self._flow(force=True)

    def columns(self):
        return max(1, (max(self.width(), self.min_card) + self.spacing) // (self.min_card + self.spacing))

    def _flow(self, force=False):
        cols = self.columns()
        if cols == self.cols and not force:
            return
        self.cols = cols
        while self.grid.count():
            self.grid.takeAt(0)
        for i, w in enumerate(self.cards):
            self.grid.addWidget(w, i // cols, i % cols, Qt.AlignTop)
        for c in range(cols):
            self.grid.setColumnStretch(c, 1)
        for c in range(cols, 12):
            self.grid.setColumnStretch(c, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._flow()
