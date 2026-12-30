"""Thư viện Video & Ảnh (mediaView): lọc, xem, tải ảnh lên, đổi tên/nhóm, xóa hàng loạt."""
import time
from pathlib import Path
from urllib.parse import quote, urlencode

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
                               QGridLayout, QHBoxLayout, QLineEdit, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget)

from ..api import ApiError, run_async
from .. import icons
from ..base import Page, scroll_page
from ..visuals import SceneArt, load_pixmap
from ..widgets import Segmented, StatCard, button, colors, confirm, label, note, page_header, row, stat_row

CATEGORIES = {"character": "Nhân vật", "product": "Sản phẩm", "reference": "Tham chiếu", "other": "Khác"}
SOURCES = {"uploaded": "Tải lên", "generated": "Do tool tạo", "imported": "Nhập từ thư mục"}
EXTS = (".jpg", ".jpeg", ".png", ".webp")


def size_text(n):
    n = int(n or 0)
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


def aspect_text(w, h):
    try:
        r = float(w) / float(h)
    except (TypeError, ValueError, ZeroDivisionError):
        return ""
    for text, val in (("16:9", 16 / 9), ("9:16", 9 / 16), ("1:1", 1), ("4:3", 4 / 3), ("3:4", 3 / 4)):
        if abs(r - val) < .04:
            return text
    return ""


class MediaCard(QFrame):
    """Thẻ media: ảnh thu nhỏ (hoặc khung video), tên, nhóm · nguồn, nút ⋯; ô chọn hiện khi rê chuột / đang chọn."""
    H = 166

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.item = None
        self.setObjectName("jobCard")
        self.setFixedHeight(self.H)
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.art = SceneArt(height=112)
        lay.addWidget(self.art)
        self.check = QCheckBox(self.art)
        self.check.move(10, 9)
        self.check.toggled.connect(lambda on: self.item and self.page.select(self.item["id"], on))
        body = QHBoxLayout()
        body.setContentsMargins(11, 7, 6, 8)
        col = QVBoxLayout()
        col.setSpacing(1)
        self.name = label("", "h3", wrap=False)
        self.sub = label("", "small", wrap=False)
        col.addWidget(self.name)
        col.addWidget(self.sub)
        body.addLayout(col, 1)
        self.more = QToolButton()
        self.more.setText("⋯")
        self.more.setObjectName("topIcon")
        self.more.setPopupMode(QToolButton.InstantPopup)
        self.menu = QMenu(self.more)
        self.menu.aboutToShow.connect(lambda: self.page.fill_menu(self.menu, self.item))
        self.more.setMenu(self.menu)
        body.addWidget(self.more, 0, Qt.AlignVCenter)
        lay.addLayout(body)
        self._hover = False

    def show_item(self, item, selected):
        self.item = item
        image = item.get("media_type") == "image"
        ext = Path(str(item.get("display_name") or "")).suffix.upper().lstrip(".") or ("JPG" if image else "MP4")
        dims = f"{item['width']}×{item['height']}" if item.get("width") else ""
        caption = " · ".join(x for x in ((ext if image else "MP4"), dims) if x)
        badge = aspect_text(item.get("width"), item.get("height"))
        if not item.get("available"):
            self._poster = ""  # ảnh của mục trước tải xong trễ không được vẽ đè lên thẻ này
            self.art.set("status", status_icon="alert", status_text="File không còn trên máy", caption=caption)
        elif image:
            path = f"/api/media/item/{item['id']}/thumbnail"
            self._poster = path
            self.art.set("status", status_icon="image", status_text="Đang tải ảnh…", caption=caption, badge=badge)
            load_pixmap(self.page.api, path, lambda px, p=path: self._poster == p and self.art.set_pixmap(px),
                        on_missing=lambda p=path: self._poster == p and self.art.set(
                            "status", status_icon="alert", status_text="Không đọc được ảnh", caption=caption, badge=badge))
        else:
            self.art.set("video", seed=item["id"], caption=caption, badge=badge, play=True)
            path = f"/api/media/item/{item['id']}/thumbnail"  # ảnh bìa = khung hình thật của video
            self._poster = path
            load_pixmap(self.page.api, path, lambda px, p=path: self._poster == p and self.art.set_pixmap(px))
        self.name.setText(str(item.get("display_name") or ""))
        used = (int(item.get("used_by_jobs") or 0) + int(item.get("used_by_characters") or 0)
                + int(item.get("used_by_scenes") or 0) + int(item.get("used_by_tasks") or 0))
        tags = [CATEGORIES.get(item.get("category"), "") if image else "Video", SOURCES.get(item.get("source_type"), "")]
        if item.get("running"):
            tags.append("Đang chạy")
        elif used:
            tags.append(f"Đang dùng · {used}")
        tags.append(size_text(item.get("file_size")))
        self.sub.setText(" · ".join(t for t in tags if t))
        self.setToolTip(f"{item.get('display_name')}\n" + time.strftime("%d/%m/%Y %H:%M", time.localtime(float(item.get("created_at") or 0))))
        self.check.blockSignals(True)
        self.check.setChecked(selected)
        self.check.blockSignals(False)
        self._sync()

    def _sync(self):
        self.check.setVisible(self._hover or self.check.isChecked() or bool(self.page.selected))

    def enterEvent(self, e):
        self._hover = True
        self._sync()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self._sync()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.item:
            if self.page.selected:
                self.check.toggle()
            else:
                self.page.preview(self.item)
        super().mouseReleaseEvent(e)


class MediaPage(Page):
    key = "media"
    title = "Thư viện Video & Ảnh"
    PAGE = 12
    COLS = 4

    def __init__(self, window):
        super().__init__(window)
        self.items = []
        self.limits = {"max_file_mb": 20, "max_batch": 50}
        self.type = ""
        self.category = ""
        self.thumbs = {}
        self._loading_thumbs = set()
        self.selected = set()
        self.page_no = 0
        self.characters = None
        self.setAcceptDrops(True)

        lay = scroll_page(self)
        lay.addWidget(page_header("Asset management", "Thư viện Video & Ảnh",
                                  "Tổ chức video, ảnh nhân vật, sản phẩm và tài sản tham chiếu của mọi dự án.",
                                  [button("Mở thư mục", icon="folder", slot=self.open_folder),
                                   button("Tải lên", primary=True, icon="upload", slot=self.upload)]))
        self.st_all = StatCard("layers", "Tổng tài sản", "0")
        self.st_img = StatCard("image", "Ảnh", "0")
        self.st_vid = StatCard("film", "Video", "0")
        self.st_chr = StatCard("user", "Nhân vật", "—")
        lay.addWidget(stat_row(self.st_all, self.st_img, self.st_vid, self.st_chr))

        self.type_seg = Segmented([("", "Tất cả"), ("image", "Ảnh"), ("video", "Video")], "")
        self.type_seg.changed.connect(lambda v: self._set("type", v))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm tên hoặc thẻ…")
        self.search.setMaxLength(100)
        self.search.setFixedWidth(220)
        self.search.addAction(icons.icon("search", colors()["muted"]), QLineEdit.LeadingPosition)
        self._search_timer = QTimer(self, singleShot=True, interval=300, timeout=self.load)
        self.search.textChanged.connect(lambda _t: self._search_timer.start())
        self.sort = QComboBox()
        for k, t in (("new", "Mới nhất"), ("old", "Cũ nhất"), ("name", "Theo tên"), ("size", "Dung lượng")):
            self.sort.addItem(t, k)
        self.sort.activated.connect(lambda _i: self.render())
        lay.addWidget(row(self.type_seg, None, self.search, self.sort, button("", icon="refresh", slot=self.load, tip="Làm mới"),
                          stretch_end=False))

        self.cat_group = QButtonGroup(self)
        chips = []
        for value, text in (("", "Tất cả"), ("character", "Nhân vật"), ("product", "Sản phẩm"), ("reference", "Tham chiếu"),
                            ("other", "Khác")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setObjectName("chip")
            b.setChecked(value == "")
            b.clicked.connect(lambda _=False, v=value: self._set("category", v))
            self.cat_group.addButton(b)
            chips.append(b)
        self.all_box = QCheckBox("Chọn tất cả")
        self.all_box.clicked.connect(self.select_all)
        self.btn_delete = button("Xóa (0)", icon="trash", slot=self.delete_selected)
        lay.addWidget(row(*chips, None, self.all_box, self.btn_delete, stretch_end=False))

        self.grid_box = QWidget()
        self.grid = QGridLayout(self.grid_box)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        self.cards = []
        for i in range(self.PAGE):
            c = MediaCard(self)
            c.hide()
            self.cards.append(c)
            self.grid.addWidget(c, i // self.COLS, i % self.COLS)
        for col in range(self.COLS):
            self.grid.setColumnStretch(col, 1)
        lay.addWidget(self.grid_box)
        self.empty = note("Thư viện trống. Bấm Tải lên hoặc kéo thả ảnh vào đây.", "accent", "image")
        lay.addWidget(self.empty)
        self.limits_label = label("", "small")
        self.foot = label("", "small", wrap=False)
        self.pager = label("", "small", wrap=False)
        self.prev_btn = button("", icon="chevron-left", slot=lambda: self.goto(self.page_no - 1))
        self.next_btn = button("", icon="chevron-right", slot=lambda: self.goto(self.page_no + 1))
        for b in (self.prev_btn, self.next_btn):
            b.setObjectName("topIcon")
        lay.addWidget(row(self.foot, None, self.pager, self.prev_btn, self.next_btn, stretch_end=False))
        lay.addWidget(self.limits_label)
        lay.addStretch(1)

    # ---- kéo thả ảnh để tải lên ----
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        self.upload_files(sorted(files, key=lambda f: not f.lower().endswith(EXTS)))  # file sai loại: upload_files báo lỗi

    def _set(self, attr, value):
        setattr(self, attr, value)
        self.page_no = 0
        self.load()

    def on_show(self):
        super().on_show()
        self.load()

    def load(self):
        params = {k: v for k, v in (("type", self.type), ("category", self.category), ("q", self.search.text().strip())) if v}
        self._seq = seq = getattr(self, "_seq", 0) + 1  # đổi bộ lọc nhanh: bỏ kết quả của lần tải cũ về trễ
        run_async(lambda: self.api.get("/api/media?" + urlencode(params)),
                  lambda data: seq == self._seq and self._got(data), lambda e: seq == self._seq and self.toast(e, True))

    def _got(self, data):
        self.items = data.get("items") or []
        self.limits = data.get("limits") or self.limits
        totals = data.get("totals") or {}
        self.st_all.set(str(totals.get("all", len(self.items))))
        self.st_img.set(str(totals.get("image", 0)))
        self.st_vid.set(str(totals.get("video", 0)))
        if not (self.type or self.category or self.search.text().strip()):
            self.characters = sum(1 for i in self.items if i.get("category") == "character")
        self.st_chr.set("—" if self.characters is None else str(self.characters))
        self.limits_label.setText(f"JPG, JPEG, PNG, WEBP · tối đa {self.limits['max_file_mb']} MB mỗi ảnh · "
                                  f"{self.limits['max_batch']} ảnh mỗi lần")
        ids = {i["id"] for i in self.items}
        self.selected &= ids
        self.render()

    def sorted_items(self):
        key = self.sort.currentData()
        items = list(self.items)
        if key == "old":
            items.sort(key=lambda i: float(i.get("created_at") or 0))
        elif key == "name":
            items.sort(key=lambda i: str(i.get("display_name") or "").lower())
        elif key == "size":
            items.sort(key=lambda i: -int(i.get("file_size") or 0))
        return items

    def render(self):
        items = self.sorted_items()
        pages = max(1, (len(items) + self.PAGE - 1) // self.PAGE)
        self.page_no = max(0, min(self.page_no, pages - 1))
        chunk = items[self.page_no * self.PAGE:(self.page_no + 1) * self.PAGE]
        for i, card in enumerate(self.cards):
            if i < len(chunk):
                card.show_item(chunk[i], chunk[i]["id"] in self.selected)
                card.show()
            else:
                card.hide()
        self.empty.setVisible(not items)
        self.grid_box.setVisible(bool(items))
        self.foot.setText(f"{len(chunk)} / {len(items)} tài sản" + (" · kéo thả file để thêm nhanh" if items else ""))
        self.pager.setText(f"Trang {self.page_no + 1} / {pages}")
        self.prev_btn.setEnabled(self.page_no > 0)
        self.next_btn.setEnabled(self.page_no < pages - 1)
        self._selection()

    def goto(self, n):
        self.page_no = n
        self.render()

    def thumb(self, media_id):
        if media_id in self._loading_thumbs:
            return
        self._loading_thumbs.add(media_id)

        def done(data):
            pix = QPixmap()
            if pix.loadFromData(data):
                self.thumbs[media_id] = pix
                for c in self.cards:
                    if c.item and c.item.get("id") == media_id and c.isVisible():
                        c.art.set_pixmap(pix)
        run_async(lambda: self.api.get_bytes(f"/api/media/item/{media_id}/thumbnail"), done, lambda _e: None)

    def select(self, media_id, on):
        (self.selected.add if on else self.selected.discard)(media_id)
        self._selection()

    def select_all(self, on):
        self.selected = {i["id"] for i in self.items} if on else set()
        self.render()

    def _selected(self):
        return [i for i in self.items if i["id"] in self.selected]

    def _selection(self):
        n = len(self.selected)
        self.btn_delete.setText(f"  Xóa ({n})")
        self.btn_delete.setEnabled(n > 0)
        self.all_box.blockSignals(True)
        self.all_box.setChecked(bool(self.items) and n == len(self.items))
        self.all_box.blockSignals(False)
        for c in self.cards:
            c._sync()

    def fill_menu(self, menu, item):
        menu.clear()
        if not item:
            return
        menu.addAction("Xem", lambda: self.preview(item))
        menu.addAction("Đổi tên / nhóm", lambda: self.edit(item))
        menu.addAction("Tải về", lambda: self.download(item))
        menu.addSeparator()
        menu.addAction("Xóa khỏi thư viện", lambda: self.delete_ids([item["id"]]))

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
        self.delete_ids([i["id"] for i in self._selected()])

    def delete_ids(self, ids):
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
                jobs = {j.get("name") for d in deps for j in d.get("jobs", []) if j.get("name")}
                chars = {c.get("name") for d in deps for c in d.get("characters", []) if c.get("name")}
                scenes = {s.get("name") for d in deps for s in d.get("scenes", []) if s.get("name")}
                tasks = {t.get("name") for d in deps for t in d.get("reference_tasks", []) if t.get("name")}
                detail = "\n".join(x for x in (
                    f"Prompt: {', '.join(sorted(jobs)[:8])}" if jobs else "",
                    f"Nhân vật: {', '.join(sorted(chars)[:8])}" if chars else "",
                    f"Cảnh (Reference Studio): {', '.join(sorted(scenes)[:8])}" if scenes else "",
                    f"Tác vụ tạo ảnh: {', '.join(sorted(tasks)[:8])}" if tasks else "",
                ) if x)
                if not confirm(self, f"{result['error']}\n\n{detail}\n\nVẫn ẩn khỏi thư viện (file gốc sẽ được giữ an toàn cho nơi đang dùng)?"):
                    return
                return self.call(lambda: self.api.post("/api/media/delete-batch", {"ids": ids, "confirmed": True}), done, refresh=False)
            done(result)

        def done(result):
            self.selected -= set(ids)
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
                except (ApiError, OSError) as error:  # OSError: file đang bị khóa / không có quyền đọc
                    failed += 1
                    errors.append(f"{p.name}: {'không đọc được file' if isinstance(error, OSError) else error}")
            return ok, dup, failed, errors

        def done(result):
            ok, dup, failed, errors = result
            self.toast(f"Tải lên: {ok} ảnh mới{f', {dup} ảnh trùng (dùng ảnh đã có)' if dup else ''}"
                       f"{f', {failed} ảnh lỗi' if failed else ''}." + ("\n" + "\n".join(errors[:5]) if errors else ""),
                       bool(failed) and not ok and not dup)
            self.load()
        self.call(work, done, refresh=False)
