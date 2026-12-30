"""Lịch sử / History — Unified searchable history for Scripts, Images, and AI Videos."""
from __future__ import annotations

import os
import time
from pathlib import Path
from urllib.parse import urlencode

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QHeaderView, QLineEdit, QTableWidget, QTableWidgetItem

from ..base import Page, scroll_page
from ..i18n import i18n, tr
from ..widgets import button, label, section


class HistoryPage(Page):
    key = "history"
    title = "Lịch sử"

    def __init__(self, window):
        super().__init__(window)
        self._items: list[dict] = []

        lay = scroll_page(self)
        sec, sl = section(tr("history.title"))
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.kind_combo = QComboBox()
        self._populate_kinds()
        self.kind_combo.currentIndexChanged.connect(lambda _: self.refresh())
        bar.addWidget(self.kind_combo)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(tr("common.search"))
        self.search_edit.returnPressed.connect(self.refresh)
        bar.addWidget(self.search_edit, 1)

        self.refresh_btn = button(tr("common.refresh"), icon="refresh", slot=self.refresh)
        bar.addWidget(self.refresh_btn)
        sl.addLayout(bar)

        self.table = QTableWidget(0, 5)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(420)
        self._set_headers()
        sl.addWidget(self.table)

        act = QHBoxLayout()
        act.setSpacing(8)
        self.copy_btn = button(tr("common.copy"), icon="copy", slot=self._copy_selected)
        self.open_btn = button(tr("common.open_folder"), icon="folder", slot=self._open_selected)
        self.goto_btn = button("Mở trang tương ứng" if i18n.locale == "vi_VN" else "Open Workspace", primary=True, icon="chevron-right", slot=self._goto_selected)
        act.addWidget(self.copy_btn)
        act.addWidget(self.open_btn)
        act.addWidget(self.goto_btn)
        act.addStretch(1)
        self.count_lbl = label("", "muted")
        act.addWidget(self.count_lbl)
        sl.addLayout(act)

        lay.addWidget(sec, 1)
        i18n.languageChanged.connect(self.retranslate_ui)

    def _populate_kinds(self):
        cur = self.kind_combo.currentData() or "all"
        self.kind_combo.blockSignals(True)
        self.kind_combo.clear()
        self.kind_combo.addItem(tr("history.filter.all"), "all")
        self.kind_combo.addItem(tr("history.filter.scripts"), "scripts")
        self.kind_combo.addItem(tr("history.filter.images"), "images")
        self.kind_combo.addItem(tr("history.filter.videos"), "videos")
        idx = self.kind_combo.findData(cur)
        self.kind_combo.setCurrentIndex(max(0, idx))
        self.kind_combo.blockSignals(False)

    def _set_headers(self):
        if i18n.locale == "en_US":
            self.table.setHorizontalHeaderLabels(["Type", "Title / Prompt", "Engine / Preset", "Status", "Updated"])
        else:
            self.table.setHorizontalHeaderLabels(["Loại", "Tiêu đề / Prompt", "Engine / Preset", "Trạng thái", "Cập nhật"])

    def retranslate_ui(self, _locale: str = ""):
        self._populate_kinds()
        self._set_headers()
        self.search_edit.setPlaceholderText(tr("common.search"))
        self.refresh_btn.setText(tr("common.refresh"))
        self.copy_btn.setText(tr("common.copy"))
        self.open_btn.setText(tr("common.open_folder"))
        self.goto_btn.setText("Mở trang tương ứng" if i18n.locale == "vi_VN" else "Open Workspace")

    def on_show(self):
        super().on_show()
        self.refresh()

    def refresh(self):
        kind = self.kind_combo.currentData() or "all"
        q = self.search_edit.text().strip()
        qs = urlencode({"kind": kind, "q": q})
        self._seq = seq = getattr(self, "_seq", 0) + 1  # gõ tìm kiếm nhanh: bỏ kết quả của lần hỏi cũ về trễ
        self.call(lambda: self.api.get(f"/api/history?{qs}"), lambda data: seq == self._seq and self._render(data),
                  on_error=lambda e: seq == self._seq and self.toast(e, True), quiet=True)

    def _render(self, data):
        items = list((data or {}).get("items") or [])
        self._items = items
        self.table.setRowCount(len(items))
        kind_map = {
            "script": "Kịch bản" if i18n.locale == "vi_VN" else "Script",
            "image": "Hình ảnh" if i18n.locale == "vi_VN" else "Image",
            "video": "Video AI" if i18n.locale == "vi_VN" else "AI Video",
        }
        for row, it in enumerate(items):
            ts = time.strftime("%d/%m/%Y %H:%M", time.localtime(float(it.get("updated") or 0))) if it.get("updated") else ""
            vals = [
                kind_map.get(it.get("kind", ""), it.get("kind", "")),
                str(it.get("title") or ""),
                str(it.get("subtitle") or ""),
                self._status_text(it),
                ts,
            ]
            for col, val in enumerate(vals):
                cell = QTableWidgetItem(val)
                if col == 0:
                    cell.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row, col, cell)
        self.count_lbl.setText(f"{len(items)} mục" if i18n.locale == "vi_VN" else f"{len(items)} items")

    @staticmethod
    def _status_text(item):
        status = str(item.get("status") or "")
        if i18n.locale != "vi_VN":
            return status
        from .studio import STATUS_LABEL
        return {**STATUS_LABEL, "ready": "Sẵn sàng", "done": "Xong"}.get(status, status)

    def _selected_item(self) -> dict | None:
        r = self.table.currentRow()
        if 0 <= r < len(self._items):
            return self._items[r]
        return None

    def _copy_selected(self):
        it = self._selected_item()
        if not it:
            return
        QGuiApplication.clipboard().setText(str(it.get("prompt") or it.get("title") or ""))
        self.window.toast("Đã sao chép." if i18n.locale == "vi_VN" else "Copied to clipboard.")

    def _open_selected(self):
        it = self._selected_item()
        if not it:
            return
        p = str(it.get("path") or "")
        if p and os.path.exists(p):
            folder = str(Path(p).parent)
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        elif it.get("kind") == "image":  # API lịch sử không trả đường dẫn ảnh: mở thư mục thư viện chứa ảnh
            self.call(lambda: self.api.post("/api/media/open-folder"), refresh=False)
        else:
            self.window.toast("Mục này chưa có file đầu ra trên máy." if i18n.locale == "vi_VN" else "No local file path available.", error=True)

    def _goto_selected(self):
        it = self._selected_item()
        if not it:
            return
        target = {"script": "agents", "image": "references", "video": "studio"}.get(it.get("kind", ""), "agents")
        self.window.show_page(target)
