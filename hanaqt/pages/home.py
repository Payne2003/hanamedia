"""Trang chủ / Home — HanaMedia AI Content Studio Dashboard."""
from __future__ import annotations

import time

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from ..base import Page, scroll_page
from ..i18n import i18n, tr
from ..widgets import StatCard, button, card, label, section


class HomePage(Page):
    key = "home"
    title = "Trang chủ"

    def __init__(self, window):
        super().__init__(window)
        self._last_data = {}
        self._stat_cards: dict[str, tuple[StatCard, str]] = {}

        lay = scroll_page(self)

        # Hero header
        hero, hl = card()
        top_row = QHBoxLayout()
        top_row.setSpacing(10)
        self.title_lbl = label(tr("home.welcome"), "h2")
        top_row.addWidget(self.title_lbl, 1)
        self.refresh_btn = button(tr("common.refresh"), icon="refresh", slot=self.refresh)
        top_row.addWidget(self.refresh_btn)
        hl.addLayout(top_row)
        self.sub_lbl = label(tr("home.subtitle"), "muted", wrap=True)
        hl.addWidget(self.sub_lbl)
        lay.addWidget(hero)

        # KPI Metrics grid (6 real-time counters from SQLite)
        kpi_wrap = QWidget()
        kpi_grid = QGridLayout(kpi_wrap)
        kpi_grid.setContentsMargins(0, 0, 0, 0)
        kpi_grid.setSpacing(10)
        stat_defs = (
            ("scripts", "home.stat.scripts", "pen"),
            ("scenes", "home.stat.scenes", "layers"),
            ("images", "home.stat.images", "image"),
            ("videos_done", "home.stat.videos", "film"),
            ("videos_active", "home.stat.queue", "zap"),
            ("accounts", "home.stat.accounts", "users"),
        )
        for idx, (skey, tkey, ico) in enumerate(stat_defs):
            sc = StatCard(ico, tr(tkey))
            sc.set("0")
            self._stat_cards[skey] = (sc, tkey)
            kpi_grid.addWidget(sc, idx // 3, idx % 3)
        lay.addWidget(kpi_wrap)

        # Quick Production Pipeline
        self.quick_sec, quick_l = section(tr("home.quick.title"))
        qrow = QHBoxLayout()
        qrow.setSpacing(10)
        self.btn_script = button(tr("home.quick.script"), primary=True, icon="pen", slot=lambda: self.window.show_page("agents"))
        self.btn_image = button(tr("home.quick.image"), icon="image", slot=lambda: self.window.show_page("references"))
        self.btn_video = button(tr("home.quick.video"), icon="film", slot=lambda: self.window.show_page("studio"))
        self.btn_lib = button(tr("home.quick.library"), icon="folder", slot=lambda: self.window.show_page("media"))
        for b in (self.btn_script, self.btn_image, self.btn_video, self.btn_lib):
            qrow.addWidget(b, 1)
        quick_l.addLayout(qrow)
        lay.addWidget(self.quick_sec)

        # Recent Activity (2 columns: Recent Scripts | Recent AI Video Jobs)
        self.recent_sec, recent_l = section(tr("home.recent.title"))
        cols = QHBoxLayout()
        cols.setSpacing(12)

        left_box = QVBoxLayout()
        self.lbl_rec_scripts = label("Dự án kịch bản gần đây" if i18n.locale == "vi_VN" else "Recent Script Projects", "h3")
        self.list_scripts = QListWidget()
        self.list_scripts.setMinimumHeight(200)
        self.list_scripts.itemDoubleClicked.connect(lambda _it: self.window.show_page("agents"))
        left_box.addWidget(self.lbl_rec_scripts)
        left_box.addWidget(self.list_scripts)

        right_box = QVBoxLayout()
        self.lbl_rec_jobs = label("Tác vụ Tạo video hàng loạt gần đây" if i18n.locale == "vi_VN" else "Recent AI Video Jobs", "h3")
        self.list_jobs = QListWidget()
        self.list_jobs.setMinimumHeight(200)
        self.list_jobs.itemDoubleClicked.connect(lambda _it: self.window.show_page("studio"))
        right_box.addWidget(self.lbl_rec_jobs)
        right_box.addWidget(self.list_jobs)

        cols.addLayout(left_box, 1)
        cols.addLayout(right_box, 1)
        recent_l.addLayout(cols)
        lay.addWidget(self.recent_sec)
        lay.addStretch(1)

        i18n.languageChanged.connect(self.retranslate_ui)

    def retranslate_ui(self, _locale: str = ""):
        self.title_lbl.setText(tr("home.welcome"))
        self.sub_lbl.setText(tr("home.subtitle"))
        self.refresh_btn.setText(tr("common.refresh"))
        for _skey, (sc, tkey) in self._stat_cards.items():
            if hasattr(sc, "caption"):
                sc.caption.setText(tr(tkey))
        self.btn_script.setText(tr("home.quick.script"))
        self.btn_image.setText(tr("home.quick.image"))
        self.btn_video.setText(tr("home.quick.video"))
        self.btn_lib.setText(tr("home.quick.library"))
        self.lbl_rec_scripts.setText("Dự án kịch bản gần đây" if i18n.locale == "vi_VN" else "Recent Script Projects")
        self.lbl_rec_jobs.setText("Tác vụ Tạo video hàng loạt gần đây" if i18n.locale == "vi_VN" else "Recent AI Video Jobs")

    def on_show(self):
        super().on_show()
        self.refresh()

    def refresh(self):
        self.call(lambda: self.api.get("/api/home/overview"), self._render, quiet=True)

    def _render(self, data):
        if not isinstance(data, dict):
            return
        self._last_data = data
        stats = data.get("stats") or {}
        for k, (sc, _tkey) in self._stat_cards.items():
            sc.set(str(stats.get(k, 0)))

        self.list_scripts.clear()
        for sp in data.get("recent_scripts") or []:
            ts = time.strftime("%d/%m %H:%M", time.localtime(float(sp.get("updated") or 0)))
            it = QListWidgetItem(f"{sp.get('name', '')}  ·  {sp.get('preset_id', '')}  ({ts})")
            self.list_scripts.addItem(it)
        if self.list_scripts.count() == 0:
            self.list_scripts.addItem("Chưa có dự án kịch bản nào." if i18n.locale == "vi_VN" else "No script projects yet.")

        self.list_jobs.clear()
        for jb in data.get("recent_jobs") or []:
            st = str(jb.get("status") or "")
            eng = str(jb.get("engine") or "muse").upper()
            pr = str(jb.get("prompt") or "")[:72]
            it = QListWidgetItem(f"[{eng} · {st}]  {pr}")
            self.list_jobs.addItem(it)
        if self.list_jobs.count() == 0:
            self.list_jobs.addItem("Chưa có tác vụ video AI nào." if i18n.locale == "vi_VN" else "No AI video jobs yet.")
