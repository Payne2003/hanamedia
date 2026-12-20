"""Popup «Hướng dẫn làm video chuẩn theo đa ngách» (tự hiện mỗi khi mở app và mở lại bất cứ lúc nào)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout,
    QScrollArea, QVBoxLayout, QWidget,
)

from runner.paths import DISPLAY_NAME

from .widgets import Pill, Segmented, button, card, label, note, row


class MultiNicheGuideDialog(QDialog):
    """Hộp thoại hướng dẫn quy trình làm video chuẩn theo đa ngách (Ngách ĐV, Tài liệu, Shorts/Reels, Đa ngách)."""

    def __init__(
        self,
        parent,
        guide_data: dict,
        *,
        app_version: str = "",
        whats_new: dict | None = None,
        on_navigate=None,
        on_pref_change=None,
        on_open_whats_new=None,
        on_open_autopilot=None,
        on_toast=None,
    ):
        super().__init__(parent)
        self.guide_data = dict(guide_data or {})
        self.niches = list(self.guide_data.get("niches") or [])
        self._by_id = {str(n.get("id") or ""): n for n in self.niches if n.get("id")}
        self._on_navigate = on_navigate
        self._on_pref_change = on_pref_change
        self._on_open_whats_new = on_open_whats_new
        self._on_open_autopilot = on_open_autopilot
        self._on_toast = on_toast
        self.current_niche_id = str(self.guide_data.get("default_niche") or "")
        if self.current_niche_id not in self._by_id and self.niches:
            self.current_niche_id = str(self.niches[0]["id"])

        self.setWindowTitle(f"{DISPLAY_NAME} — Hướng dẫn làm video chuẩn theo đa ngách")
        self.setMinimumSize(760, 540)
        self.resize(880, 680)
        self._fit_screen()

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(11)

        # ---- Đầu popup ----
        ver_text = f"Phiên bản {app_version}" if app_version else "Quy trình chuẩn"
        root.addWidget(row(Pill("HƯỚNG DẪN ĐA NGÁCH", "accent"), Pill(ver_text, "ok"), None, stretch_end=True))
        root.addWidget(label("Hướng dẫn làm video chuẩn theo đa ngách", "pageTitle"))
        root.addWidget(label(
            "Chọn ngách bạn đang sản xuất để xem quy trình từng bước, câu lệnh mẫu NotebookLM (1 bấm sao chép), "
            "cách nhập Proxy hàng loạt xoay vòng Pool tại Tài khoản Muse, đăng nhập dàn acc và thông số tạo video chuẩn.",
            "muted",
        ))

        # ---- Thông báo bản mới (nếu có whats_new chưa xem, gộp gọn tránh 2 popup chồng nhau) ----
        self.whats_new_banner = None
        if isinstance(whats_new, dict) and whats_new.get("unseen"):
            banner = QFrame()
            banner.setObjectName("banner")
            bl = QHBoxLayout(banner)
            bl.setContentsMargins(12, 8, 12, 8)
            bl.setSpacing(10)
            b_txt = label(
                f"✨ <b>{whats_new.get('headline') or 'Có tính năng mới trong bản cập nhật'}</b> — "
                "Bấm để xem nhanh hướng dẫn các tính năng vừa cập nhật.",
            )
            b_txt.setTextFormat(Qt.RichText)
            bl.addWidget(b_txt, 1)
            bl.addWidget(button("Xem Có gì mới", icon="sparkles", slot=self._open_whats_new))
            root.addWidget(banner)
            self.whats_new_banner = banner

        # ---- Thanh chọn ngách ----
        options = [(str(n["id"]), str(n.get("tab_label") or n["id"])) for n in self.niches]
        self.niche_tabs = Segmented(options, self.current_niche_id)
        self.niche_tabs.changed.connect(self.select_niche)
        root.addWidget(self.niche_tabs)

        # ---- Vùng nội dung cuộn ----
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body_widget = QWidget()
        self.body_layout = QVBoxLayout(self.body_widget)
        self.body_layout.setContentsMargins(0, 2, 6, 6)
        self.body_layout.setSpacing(12)
        self.scroll.setWidget(self.body_widget)
        root.addWidget(self.scroll, 1)

        # ---- Chân popup ----
        self.show_startup_cb = QCheckBox("Tự động hiện hướng dẫn này mỗi khi mở tool")
        self.show_startup_cb.setChecked(bool(self.guide_data.get("show_on_startup", True)))
        self.show_startup_cb.toggled.connect(self._startup_toggled)

        auto_btn = button("AI làm từ Link", icon="zap", slot=self._open_autopilot)
        whats_new_btn = button("Có gì mới", icon="sparkles", slot=self._open_whats_new)
        ok_btn = button("Đã hiểu, bắt đầu làm việc", primary=True, icon="check", slot=self.accept)
        root.addWidget(row(self.show_startup_cb, None, auto_btn, whats_new_btn, ok_btn, stretch_end=False))

        self.section_cards: list[QWidget] = []
        if self.current_niche_id:
            self._render_niche(self.current_niche_id)

    def _fit_screen(self):
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else None
        if area and area.width() > 0 and area.height() > 0:
            self.setMinimumSize(min(760, area.width() - 32), min(540, area.height() - 64))
            self.resize(min(880, area.width() - 32), min(680, area.height() - 64))

    def select_niche(self, niche_id: str):
        if niche_id not in self._by_id:
            return
        self.current_niche_id = niche_id
        self._render_niche(niche_id)
        if callable(self._on_pref_change):
            self._on_pref_change(last_niche=niche_id)

    def _startup_toggled(self, checked: bool):
        if callable(self._on_pref_change):
            self._on_pref_change(show_on_startup=bool(checked))

    def _open_whats_new(self):
        if callable(self._on_open_whats_new):
            self._on_open_whats_new()

    def _open_autopilot(self):
        if callable(self._on_open_autopilot):
            self._on_open_autopilot()
            self.accept()

    def _copy_snippet(self, text: str, title: str):
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(text)
        if callable(self._on_toast):
            self._on_toast(f"Đã sao chép: {title}")

    def _jump(self, page_key: str):
        if callable(self._on_navigate):
            self._on_navigate(page_key)
        self.accept()

    def _clear_body(self):
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.section_cards = []

    def _render_niche(self, niche_id: str):
        self._clear_body()
        niche = self._by_id.get(niche_id)
        if not niche:
            return

        # Thẻ tóm tắt ngách + bảng thông số khuyến nghị
        intro_card, il = card()
        badge_txt = str(niche.get("badge") or "Chuẩn")
        il.addWidget(row(Pill(badge_txt, "ok"), label(str(niche.get("title") or ""), "h2"), stretch_end=True))
        if niche.get("tagline"):
            il.addWidget(label(str(niche["tagline"]), "muted"))

        preset = list(niche.get("studio_preset") or [])
        if preset:
            il.addWidget(label("Thông số chuẩn khuyến nghị trong «Tạo video hàng loạt»:", "strong", wrap=False))
            grid_wrap = QFrame()
            grid_wrap.setObjectName("sceneRow")
            gl = QGridLayout(grid_wrap)
            gl.setContentsMargins(12, 10, 12, 10)
            gl.setHorizontalSpacing(14)
            gl.setVerticalSpacing(6)
            cols = 2
            for idx, pair in enumerate(preset):
                k, v = pair[0], pair[1]
                r_idx, c_idx = divmod(idx, cols)
                cell = QWidget()
                hl = QHBoxLayout(cell)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(6)
                hl.addWidget(label(f"{k}:", "muted", wrap=False))
                hl.addWidget(Pill(str(v), "ok" if "BẬT" in str(v) else "info"))
                hl.addStretch(1)
                gl.addWidget(cell, r_idx, c_idx)
            il.addWidget(grid_wrap)

        self.body_layout.addWidget(intro_card)

        # Các thẻ bước chi tiết
        for sec in niche.get("sections") or []:
            box, bl = card()
            code = str(sec.get("code") or "")
            title = str(sec.get("title") or "")
            head_items = []
            if code:
                head_items.append(Pill(f"Phần {code}" if code[0].isdigit() else code, "accent"))
            head_items.append(label(title, "h2"))
            bl.addWidget(row(*head_items, stretch_end=True))

            if sec.get("callout"):
                bl.addWidget(note(str(sec["callout"]), "warn", "alert"))

            copy_text = str(sec.get("copy_text") or "").strip()
            if copy_text:
                copy_label = str(sec.get("copy_label") or "Mẫu lệnh (bấm sao chép):")
                snippet_box = QFrame()
                snippet_box.setObjectName("sceneRow")
                sl = QVBoxLayout(snippet_box)
                sl.setContentsMargins(12, 10, 12, 10)
                sl.setSpacing(6)
                copy_btn = button(
                    "Sao chép mẫu",
                    icon="copy",
                    slot=lambda _=False, t=copy_text, lbl=copy_label: self._copy_snippet(t, lbl),
                )
                sl.addWidget(row(label(copy_label, "strong", wrap=False), None, copy_btn, stretch_end=False))
                code_lbl = label(copy_text)
                code_lbl.setStyleSheet("font-family: Consolas, Menlo, monospace; padding: 2px 0;")
                sl.addWidget(code_lbl)
                bl.addWidget(snippet_box)

            steps = [str(s) for s in (sec.get("steps") or []) if str(s).strip()]
            step_num = 0
            for raw_step in steps:
                if raw_step.startswith("  "):
                    sub_lbl = label(raw_step.strip())
                    sub_lbl.setContentsMargins(20, 0, 0, 0)
                    bl.addWidget(sub_lbl)
                else:
                    step_num += 1
                    st_lbl = label(f"{step_num}. {raw_step}")
                    st_lbl.setContentsMargins(6, 0, 0, 0)
                    bl.addWidget(st_lbl)

            if sec.get("result"):
                bl.addWidget(note(str(sec["result"]), "ok", "check"))

            actions = list(sec.get("actions") or [])
            if actions:
                btns = [
                    button(str(a["label"]), icon="chevron-right", slot=lambda _=False, p=str(a["page"]): self._jump(p))
                    for a in actions
                    if a.get("label") and a.get("page")
                ]
                if btns:
                    bl.addWidget(row(*btns, None, stretch_end=True))

            self.body_layout.addWidget(box)
            self.section_cards.append(box)

        self.body_layout.addStretch(1)
        self.scroll.verticalScrollBar().setValue(0)
