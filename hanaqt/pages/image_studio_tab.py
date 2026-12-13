"""Image Generation Studio — 3-column Quick Studio tab embedded in ReferencesPage.

Provides:
- Left Column: Capability-aware Provider selector (Muse / Veo), Aspect Ratio, Negative Prompt
  (auto-shown only when provider supports it), Reference Image picker, and 6-mode AI Prompt Assistant
  (Camera, Lighting, Composition, Lens, Language VI/EN).
- Center Column: High-contrast Image Canvas with Zoom In / Zoom Out / Fit / Fullscreen preview,
  Copy Prompt, Use as Reference, Reuse Settings, and 1-click Send to AI Video Generation.
- Right Column: Searchable Image Gallery (Grid/List toggle, Favorites filter, click to inspect).
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..i18n import i18n, tr
from ..widgets import button, card, label


class ImageStudioTab(QWidget):
    """3-column Image Generation Studio tab with real Provider Capability Registry & Prompt Assistant."""

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.api = page.api
        self.window = page.window
        self._caps: list[dict] = []
        self._gallery: list[dict] = []
        self._favorites: set[str] = set()
        self._current_item: dict | None = None
        self._zoom = 1.0
        self._raw_pixmap: QPixmap | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)
        root.setSpacing(8)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)

        # ================= LEFT COLUMN: CONTROLS & PROMPT ASSISTANT =================
        left_w, left_l = card()
        left_l.setContentsMargins(10, 10, 10, 10)
        left_l.setSpacing(8)

        left_l.addWidget(label("Cấu hình Tạo hình ảnh" if i18n.locale == "vi_VN" else "Image Generation Controls", "h3"))
        form = QFormLayout()
        form.setSpacing(6)
        self.provider_cb = QComboBox()
        self.provider_cb.currentIndexChanged.connect(self._apply_provider_capabilities)
        self.provider_status = label("", "muted", wrap=True)
        self.ratio_cb = QComboBox()
        self.ratio_cb.addItems(["16:9", "9:16", "1:1", "4:3", "3:4"])
        self.char_ctx = QLineEdit()
        self.char_ctx.setPlaceholderText("Mô tả nhân vật cố định (Character Consistency)…")
        form.addRow("Provider:", self.provider_cb)
        form.addRow("Trạng thái:", self.provider_status)
        form.addRow("Tỷ lệ:", self.ratio_cb)
        form.addRow("Nhân vật:", self.char_ctx)
        left_l.addLayout(form)

        left_l.addWidget(label(tr("image.prompt.label"), "muted"))
        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setPlaceholderText("Mô tả khung hình muốn tạo (hoặc nhập ý tưởng rồi bấm Tối ưu Prompt)…")
        self.prompt_edit.setMinimumHeight(88)
        left_l.addWidget(self.prompt_edit)

        self.neg_lbl = label(tr("image.negative.label"), "muted")
        self.neg_edit = QLineEdit()
        self.neg_edit.setPlaceholderText("blurry, deformed hands, watermark, text overlay…")
        left_l.addWidget(self.neg_lbl)
        left_l.addWidget(self.neg_edit)

        # AI Prompt Assistant block
        left_l.addWidget(label(tr("image.assistant.title"), "h3"))
        pa_form = QFormLayout()
        pa_form.setSpacing(5)
        self.pa_mode = QComboBox()
        self.pa_camera = QComboBox()
        self.pa_lighting = QComboBox()
        self.pa_comp = QComboBox()
        self.pa_lens = QComboBox()
        self.pa_lang = QComboBox()
        self.pa_lang.addItem("English (Recommended)", "en")
        self.pa_lang.addItem("Tiếng Việt", "vi")
        pa_form.addRow("Chế độ:", self.pa_mode)
        pa_form.addRow("Góc máy:", self.pa_camera)
        pa_form.addRow("Ánh sáng:", self.pa_lighting)
        pa_form.addRow("Bố cục:", self.pa_comp)
        pa_form.addRow("Ống kính:", self.pa_lens)
        pa_form.addRow("Ngôn ngữ:", self.pa_lang)
        left_l.addLayout(pa_form)

        pa_btns = QHBoxLayout()
        self.btn_opt = button(tr("image.assistant.optimize"), icon="sparkles", slot=self._optimize_prompt)
        self.btn_gen = button(tr("image.generate"), primary=True, icon="image", slot=self._generate_image)
        pa_btns.addWidget(self.btn_opt, 1)
        pa_btns.addWidget(self.btn_gen, 1)
        left_l.addLayout(pa_btns)
        left_l.addStretch(1)

        # ================= CENTER COLUMN: IMAGE CANVAS =================
        center_w, center_l = card()
        center_l.setContentsMargins(10, 10, 10, 10)
        center_l.setSpacing(8)

        c_bar = QHBoxLayout()
        c_bar.setSpacing(6)
        self.canvas_title = label("Image Canvas", "h3")
        c_bar.addWidget(self.canvas_title, 1)
        c_bar.addWidget(button("", icon="zoom-out", slot=lambda: self._set_zoom(self._zoom * 0.8), tip="Zoom Out"))
        c_bar.addWidget(button(tr("image.fit"), slot=lambda: self._set_zoom(1.0)))
        c_bar.addWidget(button("", icon="zoom-in", slot=lambda: self._set_zoom(self._zoom * 1.25), tip="Zoom In"))
        c_bar.addWidget(button(tr("image.fullscreen"), icon="maximize", slot=self._open_fullscreen))
        center_l.addLayout(c_bar)

        self.canvas_scroll = QScrollArea()
        self.canvas_scroll.setWidgetResizable(True)
        self.canvas_scroll.setAlignment(Qt.AlignCenter)
        self.canvas_img = QLabel("Chọn một ảnh trong Thư viện bên phải hoặc tạo ảnh mới để xem trước." if i18n.locale == "vi_VN" else "Select an image from the gallery or generate a new one.")
        self.canvas_img.setAlignment(Qt.AlignCenter)
        self.canvas_img.setWordWrap(True)
        self.canvas_img.setMinimumSize(360, 320)
        self.canvas_scroll.setWidget(self.canvas_img)
        center_l.addWidget(self.canvas_scroll, 1)

        c_act = QHBoxLayout()
        c_act.setSpacing(6)
        self.btn_fav = button("Yêu thích" if i18n.locale == "vi_VN" else "Favorite", icon="star", slot=self._toggle_fav)
        self.btn_copy_p = button(tr("common.copy"), icon="copy", slot=self._copy_item_prompt)
        self.btn_reuse = button(tr("image.reuse"), icon="refresh", slot=self._reuse_item)
        self.btn_send_vid = button(tr("image.send_video"), primary=True, icon="film", slot=self._send_to_video)
        for b in (self.btn_fav, self.btn_copy_p, self.btn_reuse, self.btn_send_vid):
            c_act.addWidget(b)
        center_l.addLayout(c_act)

        # ================= RIGHT COLUMN: GALLERY =================
        right_w, right_l = card()
        right_l.setContentsMargins(10, 10, 10, 10)
        right_l.setSpacing(8)

        g_hdr = QHBoxLayout()
        g_hdr.addWidget(label("Thư viện ảnh" if i18n.locale == "vi_VN" else "Image Gallery", "h3"), 1)
        self.btn_grid_toggle = button("Lưới/DS" if i18n.locale == "vi_VN" else "Grid/List", icon="grid", slot=self._toggle_view_mode)
        self.btn_gal_refresh = button("", icon="refresh", slot=self.refresh_gallery, tip=tr("common.refresh"))
        g_hdr.addWidget(self.btn_grid_toggle)
        g_hdr.addWidget(self.btn_gal_refresh)
        right_l.addLayout(g_hdr)

        g_flt = QHBoxLayout()
        self.gal_search = QLineEdit()
        self.gal_search.setPlaceholderText(tr("common.search"))
        self.gal_search.textChanged.connect(lambda _: self._render_gallery())
        self.only_fav = QCheckBox("★")
        self.only_fav.toggled.connect(lambda _: self._render_gallery())
        g_flt.addWidget(self.gal_search, 1)
        g_flt.addWidget(self.only_fav)
        right_l.addLayout(g_flt)

        self.gal_list = QListWidget()
        self.gal_list.setViewMode(QListWidget.IconMode)
        self.gal_list.setResizeMode(QListWidget.Adjust)
        self.gal_list.setIconSize(QSize(116, 82))
        self.gal_list.setSpacing(6)
        self.gal_list.currentItemChanged.connect(self._on_gallery_selected)
        right_l.addWidget(self.gal_list, 1)

        splitter.addWidget(left_w)
        splitter.addWidget(center_w)
        splitter.addWidget(right_w)
        splitter.setSizes([310, 520, 320])

        from .automation_panel import AutomationEnginePanel
        self.automation_panel = AutomationEnginePanel(self.page, kind="image", collapsed_by_default=True)
        root.addWidget(self.automation_panel)
        root.addWidget(splitter, 1)

        i18n.languageChanged.connect(self.retranslate_ui)

    def retranslate_ui(self, _locale: str = ""):
        self.btn_opt.setText(tr("image.assistant.optimize"))
        self.btn_gen.setText(tr("image.generate"))
        self.btn_send_vid.setText(tr("image.send_video"))
        self.btn_reuse.setText(tr("image.reuse"))
        self.btn_copy_p.setText(tr("common.copy"))

    def load_all(self):
        self.page.call(lambda: self.api.get("/api/image-studio/capabilities"), self._on_caps, quiet=True)
        self.automation_panel.refresh_status()
        self.refresh_gallery()

    def _on_caps(self, data):
        if not isinstance(data, dict):
            return
        self._caps = list(data.get("providers") or [])
        self.provider_cb.blockSignals(True)
        self.provider_cb.clear()
        for p in self._caps:
            self.provider_cb.addItem(p["name"], p["id"])
        self.provider_cb.blockSignals(False)
        self._apply_provider_capabilities()

        self.pa_mode.clear()
        for m in data.get("prompt_modes") or []:
            self.pa_mode.addItem(m["vi"] if i18n.locale == "vi_VN" else m["en"], m["id"])
        for cb, key in ((self.pa_camera, "camera_angles"), (self.pa_lighting, "lighting_styles"),
                        (self.pa_comp, "compositions"), (self.pa_lens, "lens_styles")):
            cb.clear()
            for v in data.get(key) or [""]:
                cb.addItem(v or "Auto", v)

    def _apply_provider_capabilities(self):
        pid = self.provider_cb.currentData() or "muse"
        cap = next((c for c in self._caps if c["id"] == pid), None)
        if not cap:
            return
        self.provider_status.setText(cap.get("status_note", ""))
        cur_r = self.ratio_cb.currentText()
        self.ratio_cb.clear()
        self.ratio_cb.addItems(cap.get("aspect_ratios") or ["16:9", "9:16", "1:1"])
        idx = self.ratio_cb.findText(cur_r)
        if idx >= 0:
            self.ratio_cb.setCurrentIndex(idx)
        show_neg = bool(cap.get("supports_negative_prompt"))
        self.neg_lbl.setVisible(show_neg)
        self.neg_edit.setVisible(show_neg)

    def refresh_gallery(self):
        self.page.call(lambda: self.api.get("/api/library"), self._on_gallery, quiet=True)

    def _on_gallery(self, data):
        self._gallery = list((data or {}).get("images") or [])
        self._render_gallery()

    def _render_gallery(self):
        q = self.gal_search.text().strip().lower()
        fav_only = self.only_fav.isChecked()
        self.gal_list.clear()
        for img in self._gallery:
            tok = str(img.get("token") or img.get("id") or "")
            name = str(img.get("name") or Path(str(img.get("path") or "")).name or tok)
            if fav_only and tok not in self._favorites:
                continue
            if q and q not in name.lower():
                continue
            star = "★ " if tok in self._favorites else ""
            it = QListWidgetItem(f"{star}{name[:26]}")
            it.setData(Qt.UserRole, img)
            p = str(img.get("path") or "")
            if p and os.path.isfile(p):
                px = QPixmap(p)
                if not px.isNull():
                    it.setIcon(QIcon(px.scaled(116, 82, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
            self.gal_list.addItem(it)

    def _toggle_view_mode(self):
        if self.gal_list.viewMode() == QListWidget.IconMode:
            self.gal_list.setViewMode(QListWidget.ListMode)
            self.gal_list.setIconSize(QSize(48, 36))
        else:
            self.gal_list.setViewMode(QListWidget.IconMode)
            self.gal_list.setIconSize(QSize(116, 82))

    def _on_gallery_selected(self, cur, _prev):
        if not cur:
            return
        img = cur.data(Qt.UserRole)
        if not isinstance(img, dict):
            return
        self._current_item = img
        self.canvas_title.setText(str(img.get("name") or "Image Preview"))
        p = str(img.get("path") or "")
        if p and os.path.isfile(p):
            self._raw_pixmap = QPixmap(p)
            self._zoom = 1.0
            self._paint_canvas()
        else:
            self._raw_pixmap = None
            self.canvas_img.setText("Không tìm thấy file ảnh trên máy.")

    def _set_zoom(self, factor: float):
        self._zoom = max(0.25, min(3.5, factor))
        self._paint_canvas()

    def _paint_canvas(self):
        if not self._raw_pixmap or self._raw_pixmap.isNull():
            return
        vw = max(320, self.canvas_scroll.viewport().width() - 24)
        vh = max(280, self.canvas_scroll.viewport().height() - 24)
        target_w = int(vw * self._zoom)
        target_h = int(vh * self._zoom)
        self.canvas_img.setPixmap(self._raw_pixmap.scaled(target_w, target_h, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _open_fullscreen(self):
        if not self._raw_pixmap or self._raw_pixmap.isNull():
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(self.canvas_title.text())
        dlg.resize(1100, 720)
        lay = QVBoxLayout(dlg)
        lbl = QLabel()
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setPixmap(self._raw_pixmap.scaled(1060, 680, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        lay.addWidget(lbl)
        dlg.exec()

    def _toggle_fav(self):
        if not self._current_item:
            return
        tok = str(self._current_item.get("token") or self._current_item.get("id") or "")
        if not tok:
            return
        if tok in self._favorites:
            self._favorites.remove(tok)
        else:
            self._favorites.add(tok)
        self._render_gallery()

    def _copy_item_prompt(self):
        txt = self.prompt_edit.toPlainText().strip() or str((self._current_item or {}).get("name") or "")
        if txt:
            QGuiApplication.clipboard().setText(txt)
            self.window.toast("Đã sao chép prompt.")

    def _reuse_item(self):
        if not self._current_item:
            return
        name = str(self._current_item.get("name") or "")
        if name:
            self.prompt_edit.setPlainText(name)
            self.window.toast("Đã nạp lại mô tả ảnh vào ô Prompt.")

    def _optimize_prompt(self):
        base = self.prompt_edit.toPlainText().strip()
        if not base:
            self.window.toast("Nhập ý tưởng hoặc prompt trước khi tối ưu.", error=True)
            return
        payload = {
            "prompt": base,
            "mode": self.pa_mode.currentData() or "enhance_details",
            "model": self.provider_cb.currentData() or "muse",
            "aspect_ratio": self.ratio_cb.currentText(),
            "camera": self.pa_camera.currentData() or "",
            "lighting": self.pa_lighting.currentData() or "",
            "composition": self.pa_comp.currentData() or "",
            "lens": self.pa_lens.currentData() or "",
            "language": self.pa_lang.currentData() or "en",
            "character_context": self.char_ctx.text().strip(),
        }
        self.page.call(
            lambda: self.api.post("/api/image-studio/optimize-prompt", payload),
            lambda res: (
                self.prompt_edit.setPlainText(str(res.get("prompt") or base)),
                self.window.toast(f"Đã tối ưu prompt ({res.get('engine', '')})."),
            ),
        )

    def _generate_image(self):
        prompt = self.prompt_edit.toPlainText().strip()
        if not prompt:
            self.window.toast("Nhập prompt hình ảnh trước khi tạo.", error=True)
            return
        # Delegate to existing real Reference Studio character/image creation endpoint (non-blocking)
        self.page.call(
            lambda: self.api.post("/api/references/character/generate", {
                "name": prompt[:48],
                "prompt": prompt,
                "engine": self.provider_cb.currentData() or "muse",
                "ratio": self.ratio_cb.currentText(),
            }),
            lambda _: (self.window.toast("Đã gửi tác vụ tạo hình ảnh vào hàng đợi."), self.refresh_gallery()),
        )

    def _send_to_video(self):
        prompt = self.prompt_edit.toPlainText().strip() or str((self._current_item or {}).get("name") or "")
        if not prompt:
            self.window.toast("Nhập prompt hoặc chọn ảnh trước khi gửi sang Tạo video AI.", error=True)
            return
        ref_tok = str((self._current_item or {}).get("token") or "")
        self.page.call(
            lambda: self.api.post("/api/image-studio/send-to-video", {
                "prompt": prompt,
                "reference_token": ref_tok,
                "aspect_ratio": self.ratio_cb.currentText(),
                "engine": self.provider_cb.currentData() or "muse",
            }),
            lambda _: (
                self.window.toast("Đã gửi ảnh tham chiếu & prompt sang Tạo video AI."),
                self.window.show_page("studio"),
            ),
        )
