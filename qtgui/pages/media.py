"""Thư viện Video & Ảnh (mediaView): lọc, xem, tải ảnh lên, đổi tên/nhóm, xóa hàng loạt."""
import os
import time
from pathlib import Path
from urllib.parse import quote, urlencode

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout)

from ..api import ApiError, run_async
from ..base import Page
from ..widgets import button, confirm, label, row

CATEGORIES = {"character": "Nhân vật", "product": "Sản phẩm", "reference": "Tham chiếu", "other": "Khác"}
SOURCES = {"uploaded": "Tải lên", "generated": "Do tool tạo", "imported": "Nhập từ thư mục"}
EXTS = (".jpg", ".jpeg", ".png", ".webp")


def size_text(n):
    n = int(n or 0)
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


class MediaPage(Page):
    key = "media"
    title = "Thư viện Video & Ảnh"

    def __init__(self, window):
        super().__init__(window)
        self.items = []
        self.limits = {"max_file_mb": 20, "max_batch": 50}
        self.type = ""
        self.category = ""
        self.thumbs = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.addWidget(label("Thư viện Video & Ảnh", "h1"))
        lay.addWidget(label("Ảnh bạn tải lên, ảnh nhân vật và video Muse do tool tạo. Lưu trên máy.", "muted"))
        lay.addWidget(row(button("📁 Mở thư mục", slot=self.open_folder), button("⟳ Làm mới", slot=self.load),
                          button("+ Tải ảnh lên", primary=True, slot=self.upload)))
        self.total = label("", "muted", wrap=False)
        tbuttons, cbuttons = [], []
        self.type_group, self.cat_group = QButtonGroup(self), QButtonGroup(self)
        for value, text in (("", "Tất cả"), ("image", "Ảnh"), ("video", "Video")):
            b = self._tab(text, self.type_group, lambda v=value: self._set("type", v))
            b.setChecked(value == "")
            tbuttons.append(b)
        for value, text in (("", "Mọi nhóm"), ("character", "Nhân vật"), ("product", "Sản phẩm"), ("reference", "Tham chiếu")):
            b = self._tab(text, self.cat_group, lambda v=value: self._set("category", v))
            b.setChecked(value == "")
            cbuttons.append(b)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm theo tên…")
        self.search.setMaxLength(100)
        self._search_timer = QTimer(self, singleShot=True, interval=300, timeout=self.load)
        self.search.textChanged.connect(lambda _t: self._search_timer.start())
        lay.addWidget(row(self.total, *tbuttons, *cbuttons, None, self.search, stretch_end=False))
        self.limits_label = label("", "muted")
        lay.addWidget(self.limits_label)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(160, 120))
        self.list.setGridSize(QSize(190, 190))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setWordWrap(True)
        self.list.itemDoubleClicked.connect(lambda it: self.preview(it.data(Qt.UserRole)))
        self.list.itemSelectionChanged.connect(self._selection)
        lay.addWidget(self.list, 1)
        self.sel_label = label("", "muted", wrap=False)
        self.btn_view = button("Xem", slot=lambda: self._one(self.preview))
        self.btn_rename = button("Đổi tên / nhóm", slot=lambda: self._one(self.edit))
        self.btn_download = button("Tải", slot=lambda: self._one(self.download))
        self.btn_delete = button("✕ Xóa đã chọn", danger=True, slot=self.delete_selected)
        lay.addWidget(row(self.sel_label, self.btn_view, self.btn_rename, self.btn_download, self.btn_delete))
        self._selection()

    def _tab(self, text, group, slot):
        b = QPushButton(text)
        b.setCheckable(True)
        b.setProperty("tab", True)
        b.clicked.connect(slot)
        group.addButton(b)
        return b

    def _set(self, attr, value):
        setattr(self, attr, value)
        self.load()

    def on_show(self):
        super().on_show()
        self.load()

    def load(self):
        params = {k: v for k, v in (("type", self.type), ("category", self.category), ("q", self.search.text().strip())) if v}
        run_async(lambda: self.api.get("/api/media?" + urlencode(params)), self._got, lambda e: self.toast(e, True))

    def _got(self, data):
        self.items = data.get("items") or []
        self.limits = data.get("limits") or self.limits
        self.total.setText(f"{(data.get('totals') or {}).get('all', len(self.items))} media")
        self.limits_label.setText(f"JPG, JPEG, PNG, WEBP · tối đa {self.limits['max_file_mb']} MB mỗi ảnh · "
                                  f"{self.limits['max_batch']} ảnh mỗi lần")
        self.list.clear()
        for item in self.items:
            image = item.get("media_type") == "image"
            used = int(item.get("used_by_jobs") or 0) + int(item.get("used_by_characters") or 0)
            tags = [("Ảnh" if image else "Video"), CATEGORIES.get(item.get("category"), item.get("category") or ""),
                    SOURCES.get(item.get("source_type"), "")]
            if item.get("running"):
                tags.append("Đang chạy")
            elif used:
                tags.append(f"Đang dùng · {used}")
            dims = "Video MP4" if not image else (f"{item['width']}×{item['height']} px" if item.get("width") else "Ảnh")
            text = f"{item.get('display_name')}\n{dims} · {size_text(item.get('file_size'))}\n{' · '.join(t for t in tags if t)}"
            it = QListWidgetItem(text if item.get("available") else text + "\n(File không còn trên máy)")
            it.setData(Qt.UserRole, item)
            it.setToolTip(text + "\n" + time.strftime("%d/%m/%Y %H:%M", time.localtime(float(item.get("created_at") or 0))))
            if item["id"] in self.thumbs:
                it.setIcon(self.thumbs[item["id"]])
            elif image and item.get("available"):
                self._thumb(item["id"], it)
            self.list.addItem(it)
        self._selection()

    def _thumb(self, media_id, it):
        def done(data):
            pix = QPixmap()
            if pix.loadFromData(data):
                icon = QIcon(pix)
                self.thumbs[media_id] = icon
                try:
                    it.setIcon(icon)
                except RuntimeError:
                    pass
        run_async(lambda: self.api.get_bytes(f"/api/media/item/{media_id}/thumbnail"), done, lambda _e: None)

    def _selected(self):
        return [it.data(Qt.UserRole) for it in self.list.selectedItems()]

    def _selection(self):
        n = len(self.list.selectedItems())
        self.sel_label.setText(f"{n} đã chọn")
        for b in (self.btn_view, self.btn_rename, self.btn_download):
            b.setEnabled(n == 1)
        self.btn_delete.setEnabled(n > 0)

    def _one(self, fn):
        items = self._selected()
        if len(items) == 1:
            fn(items[0])

    def preview(self, item):
        if not item.get("available"):
            return self.toast("File không còn trên máy.", True)
        QDesktopServices.openUrl(QUrl(f"{self.api.origin}/api/media/item/{item['id']}/file"))

    def download(self, item):
        QDesktopServices.openUrl(QUrl(f"{self.api.origin}/api/media/item/{item['id']}/download"))

    def edit(self, item):
        dialog = QDialog(self)
        dialog.setWindowTitle("Sửa media")
        form = QFormLayout(dialog)
        name = QLineEdit(item.get("display_name", ""))
        cat = QComboBox()
        for v, t in CATEGORIES.items():
            cat.addItem(t, v)
        cat.setCurrentIndex(max(0, cat.findData(item.get("category"))))
        form.addRow("Tên hiển thị", name)
        form.addRow("Nhóm", cat)
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.accepted.connect(dialog.accept)
        box.rejected.connect(dialog.reject)
        form.addRow(box)
        if dialog.exec() != QDialog.Accepted or not name.text().strip():
            return
        body = {"display_name": name.text().strip(), "category": cat.currentData()}
        self.call(lambda: self.api.call("PATCH", f"/api/media/item/{item['id']}", body), lambda _r: self.load(),
                  "Đã lưu.", refresh=False)

    def delete_selected(self):
        ids = [i["id"] for i in self._selected()]
        if not ids or not confirm(self, f"Xóa {len(ids)} media khỏi thư viện?" if len(ids) > 1 else "Xóa media này khỏi thư viện?"):
            return

        def first():
            try:
                return self.api.post("/api/media/delete-batch", {"ids": ids})
            except ApiError as error:
                if not error.payload.get("needs_confirm"):
                    raise
                return {"needs_confirm": True, "error": str(error), "dependencies": error.payload.get("dependencies") or {}}

        def handled(result):
            if result.get("needs_confirm"):
                deps = list(result["dependencies"].values())
                jobs = {j.get("name") for d in deps for j in d.get("jobs", [])}
                chars = {c.get("name") for d in deps for c in d.get("characters", [])}
                detail = "\n".join(x for x in (f"Prompt: {', '.join(sorted(jobs)[:8])}" if jobs else "",
                                                f"Nhân vật: {', '.join(sorted(chars)[:8])}" if chars else "") if x)
                if not confirm(self, f"{result['error']}\n\n{detail}\n\nVẫn bỏ khỏi thư viện?"):
                    return
                return self.call(lambda: self.api.post("/api/media/delete-batch", {"ids": ids, "confirmed": True}), done, refresh=False)
            done(result)

        def done(result):
            self.toast(f"Đã xóa {result.get('deleted')} media" + (
                f"; {result['hidden']} media chỉ được ẩn (file được giữ cho prompt/nhân vật hoặc là video kết quả)" if result.get("hidden") else "") + ".")
            self.load()
        self.call(first, handled, refresh=False)

    def open_folder(self):
        self.post("/api/media/open-folder", {}, refresh=False)

    def upload(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Chọn ảnh", "", "Ảnh (*.jpg *.jpeg *.png *.webp)")
        self.upload_files(files)

    def upload_files(self, files):
        files = list(files)
        if not files:
            return
        if len(files) > self.limits["max_batch"]:
            self.toast(f"Mỗi lần tải tối đa {self.limits['max_batch']} ảnh; đã lấy {self.limits['max_batch']} ảnh đầu.", True)
            files = files[: self.limits["max_batch"]]
        limit = self.limits["max_file_mb"] * 1048576

        def work():
            ok = dup = failed = 0
            errors = []
            for path in files:
                p = Path(path)
                if p.suffix.lower() not in EXTS:
                    failed += 1
                    errors.append(f"{p.name}: chỉ nhận JPG, JPEG, PNG, WEBP.")
                    continue
                size = p.stat().st_size if p.exists() else 0
                if not size or size > limit:
                    failed += 1
                    errors.append(f"{p.name}: {'file trống' if not size else 'vượt quá giới hạn dung lượng'}.")
                    continue
                try:
                    data = self.api.call("POST", "/api/media/upload", raw=p.read_bytes(),
                                         headers={"X-Image-Name": quote(p.name)})
                    if data.get("duplicate"):
                        dup += 1
                    else:
                        ok += 1
                except ApiError as error:
                    failed += 1
                    errors.append(f"{p.name}: {error}")
            return ok, dup, failed, errors

        def done(result):
            ok, dup, failed, errors = result
            self.toast(f"Tải lên: {ok} ảnh mới{f', {dup} ảnh trùng (dùng ảnh đã có)' if dup else ''}"
                       f"{f', {failed} ảnh lỗi' if failed else ''}." + ("\n" + "\n".join(errors[:5]) if errors else ""),
                       bool(failed) and not ok and not dup)
            self.load()
        self.call(work, done, refresh=False)
