"""AI Skill Center (web/skill-center.js) — 12 tab, gọi POST /api/skills/<action>.

Mọi quyền được kiểm ở backend (SkillCenter.handle); giao diện chỉ khóa nút cho dễ nhìn.
Kiểm thử ở đây là kiểm tra tĩnh / giả lập, không phải kết quả chạy thật của Claude Code / Codex hay nền tảng tạo video.
"""
import json
import time

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSpinBox, QTextEdit, QToolButton,
                               QVBoxLayout, QWidget)

from .. import icons
from ..api import run_async
from ..base import Page
from ..components.card_grid import CardGrid
from ..components.skill_panel import NO_PERM, SkillPanelMixin, engine_combo, esc, line, st, textedit, when
from ..settings_store import prefs
from ..widgets import (DropZone, Pill, Segmented, StatCard, Switch, button, card, colors, confirm, field, fill, hline, kv_row, label,
                       note, page_header, row, section, set_icon, stat_row, switch_row, table)

SECTIONS = [("library", "THƯ VIỆN SKILL"), ("settings", "CÀI ĐẶT SKILL & HỆ THỐNG")]
# Nhóm A–F của mục «Cài đặt Skill & hệ thống»: (chữ nhóm, tên, mô tả, các nội dung dựng sẵn)
GROUPS = [("A", "AI Engine", "Engine Claude Code / Codex / Gemini CLI: môi trường, đăng nhập và model.", ["overview"]),
          ("B", "Thư viện Skill", "Nhập gói Skill an toàn và đồng bộ sang Claude Code / Codex.", ["installer"]),
          ("C", "GitHub & Update", "Skill Engine V3, nguồn GitHub và cập nhật Skill.", ["v3"]),
          ("D", "Agent & Workflow defaults", "Phân công Agent mặc định và bảng Workflow.", ["agents", "board"]),
          ("E", "Phân quyền", "Quyền của từng vai trò trong Skill Center.", ["permissions"]),
          ("F", "Chẩn đoán", "Nhật ký chạy và trung tâm lỗi.", ["logs", "errors"])]
TAB_TITLES = {"overview": "Tổng quan Engine", "installer": "Cài đặt & đồng bộ", "v3": "Skill Engine V3 & GitHub", "agents": "Phân công Agent",
              "board": "Workflow Builder", "permissions": "Phân quyền", "logs": "Nhật ký chạy", "errors": "Trung tâm lỗi"}


def github_check_text(r):
    failed = sum(1 for s in r.get("sources") or [] if s.get("check_error"))
    return (f"Đã kiểm tra {max(0, r.get('checked', 0) - failed)} nguồn GitHub ({r.get('updates_available', 0)} nguồn có thay đổi)."
            + (f" {failed} nguồn chưa kiểm tra được (mất mạng hoặc GitHub giới hạn lượt)." if failed else ""))


TAB_GROUP = {tab: g for g, _n, _s, tabs in GROUPS for tab in tabs}
LIB_STATES = [("all", "Tất cả"), ("Published", "Published"), ("Testing", "Testing"), ("Approved", "Approved"), ("draft", "Có bản nháp"),
              ("Disabled", "Disabled")]
LIB_SORTS = [("name", "Tên A → Z"), ("state", "Trạng thái"), ("version", "Phiên bản mới nhất"), ("workflow", "Workflow")]


def _vkey(version):
    out = []
    for part in str(version or "0").replace("-", ".").split("."):
        out.append((0, int(part), "") if part.isdigit() else (1, 0, part))
    return out
AUDIT_LABEL = {"install": ("Mở trình cài engine", "info"), "sync": ("Đồng bộ", "ok"), "resolve": ("Xử lý xung đột", "warn"),
               "publish": ("Đã phát hành", "ok"), "published": ("Đã phát hành", "ok"), "rollback": ("Khôi phục phiên bản", "warn"),
               "test": ("Đã kiểm thử", "info"), "testing": ("Đưa vào kiểm thử", "info"), "candidate": ("Tạo bản nháp", "accent"),
               "draft": ("Tạo bản nháp", "accent"), "approved": ("Đã duyệt", "ok"), "rejected": ("Bị loại", "danger"),
               "disabled": ("Đã tắt", "muted"), "permissions": ("Đổi phân quyền", "warn"), "learning-ai": ("Học từ AI", "accent"),
               "models": ("Đổi model engine", "info")}
SIM_NOTE = ("Kiểm thử ở đây là kiểm tra tĩnh / giả lập (cấu trúc, luật, hồi quy chữ). Không phải kết quả chạy thật của "
            "Claude Code / Codex hay nền tảng tạo video.")


CAUSE_LABEL = {"analysis": "Phân tích video nguồn", "script": "Kịch bản", "character": "Nhân vật", "prompt": "Prompt",
               "camera": "Góc máy", "motion": "Chuyển động", "duration": "Thời lượng", "continuity": "Liền mạch",
               "audio": "Âm thanh", "edit": "Dựng / cắt", "other": "Khác"}


def cause_items(causes):
    """Backend trả CAUSES dạng danh sách mã (cũ có thể là dict mã → tên): luôn trả [(mã, nhãn)]."""
    if isinstance(causes, dict):
        return list(causes.items())
    return [(k, CAUSE_LABEL.get(k, k)) for k in causes or []]






AGENT_ROLE = {"system": "Điều phối workflow", "analysis": "Phân tích video", "content": "Kịch bản & sườn",
              "character": "Nhân vật và môi trường", "prompt": "Viết prompt video", "rendering": "Quy trình tạo cảnh",
              "narration": "Lời thoại / lời dẫn", "editing": "Dựng video", "qc": "Kiểm soát chất lượng"}
STATE_KIND = {"Published": "ok", "Draft": "warn", "Testing": "accent", "Approved": "info", "Disabled": "muted", "Rejected": "danger"}








def sync_count(s):
    d = (s or {}).get("done")
    if not d:
        return "—"
    parts = [f"Claude {d.get('claude')}", f"Codex {d.get('codex')}"]
    if "gemini" in d:
        parts.append(f"Gemini {d.get('gemini')}")
    return ", ".join(parts)




def html_table(headers, rows):
    head = "".join(f"<th align='left'>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table cellspacing='0' cellpadding='4' border='1' width='100%'><tr>{head}</tr>{body}</table>"










class SkillsPage(SkillPanelMixin, Page):
    """AI Skill Center — chỉ 2 mục ngang: THƯ VIỆN SKILL (mặc định) và CÀI ĐẶT SKILL & HỆ THỐNG. Không có thanh bên trong.

    Các tab cũ không mất: Thư viện → mục 1; Phiên bản / Kiểm thử → trong cửa sổ chi tiết Skill; Tổng quan Engine, Cài đặt & đồng bộ,
    Skill V3 & GitHub, Phân công Agent, Workflow, Phân quyền, Nhật ký, Trung tâm lỗi → các nhóm A–F của mục 2.
    Sườn / Duyệt kịch bản đã chuyển sang trang Viết kịch bản.
    """
    key = "skills"
    title = "AI Skill Center"

    def __init__(self, window):
        super().__init__(window)
        self.section = prefs.get("hq-skill-section", "library") or "library"
        if self.section not in dict(SECTIONS):
            self.section = "library"
        saved = prefs.get_json("hq-skill-groups")
        self.open_groups = set(saved) if isinstance(saved, list) else {"A"}
        self.info = None
        self.busy = False
        self.ui = {"skill": "", "candidate": "", "workflow": "", "project": "", "outline": "", "review": "", "task": ""}
        self.f = {}          # ô nhập của nội dung đang dựng
        self._sink = None    # gom nút thao tác của nội dung nhúng
        self._loading = False
        self._tokens = {}
        self.detail = None
        self.detail_view = "info"
        self.group_hosts = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 14)
        outer.setSpacing(12)
        self.role = Pill("", "accent")
        self.role.hide()
        self.head = page_header("Agent intelligence / Control center", "AI Skill Center",
                                "Quản trị kỹ năng, workflow và chất lượng đầu ra của Claude Code / Codex.",
                                [self.role, button("Làm mới", icon="refresh", slot=self.load)])
        self.head.actions.setAlignment(self.role, Qt.AlignVCenter)
        outer.addWidget(self.head)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.section_btns = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, name in SECTIONS:
            b = QPushButton(name.replace("&", "&&"))
            b.setProperty("tab", True)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setObjectName(f"section_{key}")
            b.clicked.connect(lambda _=False, k=key: self.set_section(k))
            group.addButton(b)
            bar.addWidget(b)
            self.section_btns[key] = b
        bar.addStretch(1)
        outer.addLayout(bar)
        self.area = QScrollArea()
        self.area.setObjectName("plainScroll")
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(self.area, 1)
        foot = label("Kỹ năng và quyền luôn được xác minh phía backend.", "small", wrap=False)
        outer.addWidget(foot)
        self._set_body(label("Đang tải…", "muted"))
        self.timer = QTimer(self, interval=5000, timeout=self._auto)
        self.section_btns[self.section].setChecked(True)

    # ------------------------------------------------------------------ hạ tầng
    def _set_body(self, widget):
        old = self.area.takeWidget()
        if old is not None:
            old.deleteLater()
        self.area.setWidget(widget)

    def set_actions(self, *widgets):
        """Nội dung nhúng gọi hàm này để đặt nút thao tác; gom lại và hiện ngay trên nội dung đó."""
        if self._sink is not None:
            self._sink.extend(w for w in widgets if w is not None)
        else:
            for w in widgets:   # dựng ngoài khung nhúng (kiểm thử gọi trực tiếp): giữ nút làm con của trang, không hiển thị
                if w is not None:
                    w.setParent(self)
                    w.hide()

    # ------------------------------------------------------------------ vòng đời
    def on_show(self):
        super().on_show()
        self.load()
        self.timer.start()

    def on_hide(self):
        super().on_hide()
        self.timer.stop()

    def set_section(self, key, remember=True):
        if key not in dict(SECTIONS):
            return
        self.section = key
        self.section_btns[key].setChecked(True)
        if remember:
            prefs.set("hq-skill-section", key)
        self.render()

    def _tab_clicked(self, key):
        """Điều hướng theo tên tab cũ (các nút trong nội dung vẫn gọi tên này): đưa tới đúng mục / nhóm / cửa sổ chi tiết."""
        if key == "library":
            self.close_detail()
            return self.set_section("library")
        if key in ("versions", "testing"):
            return self.open_detail(self.ui.get("skill") or "", key)
        group = TAB_GROUP.get(key)
        if group:
            self.close_detail()
            self.open_groups.add(group)
            prefs.set_json("hq-skill-groups", sorted(self.open_groups))
            self.set_section("settings")
            QTimer.singleShot(250, lambda: self._reveal(group))

    def _reveal(self, group):
        host = self.group_hosts.get(group)
        if host is not None:
            try:
                self.area.ensureWidgetVisible(host, 0, 40)
            except RuntimeError:
                pass

    def _auto(self):
        # Chỉ Nhật ký (nhóm F) tự làm mới và chỉ khi không có ô đang gõ; Duyệt kịch bản đã nằm ở trang Viết kịch bản.
        if self.section == "settings" and "F" in self.open_groups and self.visible_now:
            fw = self.focusWidget()
            if not (fw and self.area.isAncestorOf(fw) and isinstance(fw, (QLineEdit, QPlainTextEdit))):
                holder = getattr(self, "logs_holder", None)
                if holder is not None and shiboken6.isValid(holder):  # chỉ Nhật ký: dựng lại cả nhóm làm mất chữ đang ghi ở Trung tâm lỗi
                    self._embed("logs", holder, quiet=True)

    def load(self, *_):
        def ok(info):
            self.info = info
            if not self.ui["workflow"]:
                self.ui["workflow"] = ((info.get("workflows") or [{}])[0]).get("slug") or ""
            self.role.set(str(info.get("role_name") or ""), "accent")
            self.role.show()
            self.render()

        def fail(e):
            w, lay = self.page()
            lay.addWidget(label(str(e), "error"))
            lay.addStretch(1)
            self._set_body(w)
        run_async(lambda: self.c("overview"), ok, fail)

    def render(self, quiet=False):
        if self.info is None:
            return
        if self.section == "settings":
            self._render_settings(quiet)
        else:
            self._render_library(quiet)
        if self.detail is not None:
            self._render_detail(quiet=True)

    refresh_tab = render

    # ------------------------------------------------------------------ nhúng nội dung (loader nền + builder giao diện)
    def _embed(self, tab, holder, quiet=False):
        """Dựng nội dung của `tab` vào `holder` (QWidget có layout dọc). Gọi lại thì thay nội dung, bỏ kết quả cũ đến muộn."""
        token = object()
        self._tokens[id(holder)] = token
        loader, builder = getattr(self, "load_" + tab), getattr(self, "build_" + tab)

        def ok(data):
            if self._tokens.get(id(holder)) is not token or not shiboken6.isValid(holder):
                return
            self._sink = []
            try:
                w = builder(data)
            finally:
                acts, self._sink = self._sink, None
            lay = holder.layout()
            while lay.count():
                it = lay.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            if acts:
                lay.addWidget(row(None, *acts))
            lay.addWidget(w)

        def fail(e):
            if quiet or self._tokens.get(id(holder)) is not token or not shiboken6.isValid(holder):
                return
            lay = holder.layout()
            while lay.count():
                it = lay.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            lay.addWidget(label(str(e), "error"))
        run_async(loader, ok, fail)

    @staticmethod
    def _holder():
        h = QWidget()
        lay = QVBoxLayout(h)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        return h

    # ------------------------------------------------------------------ mục 2: Cài đặt skill & hệ thống (nhóm A–F)
    def _render_settings(self, quiet=False):
        pos = self.area.verticalScrollBar().value() if quiet else 0
        w, lay = self.page()
        self.group_hosts = {}
        self.group_bodies = {}
        for letter, name, sub, tabs in GROUPS:
            box, bl = card()
            bl.setSpacing(6)
            opened = letter in self.open_groups
            head = QPushButton(f"{letter}   {name}")
            head.setObjectName("groupHead")
            head.setCheckable(True)
            head.setChecked(opened)
            head.setCursor(Qt.PointingHandCursor)
            head.setIcon(icons.icon("chevron-down" if opened else "chevron-right", colors()["muted"]))
            head.setStyleSheet("text-align:left; padding:8px 4px; font-weight:600; border:0; background:transparent;")
            head.setToolTip(sub)
            head.clicked.connect(lambda _=False, g=letter: self._toggle_group(g))
            bl.addWidget(head)
            bl.addWidget(label(sub, "small"))
            body = self._holder()
            bl.addWidget(body)
            body.setVisible(opened)   # sau khi đã có cha: tránh hiện thành cửa sổ rời
            self.group_hosts[letter] = box
            self.group_bodies[letter] = body
            lay.addWidget(box)
        lay.addStretch(1)
        self._set_body(w)
        for letter, _name, _sub, _tabs in GROUPS:
            if letter in self.open_groups:
                self._fill_group(letter, quiet=quiet)
        if quiet:
            QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(pos))

    def _toggle_group(self, letter):
        if letter in self.open_groups:
            self.open_groups.discard(letter)
        else:
            self.open_groups.add(letter)
        prefs.set_json("hq-skill-groups", sorted(self.open_groups))
        self._render_settings(quiet=True)

    def _fill_group(self, letter, quiet=False):
        body = self.group_bodies.get(letter)
        if body is None or not shiboken6.isValid(body):
            return
        tabs = next(t for g, _n, _s, t in GROUPS if g == letter)
        lay = body.layout()
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for tab in tabs:
            if len(tabs) > 1:
                lay.addWidget(label(TAB_TITLES[tab], "h3"))
            h = self._holder()
            lay.addWidget(h)
            if tab == "logs":
                self.logs_holder = h
            self._embed(tab, h, quiet=quiet)

    # ------------------------------------------------------------------ cửa sổ chi tiết Skill (Thông tin / Phiên bản / Kiểm thử)
    def open_detail(self, sid, view="info"):
        if sid:
            if sid != self.ui.get("skill"):
                self.ui["candidate"] = ""  # mở kỹ năng khác khi đang xem bản nháp: không giữ bản nháp của kỹ năng cũ
            self.ui["skill"] = sid
        if view == "testing":
            self.ui["test_skill"] = self.ui.get("skill")
        self.detail_view = view if view in ("info", "versions", "testing") else "info"
        if self.detail is None:
            dlg = QDialog(self)
            dlg.setWindowTitle("Chi tiết Skill")
            dlg.resize(820, 720)
            lay = QVBoxLayout(dlg)
            self.detail_seg = Segmented([("info", "Thông tin"), ("versions", "Phiên bản & khôi phục"), ("testing", "Kiểm thử")], self.detail_view)
            self.detail_seg.changed.connect(self._detail_tab)
            lay.addWidget(self.detail_seg)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.detail_host = self._holder()
            scroll.setWidget(self.detail_host)
            lay.addWidget(scroll, 1)
            dlg.finished.connect(lambda _r: self._detail_closed())
            self.detail = dlg
        else:
            self.detail_seg.set_current(self.detail_view)
        self.detail.show()
        self.detail.raise_()
        self._render_detail()

    def _detail_tab(self, key):
        self.detail_view = key
        if key == "testing":
            self.ui["test_skill"] = self.ui.get("skill")
        self._render_detail()

    def _render_detail(self, quiet=False):
        if self.detail is None:
            return
        tab = {"info": "detail", "versions": "versions", "testing": "testing"}[self.detail_view]
        self._embed(tab, self.detail_host, quiet=quiet)

    def _detail_closed(self):
        self.detail = None
        self.ui["candidate"] = ""
        self.render(quiet=True)

    def close_detail(self):
        if self.detail is not None:
            self.detail.close()

    def load_detail(self):
        d = {}
        if self.ui["candidate"]:
            try:
                d["candidate"] = self.c("candidate", {"id": self.ui["candidate"]})
            except Exception:  # noqa: BLE001 — bản nháp đã bị xóa hoặc không tồn tại
                self.ui["candidate"] = ""
        if "candidate" not in d and self.ui["skill"]:
            d["skill"] = self.c("skill", {"id": self.ui["skill"]})
        return d

    def build_detail(self, d):
        w, lay = self.page()
        if "candidate" in d:
            self.candidate_view(lay, d["candidate"])
        elif "skill" in d:
            self.skill_view(lay, d["skill"])
        else:
            lay.addWidget(label("Chọn một kỹ năng để xem chi tiết.", "muted"))
        return w

    # ------------------------------------------------------------------ 1. Tổng quan
    def load_overview(self):
        self.info = self.c("overview")
        audit = []
        if self.can("view_logs"):
            try:
                audit = (self.c("logs").get("audit") or [])[:6]
            except Exception:  # noqa: BLE001 — nhật ký là phần phụ, lỗi thì bỏ qua
                audit = []
        try:
            cands = self.c("library").get("candidates") or []
        except Exception:  # noqa: BLE001
            cands = []
        return {**self.info, "_audit": audit, "_cands": cands}

    def build_overview(self, info):
        self.set_actions()
        w, lay = self.page()
        c, env = info.get("counts") or {}, info.get("environment") or {}
        lay.addWidget(stat_row(StatCard("box", "Skill đang dùng", str(c.get("published", 0))),
                               StatCard("pen", "Bản nháp", str(c.get("candidates", 0))),
                               StatCard("layers", "Dự án", str(c.get("projects", 0))),
                               StatCard("shield", "Xung đột", str(c.get("conflicts", 0)))))
        checks = env.get("checks") or []
        # Claude Code, Codex, Gemini CLI, Python Runtime; công cụ khác chỉ hiện khi thiếu
        shown = sorted([x for x in checks if x.get("key") in ("claude", "codex", "gemini", "python")],
                       key=lambda x: ("claude", "codex", "gemini", "python").index(x.get("key"))) + \
                [x for x in checks if x.get("key") not in ("claude", "codex", "gemini", "python") and not x.get("ok")]
        box, bl = section("Môi trường Engine")
        for chk in shown:
            key = chk.get("key")
            if key in ("claude", "codex", "gemini"):
                sub = ("CLI đã sẵn sàng" if chk.get("login") is not False else "CLI chưa đăng nhập") if chk.get("ok") else "Chưa cài"
                if chk.get("login") is True:
                    sub = "CLI đã đăng nhập"
                pill = ("LIVE", "ok") if chk.get("ok") else ("Chưa có", "muted")
                name = chk.get("name")
            elif key == "python":
                name, sub = "Python Runtime", "Môi trường cục bộ" + (f" · {str(chk.get('version') or '').split()[-1]}" if chk.get("version") else "")
                pill = ("OK", "ok") if chk.get("ok") else ("Chưa có", "danger")
            else:
                name, sub = chk.get("name"), str(chk.get("note") or "Chưa cài")[:70]
                pill = ("Chưa có", "danger" if chk.get("required") else "muted")
            t = self._tile("terminal" if key in ("claude", "codex", "gemini") else "monitor", str(name or ""), sub, pill)
            t.setToolTip(str(chk.get("version") or chk.get("note") or ""))
            bl.addWidget(t)
        chk_btn = button("Kiểm tra môi trường", icon="refresh", slot=lambda: self.run(
            lambda: self.c("env", {"refresh": True}), "Đã kiểm tra lại môi trường.", lambda _r: self.load()))
        bl.addWidget(chk_btn)
        bl.addStretch(1)
        right, rl = section("Trạng thái kỹ năng")
        cands = info.get("_cands") or []
        bars = (("Published", c.get("published", 0), "ok"),
                ("Draft", sum(1 for x in cands if x.get("state") == "Draft"), "accent"),
                ("Testing", sum(1 for x in cands if x.get("state") in ("Testing", "Approved")), "accent"),
                ("Disabled", c.get("disabled", 0), "warn"))
        top = max([1] + [int(v or 0) for _t, v, _k in bars])
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        for i, (text, value, tone) in enumerate(bars):
            grid.addWidget(label(text, "muted", wrap=False), i, 0)
            bar = QProgressBar()
            bar.setProperty("kind", tone)
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            bar.setRange(0, top)
            bar.setValue(int(value or 0))
            grid.addWidget(bar, i, 1)
            grid.addWidget(label(str(value or 0), "strong", wrap=False), i, 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnMinimumWidth(0, 90)
        rl.addLayout(grid)
        if c.get("with_errors"):
            rl.addWidget(label(f"{c['with_errors']} kỹ năng lỗi manifest — xem Trung tâm lỗi.", "error"))
        rl.addWidget(hline())
        rl.addWidget(note("Kiểm thử là kiểm tra tĩnh/giả lập, không phải chạy AI thực tế.", "accent", "help"))
        rl.addStretch(1)
        lay.addWidget(self.hbox((box, 1), (right, 1)))
        box, bl = section("Hoạt động gần đây")
        audit = info.get("_audit") or []
        if audit:
            rows = []
            for a in audit:
                text, kind = AUDIT_LABEL.get(str(a.get("action")), (str(a.get("action")), "muted"))
                act, det = str(a.get("action")), str(a.get("detail") or "")
                status = {"publish": ("Published", "ok"), "published": ("Published", "ok"), "candidate": ("Draft", "warn"),
                          "draft": ("Draft", "warn"), "testing": ("Testing", "accent"), "approved": ("Approved", "info"),
                          "rejected": ("Rejected", "danger"), "disabled": ("Disabled", "muted"), "sync": ("Đã xong", "ok"),
                          "rollback": ("Đã khôi phục", "warn"), "resolve": ("Đã xử lý", "ok"), "permissions": ("Đã lưu", "ok"),
                          "install": ("Đã mở", "info"), "learning-ai": ("Đang chạy", "accent")}.get(act)
                if act == "test":
                    status = ("Passed", "ok") if det.startswith("đạt") else ("Failed", "danger")
                pill = Pill(*(status or (text, kind)))
                pill.setToolTip(f"{a.get('actor') or ''} · {det}")
                rows.append([time.strftime("%H:%M", time.localtime(float(a.get("at") or 0))), text, str(a.get("target") or ""), pill])
            bl.addWidget(self.dtable(["THỜI GIAN", "SỰ KIỆN", "ĐỐI TƯỢNG", "TRẠNG THÁI"], rows, {0: 190, 1: 300, 3: 200}, stretch=2))
        else:
            bl.addWidget(label("Chưa có thao tác nào được ghi." if self.can("view_logs") else "Vai trò của bạn không xem được nhật ký.", "muted"))
        lay.addWidget(box)
        if c.get("candidates"):
            lay.addWidget(note(f"Có {c['candidates']} bản nháp đang chờ kiểm thử/duyệt. Mở Thư viện Skill để quản lý.", "accent", "box"))
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------ 2. Thư viện
    # ------------------------------------------------------------------ mục 1: Thư viện Skill
    def _render_library(self, quiet=False):
        token = object()
        self._lib_token = token
        pos = self.area.verticalScrollBar().value() if quiet else 0

        def ok(data):
            if self._lib_token is not token or self.section != "library":
                return
            w = self.build_library(data)
            self._set_body(w)
            if quiet:
                QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(pos))

        def fail(e):
            if self._lib_token is not token or quiet:
                return
            w, lay = self.page()
            lay.addWidget(label(str(e), "error"))
            lay.addStretch(1)
            self._set_body(w)
        run_async(self.load_library, ok, fail)

    def load_library(self):
        return {"lib": self.c("library")}

    def pins(self):
        raw = prefs.get_json("hana-skill-pins")
        return set(raw) if isinstance(raw, list) else set()

    def toggle_pin(self, sid):
        pins = self.pins()
        pins.symmetric_difference_update({sid})
        prefs.set_json("hana-skill-pins", sorted(pins))
        self.render(quiet=True)

    def build_library(self, data):
        w, lay = self.page()
        lib = data["lib"]
        skills = list(lib.get("skills") or [])
        cands = list(lib.get("candidates") or [])
        wf_names = {x.get("slug"): x.get("name") for x in (self.info or {}).get("workflows") or []}
        pins = self.pins()
        cats = sorted({str(s.get("category") or "") for s in skills if s.get("category")})

        # ---- thanh công cụ ----
        count = Pill("", "accent")
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title_row.addWidget(label("Thư viện Skill", "h2", wrap=False))
        title_row.addWidget(count)
        title_row.addStretch(1)
        imp = self.pbtn("Nhập Skill", "import_skill", lambda: self._tab_clicked("installer"), primary=True)
        set_icon(imp, "upload", "accent_text")
        imp.setToolTip("Nhập gói Skill an toàn (.zip) — mở nhóm B ở mục Cài đặt.")
        ins = self.pbtn("Cài Engine", "install_engine", lambda: self._tab_clicked("overview"))
        set_icon(ins, "download", "text")
        ins.setToolTip("Kiểm tra / cài Claude Code, Codex, Gemini CLI — nhóm A.")
        upd = button("Kiểm tra cập nhật", icon="refresh", slot=lambda: self._tab_clicked("v3"))
        upd.setToolTip("Nguồn GitHub và cập nhật Skill — nhóm C.")
        for b in (imp, ins, upd, button("Làm mới", icon="refresh", slot=self.load)):
            title_row.addWidget(b)
        lay.addLayout(title_row)

        search = QLineEdit(self.ui.get("lib_q", ""))
        search.setPlaceholderText("Tìm tên Skill…")
        search.addAction(icons.icon("search", colors()["muted"]), QLineEdit.LeadingPosition)
        search.setMinimumWidth(180)
        cat = QComboBox()
        cat.addItem("Nhóm: Tất cả", "")
        for c in cats:
            cat.addItem(f"Nhóm: {AGENT_ROLE.get(c, c)}", c)
        cat.setCurrentIndex(max(0, cat.findData(self.ui.get("lib_cat", ""))))
        state = QComboBox()
        for key, text in LIB_STATES:
            state.addItem(f"Trạng thái: {text}", key)
        state.setCurrentIndex(max(0, state.findData(self.ui.get("lib_state") or "all")))
        sort = QComboBox()
        for key, text in LIB_SORTS:
            sort.addItem(f"Sắp xếp: {text}", key)
        sort.setCurrentIndex(max(0, sort.findData(self.ui.get("lib_sort") or "name")))
        view = Segmented([("grid", "Thẻ"), ("list", "Danh sách")], self.ui.get("lib_view") or "grid")
        for c in (cat, state, sort):
            c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(12)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        tools.addWidget(search, 1)
        for c in (cat, state, sort):
            tools.addWidget(c)
        tools.addWidget(view)
        lay.addLayout(tools)

        body = QVBoxLayout()
        lay.addLayout(body)

        def shown():
            q, c, s = search.text().strip().lower(), cat.currentData(), state.currentData()
            out = []
            for sk in skills:
                if q and q not in (str(sk.get("name") or "") + " " + str(sk.get("id") or "")).lower():
                    continue
                if c and sk.get("category") != c:
                    continue
                if s == "draft" and not sk.get("candidates"):
                    continue
                if s not in ("all", "draft") and sk.get("state") != s:
                    continue
                out.append(sk)
            key = sort.currentData()
            if key == "state":
                out.sort(key=lambda x: (str(x.get("state")), str(x.get("name")).lower()))
            elif key == "version":
                out.sort(key=lambda x: _vkey(x.get("version")), reverse=True)
            elif key == "workflow":
                out.sort(key=lambda x: (str(x.get("workflow")), str(x.get("name")).lower()))
            else:
                out.sort(key=lambda x: str(x.get("name") or "").lower())
            out.sort(key=lambda x: x.get("id") not in pins)   # Skill đã ghim luôn ở đầu
            return out

        def refill(*_):
            self.ui.update(lib_q=search.text(), lib_cat=cat.currentData() or "", lib_state=state.currentData() or "all",
                           lib_sort=sort.currentData() or "name", lib_view=view.current() or "grid")
            while body.count():
                it = body.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            items = shown()
            count.set(f"{len(items)}/{len(skills)} Skill", "accent")
            if not items:
                body.addWidget(note("Không có Skill khớp bộ lọc." if skills else
                                    "Chưa có Skill nào. Bấm «Nhập Skill» để nhập gói .zip, hoặc «Cài Engine» nếu chưa cài Claude Code / Codex.",
                                    "accent", "help"))
                return
            if view.current() == "list":
                rows = []
                for sk in items:
                    rows.append([("★ " if sk.get("id") in pins else "") + str(sk.get("name") or ""), wf_names.get(sk.get("workflow"), sk.get("workflow")),
                                 AGENT_ROLE.get(sk.get("category"), sk.get("category") or "—"), str(sk.get("version") or ""), self._state_pill(sk)])
                t = self.dtable(["TÊN SKILL", "WORKFLOW", "NHÓM", "VERSION", "TRẠNG THÁI"], rows, {1: 180, 2: 170, 3: 90, 4: 130},
                                select=lambda r: self.open_detail(items[r].get("id")))
                for r in range(len(rows)):
                    it = t.item(r, 0)
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                body.addWidget(t)
            else:
                grid = CardGrid(min_card=300)
                grid.set_widgets([self._skill_card(sk, wf_names, sk.get("id") in pins) for sk in items])
                body.addWidget(grid)
        for sig in (search.textChanged, cat.currentIndexChanged, state.currentIndexChanged, sort.currentIndexChanged, view.changed):
            sig.connect(refill)
        refill()

        pending = [c for c in cands if c.get("state") in ("Draft", "Testing", "Approved")]
        if pending:
            lay.addWidget(label("BẢN NHÁP CHỜ XỬ LÝ", "groupLabel", wrap=False))
            for cnd in pending[:12]:
                t = self._tile("pen", f"{cnd.get('skill_id') or ''} · {str(cnd.get('note') or cnd.get('source') or 'Bản nháp')[:40]}",
                               when(cnd.get("updated")), (st(cnd.get("state")), STATE_KIND.get(cnd.get("state"), "muted")))
                lay.addWidget(self.tile_button(t, lambda i=cnd.get("id"), s=cnd.get("skill_id"): self._pick_candidate(i, skill=s)))
        lay.addStretch(1)
        return w

    def _state_pill(self, sk):
        state = sk.get("state")
        pill = Pill("Lỗi" if sk.get("errors") else str(state), "danger" if sk.get("errors") else STATE_KIND.get(state, "muted"))
        if sk.get("candidates"):
            pill.setToolTip(f"{sk['candidates']} bản nháp chờ")
        return pill

    def _skill_card(self, sk, wf_names, pinned):
        frame, fl = card()
        fl.setSpacing(6)
        top = QHBoxLayout()
        name = label(str(sk.get("name") or sk.get("id")), "strong", wrap=False)
        name.setToolTip(str(sk.get("id") or ""))
        top.addWidget(name, 1)
        top.addWidget(self._state_pill(sk))
        fl.addLayout(top)
        meta = " · ".join(x for x in (wf_names.get(sk.get("workflow"), sk.get("workflow")), AGENT_ROLE.get(sk.get("category"), sk.get("category")),
                                      f"v{sk.get('version')}" if sk.get("version") else "") if x)
        m = label(meta, "small", wrap=False)
        m.setToolTip(meta)
        fl.addWidget(m)
        if sk.get("candidates"):
            fl.addWidget(label(f"{sk['candidates']} bản nháp chờ", "small", wrap=False))
        sid = sk.get("id")
        pin = button("Bỏ ghim" if pinned else "Ghim", icon="star", slot=lambda: self.toggle_pin(sid))
        pin.setToolTip("Ghim lên đầu thư viện (chỉ trên máy này).")
        fl.addWidget(row(button("Chi tiết", slot=lambda: self.open_detail(sid)), pin, None))
        return frame

    def nav_icon_btn(self, b, name):
        if b is not None:
            b.setIcon(icons.icon(name, colors()["accent_text"] if b.property("primary") else colors()["text"]))

    def _pick_skill(self, sid):
        self.open_detail(sid)

    def _pick_candidate(self, cid, go=None, skill=None):
        if skill:
            self.ui["skill"] = skill
        self.ui["candidate"] = cid or ""
        self.open_detail(skill or self.ui.get("skill") or "", "info")

    def skill_view(self, lay, d):
        m, sid = d.get("manifest") or {}, self.ui["skill"]
        state = m.get("state")
        lay.addWidget(Pill(f"{state} · v{m.get('version')}", STATE_KIND.get(state, "muted")))
        lay.addWidget(label(str(m.get("name") or ""), "h3"))
        lay.addWidget(label(str(m.get("description") or ""), "muted"))
        wf_names = {x.get("slug"): x.get("name") for x in (self.info or {}).get("workflows") or []}
        engines = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}
        for k, v in (("Workflow", wf_names.get(sid.split("/")[0], sid.split("/")[0])), ("Phiên bản", m.get("version")),
                     ("Manifest", "skill.json"), ("Nguồn", "SKILL.md"),
                     ("Kết nối", " / ".join(engines.get(e, e) for e in m.get("engines") or []) or "—")):
            lay.addWidget(kv_row(k, label(str(v or "—"), "kvValue", wrap=False)))
            lay.addWidget(hline())
        if d.get("errors"):
            lay.addWidget(note("Lỗi manifest: " + esc("; ".join(d["errors"])), "danger", "alert"))
        lay.addWidget(label("TỆP KỸ NĂNG", "groupLabel", wrap=False))
        lay.addWidget(self.tile_button(self._tile("file", "SKILL.md", "Hướng dẫn chính"),
                                       lambda: self.text_dialog(f"{sid} · SKILL.md (chỉ đọc)", d.get("skill_md") or "")))
        lay.addWidget(self.tile_button(self._tile("file", "skill.json", "Metadata & schema"),
                                       lambda: self.text_dialog(f"{sid} · skill.json (chỉ đọc)", json.dumps(m, ensure_ascii=False, indent=2))))
        new = self.pbtn("  Tạo bản nháp", "edit_draft", lambda: self._candidate_new(sid), primary=True)
        self.nav_icon_btn(new, "pen")
        lay.addWidget(new)
        hist = button("Xem phiên bản", icon="clock", slot=lambda: (self.ui.__setitem__("skill", sid), self._tab_clicked("versions")))
        lay.addWidget(hist)
        state_btn = (self.pbtn("Bật lại kỹ năng", "publish", lambda: self._skill_state(sid, "Published")) if state == "Disabled"
                     else self.pbtn("Tắt kỹ năng", "publish", lambda: self._skill_state(sid, "Disabled")))
        if d.get("candidates"):
            lay.addWidget(label("BẢN ỨNG VIÊN", "groupLabel", wrap=False))
            for cnd in d["candidates"]:
                t = self._tile("pen", str(cnd.get("note") or cnd.get("source") or "Bản nháp")[:48], when(cnd.get("updated")),
                               (st(cnd.get("state")), STATE_KIND.get(cnd.get("state"), "muted")))
                lay.addWidget(self.tile_button(t, lambda i=cnd.get("id"): self._pick_candidate(i)))
        lay.addWidget(state_btn)

    def _candidate_new(self, sid, note_text=None):
        """Tạo bản nháp mới từ kỹ năng đang dùng (không sửa thẳng bản live)."""
        if not sid:
            return
        if not self.can("edit_draft"):
            self.toast(NO_PERM, True)
            return

        def create(text):
            clean = (text or "").strip() or "Sửa kỹ năng"
            self.run(
                lambda: self.c("candidate-new", {"id": sid, "note": clean}),
                "Đã tạo bản nháp kỹ năng.",
                lambda r: (self.ui.update(skill=sid, candidate=str((r or {}).get("id") or "")), self.load()),
            )

        if note_text is not None:
            create(note_text)
            return
        note_in = line("Sửa kỹ năng", "Mô tả ngắn lý do chỉnh sửa bản nháp...")
        self.form_dialog("Tạo bản nháp kỹ năng", [("Ghi chú bản nháp", note_in)], "Tạo bản nháp",
                         lambda: create(note_in.text()),
                         intro=f"Bản nháp được sao chép từ {sid} sang khu chờ để chỉnh sửa, kiểm thử và duyệt trước khi phát hành.")

    def _skill_state(self, sid, state):
        """Bật (Published) hoặc Tắt (Disabled) một kỹ năng đang dùng (chỉ Super Admin / quyền publish)."""
        if not sid or state not in ("Published", "Disabled"):
            return
        if not self.can("publish"):
            self.toast(NO_PERM, True)
            return
        action_label = "tắt" if state == "Disabled" else "bật lại"
        msg = (f"Bạn có chắc muốn tắt kỹ năng «{sid}»? Lần đồng bộ tiếp theo sẽ gỡ bản sao của kỹ năng này khỏi Claude Code / Codex."
               if state == "Disabled" else
               f"Bạn có chắc muốn bật lại kỹ năng «{sid}» về trạng thái Published và đồng bộ sang engine?")
        if not confirm(self, msg, f"Xác nhận {action_label} kỹ năng"):
            return
        self.run(
            lambda: self.c("skill-state", {"id": sid, "state": state}),
            f"Đã {action_label} kỹ năng {sid}.",
            lambda _r: self.load(),
        )

    def candidate_view(self, lay, cnd):
        """Xem, sửa, kiểm thử, duyệt / từ chối và phát hành một bản ứng viên kỹ năng."""
        cid = str(cnd.get("id") or "")
        sid = str(cnd.get("skill_id") or self.ui.get("skill") or "")
        state = str(cnd.get("state") or "Draft")
        editable = state in ("Draft", "Testing") and self.can("edit_draft")
        tests = cnd.get("tests") or []
        latest_sim = next((t for t in tests if t.get("kind") == "simulated"), None)
        latest_eng = next((t for t in tests if t.get("kind") == "engine" and t.get("sha") == cnd.get("current_sha")), None)
        changed_since_test = bool(cnd.get("changed_since_test"))
        sim_passed = bool(latest_sim and latest_sim.get("ok") and latest_sim.get("sha") == cnd.get("current_sha") and not changed_since_test)
        eng_failed = bool(latest_eng and not latest_eng.get("ok"))

        back = button("← Quay lại kỹ năng", slot=lambda: (self.ui.update(skill=sid, candidate=""), self.render(quiet=True)))
        lay.addWidget(row(back, None, Pill(f"{st(state)} ({state})", STATE_KIND.get(state, "muted")), stretch_end=False))
        lay.addWidget(label(f"Bản ứng viên · {sid}", "h3"))
        if cnd.get("note"):
            lay.addWidget(label(str(cnd["note"]), "muted"))

        for k, v in (("Mã bản nháp", cid), ("Nguồn", cnd.get("source") or "edit"),
                     ("Phiên bản gốc", cnd.get("base_version") or "mới"), ("Cập nhật", when(cnd.get("updated")) or "—")):
            lay.addWidget(kv_row(k, label(str(v), "kvValue", wrap=False)))
            lay.addWidget(hline())

        if changed_since_test:
            lay.addWidget(note("Bản nháp đã thay đổi sau lần kiểm thử gần nhất. Cần chạy kiểm thử lại trước khi duyệt.", "warn", "alert"))

        # Chỉnh sửa SKILL.md / skill.json
        files = {
            "SKILL.md": str(cnd.get("skill_md") or ""),
            "skill.json": json.dumps(cnd.get("manifest") or {}, ensure_ascii=False, indent=2),
        }
        active_file = {"name": self.ui.get("cand_file") if self.ui.get("cand_file") in files else "SKILL.md"}
        file_seg = Segmented([("SKILL.md", "SKILL.md"), ("skill.json", "skill.json")], active_file["name"])
        editor = textedit(files[active_file["name"]], height=220, readonly=not editable)
        editor.setObjectName("log")
        self.f["candidate_editor"] = editor
        self.f["candidate_file"] = file_seg

        def switch_file(name):
            if name not in files:
                return
            files[active_file["name"]] = editor.toPlainText()
            active_file["name"] = name
            self.ui["cand_file"] = name
            editor.setPlainText(files[name])

        plain = lambda text: text.replace("\r\n", "\n").replace("\xa0", " ")  # giống chữ đọc lại từ ô soạn
        saved = {name: plain(text) for name, text in files.items()}

        def unsaved():
            """[(file, chữ)] đã sửa mà chưa lưu, kể cả file đang không hiện; None nếu skill.json sai định dạng."""
            files[active_file["name"]] = editor.toPlainText()
            changed = [(name, text) for name, text in files.items() if plain(text) != saved[name]] if editable else []
            for name, text in changed:
                if name == "skill.json":
                    try:
                        json.loads(text)
                    except ValueError as err:
                        self.toast(f"skill.json không phải JSON hợp lệ: {err}", True)
                        return None
            return changed

        def save_files(changed):
            for name, text in changed:
                self.c("candidate-save", {"id": cid, "file": name, "text": text})

        file_seg.changed.connect(switch_file)
        lay.addWidget(row(label("NỘI DUNG BẢN NHÁP", "groupLabel", wrap=False), None, file_seg, stretch_end=False))
        lay.addWidget(editor)

        def save_draft():
            changed = unsaved()
            if changed is None:
                return
            changed = changed or [(active_file["name"], files[active_file["name"]])]
            self.run(
                lambda: save_files(changed),
                f"Đã lưu {', '.join(name for name, _text in changed)} cho bản nháp.",
                lambda _r: self.render(quiet=True),
            )

        def run_test():
            changed = unsaved()
            if changed is None:
                return

            def work():
                save_files(changed)  # kiểm thử đúng nội dung đang thấy, không làm mất phần chưa lưu
                return self.c("candidate-test", {"id": cid})
            self.run(
                work,
                lambda r: ("Kiểm thử tĩnh/giả lập ĐẠT." if ((r or {}).get("tests") or [{}])[0].get("ok")
                           else "Kiểm thử tĩnh/giả lập CHƯA ĐẠT — xem chi tiết bên dưới."),
                lambda _r: self.load(),
            )

        def do_approve():
            self.run(
                lambda: self.c("approve", {"id": cid}),
                "Đã duyệt bản ứng viên (Approved).",
                lambda _r: self.load(),
            )

        def do_reject():
            reason = line("", "Lý do từ chối bản ứng viên...")
            self.form_dialog(
                "Từ chối bản ứng viên",
                [("Lý do từ chối", reason)],
                "Xác nhận từ chối",
                lambda: self.run(
                    lambda: self.c("reject", {"id": cid, "note": reason.text().strip()}),
                    "Đã từ chối bản ứng viên.",
                    lambda _r: self.load(),
                ),
                intro=f"Đánh dấu bản ứng viên {cid} ({sid}) là Bị loại (Rejected).",
            )

        def do_publish():
            rel_note = line(str(cnd.get("note") or ""), "Ghi chú phát hành cho CHANGELOG...")
            self.form_dialog(
                "Phát hành kỹ năng",
                [("Ghi chú phát hành", rel_note)],
                "Phát hành ngay",
                lambda: self.run(
                    lambda: self.c("publish", {"id": cid, "note": rel_note.text().strip()}),
                    lambda r: f"Đã phát hành {sid} v{(r or {}).get('version', '')} và đồng bộ ({sync_count((r or {}).get('sync'))}).",
                    lambda _r: (self.ui.update(skill=sid, candidate=""), self.load()),
                ),
                intro=f"Bản live hiện tại của {sid} sẽ được chụp snapshot lưu lịch sử trước khi thay bằng bản ứng viên này.",
            )

        save_btn = self.pbtn("Lưu bản nháp", "edit_draft", save_draft, enabled=state in ("Draft", "Testing"), primary=editable)
        test_btn = self.pbtn("Kiểm thử", "test_skill", run_test, enabled=state in ("Draft", "Testing", "Approved"))
        approve_btn = self.pbtn("Duyệt", "approve", do_approve, enabled=state == "Testing" and sim_passed and not eng_failed)
        reject_btn = self.pbtn("Từ chối", "approve", do_reject, enabled=state not in ("Published", "Rejected"), danger=True)
        publish_btn = self.pbtn("Phát hành", "publish", do_publish, enabled=state == "Approved", primary=state == "Approved")
        lay.addWidget(row(save_btn, test_btn, approve_btn, reject_btn, publish_btn))

        # Kết quả kiểm thử gần nhất
        lay.addWidget(label("KẾT QUẢ KIỂM THỬ", "groupLabel", wrap=False))
        lay.addWidget(label(SIM_NOTE, "small"))
        if latest_sim:
            res = latest_sim.get("result") or {}
            checks = res.get("checks") or []
            ok_flag = bool(latest_sim.get("ok"))
            lay.addWidget(row(Pill("Đạt" if ok_flag else "Chưa đạt", "ok" if ok_flag else "danger"),
                              label(when(latest_sim.get("created")), "small")))
            lines = []
            for chk in checks:
                mark = "✔" if chk.get("ok") else "✖"
                detail = f" — {chk.get('detail')}" if chk.get("detail") else ""
                lines.append(f"{mark} {chk.get('name') or chk.get('check') or ''}{detail}")
            if lines:
                lay.addWidget(self.mono("\n".join(lines), height=110))
        else:
            lay.addWidget(label("Chưa chạy kiểm thử cho bản nháp này.", "muted"))

        # Diff so với bản đang dùng
        diff_text = str(cnd.get("diff") or "").strip()
        diff_box = self.mono(diff_text or "(Không có thay đổi so với bản đang dùng.)", height=140)
        lay.addWidget(self.collapsible("So sánh thay đổi (Diff với bản live)", diff_box, opened=bool(diff_text)))
        lay.addWidget(diff_box)

    # ------------------------------------------------------------------ 3. Cài đặt & đồng bộ
    def load_installer(self):
        d = {"env": self.c("env"), "conflicts": self.c("conflicts"), "verify": None, "models": self.c("models")}
        try:
            d["verify"] = self.c("verify", {"workflow": self.ui["workflow"]}).get("verify") or []
        except Exception as error:  # noqa: BLE001 — không có quyền / chưa có workflow: bảng đồng bộ báo lý do
            d["verify_error"] = str(error)
        return d

    def _model_row(self, key, info):
        """Chọn model khi tool gọi CLI này (viết kịch bản, tách sườn, workflow…). Trống = model mặc định của CLI."""
        box = QComboBox()
        box.setEditable(True)
        box.setInsertPolicy(QComboBox.NoInsert)
        box.addItem("Mặc định của CLI", "")
        for name in (info.get("presets") or {}).get(key) or []:
            box.addItem(name, name)
        current = ((info.get("models") or {}).get(key) or "")
        i = box.findData(current)
        if i < 0:
            box.addItem(current, current)
            i = box.count() - 1
        box.setCurrentIndex(i)
        box.setToolTip("Chọn sẵn hoặc gõ tên model (vd opus, sonnet, hoặc mã model đầy đủ).")
        name = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}.get(key, key)

        def value():
            text = box.currentText().strip()
            return "" if text == "Mặc định của CLI" else text

        save = self.pbtn("Lưu model", "install_engine", lambda _=False: self.run(
            lambda: self.c("models-save", {key: value()}), f"Đã lưu model cho {name}. Lần chạy sau dùng model này."))
        save.setProperty("small", True)
        if not self.can("install_engine"):
            box.setEnabled(False)
        widgets = [label(f"Model {name}", "fieldLabel", wrap=False), box, save]
        if info.get("env"):
            widgets.append(label("Đang dùng HANAMEDIA_MODEL của máy", "small", wrap=False))
        return row(*widgets)

    def build_installer(self, d):
        w, lay = self.page()
        checks = d["env"].get("checks") or []
        engines = [c for c in checks if c.get("key") in ("claude", "codex", "gemini")]
        conflicts = d["conflicts"].get("conflicts") or []
        verify = d.get("verify") or []
        synced = {v.get("skill") for v in verify} - {v.get("skill") for v in verify if not v.get("ok")}
        ready = sum(1 for c in engines if c.get("ok") and c.get("login") is not False)
        lay.addWidget(stat_row(StatCard("terminal", "Engine sẵn sàng", f"{ready}/{len(engines) or 3}"),
                               StatCard("box", "Kỹ năng đồng bộ", str(len(synced))),
                               StatCard("shield", "Xung đột", str(len(conflicts)))))

        top = QHBoxLayout()
        top.setSpacing(14)
        # ---- cài đặt engine ----
        box, bl = section("Cài đặt Engine")
        refresh = lambda _=False: self.run(lambda: self.c("env", {"refresh": True}), "Đã kiểm tra lại (gồm đăng nhập).",
                                           lambda _r: self.render())
        for c in engines:
            if c.get("ok"):
                sub = "Tìm thấy CLI · " + ("Đã đăng nhập" if c.get("login") else "Chưa đăng nhập" if c.get("login") is False else "chưa rõ đăng nhập")
                pill = ("Sẵn sàng", "ok") if c.get("login") is not False else ("Cần đăng nhập", "warn")
            else:
                sub, pill = "Chưa tìm thấy CLI trên máy", ("Chưa cài", "danger")
            version = str(c.get("version") or "").splitlines()[0] if c.get("version") else ""
            tile = self._tile("terminal", c.get("name") or c.get("key"), sub, pill)
            tile.setToolTip(" · ".join(x for x in (version, str(c.get("note") or "")) if x))
            bl.addWidget(tile)
            check = button("Kiểm tra", icon="refresh", slot=refresh)
            check.setProperty("small", True)
            items = [check]
            if c.get("ok"):
                b = self.pbtn("Đăng nhập", "install_engine", lambda _=False, k=c["key"]: self.run(
                    lambda: self.c("login", {"engine": k}), lambda r: r.get("note") or "Đã mở cửa sổ đăng nhập."))
                set_icon(b, "link", "text")
                b.setText("  Đăng nhập")
            elif c.get("install"):
                b = self.pbtn("Cài", "install_engine", lambda _=False, wh=c["install"]: self.install_tool(wh))
                set_icon(b, "download", "text")
                b.setText("  Cài")
            else:
                b = None
            if b:
                b.setProperty("small", True)
                items.append(b)
            bl.addWidget(row(*items))
            if c.get("ok") and c["key"] in ("claude", "codex", "gemini"):
                bl.addWidget(self._model_row(c["key"], d.get("models") or {}))
        # công cụ nền (Python, FFmpeg…) chỉ hiện khi còn thiếu — đủ rồi thì xem ở Tổng quan Engine
        for c in checks:
            if c.get("key") in ("claude", "codex", "gemini") or c.get("ok"):
                continue
            bl.addWidget(self._tile("monitor", f"{c.get('name')}" + (" · bắt buộc" if c.get("required") else ""),
                                    str(c.get("note") or "Chưa có trên máy"), ("Chưa có", "danger" if c.get("required") else "muted")))
            if c.get("install"):
                b = self.pbtn("  Cài", "install_engine", lambda _=False, wh=c["install"]: self.install_tool(wh))
                set_icon(b, "download", "text")
                b.setProperty("small", True)
                bl.addWidget(row(b))
        hint = label("Đăng nhập mở cửa sổ chính thức của Claude Code / Codex / Gemini CLI; tool không đọc, không lưu mật khẩu hay mã xác minh.", "small")
        bl.addWidget(hint)
        bl.addStretch(1)
        top.addWidget(box, 1)

        # ---- nhập kỹ năng ----
        box, bl = section("Nhập kỹ năng")
        drop = DropZone()
        bl.addWidget(drop)
        imp_wf = self.wf_combo(self.ui["workflow"])
        imp_wf.currentIndexChanged.connect(lambda _i: self.ui.__setitem__("workflow", imp_wf.currentData()))
        cap = label("Workflow", "fieldLabel", wrap=False)
        bl.addWidget(cap)
        bl.addWidget(imp_wf)
        imp_result = label("", "small")

        def do_import():
            if not drop.path:
                self.toast("Chọn thư mục hoặc file ZIP kỹ năng trước.", True)
                return
            self.run(lambda: self.c("import", {"workflow": imp_wf.currentData(), "source": drop.path}), None,
                     lambda r: imp_result.setText(f"Đã nhập {len(r.get('imported') or [])} kỹ năng vào khu chờ: "
                                                  f"{', '.join(i.get('name') for i in r.get('imported') or []) or '—'}"
                                                  + "".join(f"\n{x.get('name')}: {'; '.join(x.get('errors') or [])}" for x in r.get("errors") or [])))
        imp = self.pbtn("  Nhập vào staging", "import_skill", do_import, primary=True)
        set_icon(imp, "upload", "accent_text")
        imp.setToolTip("Kỹ năng nhập vào thành bản nháp (không đè bản đang dùng). Phải kiểm thử → duyệt → phát hành mới được dùng.")
        bl.addWidget(imp)
        bl.addWidget(imp_result)
        bl.addStretch(1)
        top.addWidget(box, 1)
        lay.addLayout(top)

        # ---- đồng bộ được bảo vệ ----
        box, bl = section("Đồng bộ được bảo vệ")
        names = {
            "claude": ("Claude Code", ".claude/skills"),
            "agents": ("Codex / Gemini (chuẩn mở)", ".agents/skills"),
            "gemini": ("Gemini CLI", ".gemini/skills"),
            "codex": ("Codex global", "~/.codex/skills"),
        }
        t = table(["ĐÍCH ĐỒNG BỘ", "PHIÊN BẢN", "TRẠNG THÁI", "XÁC MINH"], stretch_col=1)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        style_rows = []
        for key, (name, folder) in names.items():
            items = [v for v in verify if v.get("target") == key]
            bad = [v for v in items if not v.get("ok")]
            if d.get("verify_error"):
                state, check = Pill("Không xác minh được", "muted"), "—"
            elif not items:
                state, check = Pill("Chưa có kỹ năng", "muted"), "—"
            elif bad:
                state = Pill("Cần đồng bộ" if any("chưa có bản sao" in (v.get("problems") or []) for v in bad) else "Lệch", "warn")
                check = f"✕ {len(bad)}/{len(items)} lệch"
            else:
                state, check = Pill("Đã đồng bộ", "ok"), "✓ SHA khớp"
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(8, 0, 8, 0)
            hl.addWidget(state)
            hl.addStretch(1)
            style_rows.append([name, folder, holder, check])
        fill(t, style_rows)
        t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for r in range(t.rowCount()):
            t.setRowHeight(r, 40)
        t.setFixedHeight(t.horizontalHeader().height() + 40 * t.rowCount() + 4)
        bl.addWidget(t)
        if d.get("verify_error"):
            bl.addWidget(label(d["verify_error"], "small"))
        foot = QHBoxLayout()
        warn = note("Nếu file thay đổi ngoài app, yêu cầu xử lý xung đột trước khi ghi đè.", "muted", "alert")
        warn.text.setWordWrap(False)
        foot.addWidget(warn)
        foot.addStretch(1)

        def do_sync():
            self.run(lambda: self.c("sync", {"workflow": self.ui["workflow"]}), lambda r: f"Đồng bộ: {sync_count(r)}.",
                     lambda _r: self.render())
        sync_btn = self.pbtn("  Đồng bộ ngay", "sync", do_sync, primary=True)
        set_icon(sync_btn, "refresh", "accent_text")
        sync_btn.setToolTip("Chép kỹ năng của workflow đang chọn tới .claude/skills, .agents/skills, .gemini/skills và ~/.codex/skills, rồi xác minh. "
                            "Bản người dùng đã sửa tay không bị ghi đè.")
        foot.addWidget(sync_btn, 0, Qt.AlignVCenter)
        bl.addLayout(foot)
        lay.addWidget(box)

        pinned = d["conflicts"].get("pinned") or []
        if conflicts or pinned:
            box, bl = section(f"Xung đột đồng bộ ({len(conflicts)})")
            for cf in conflicts:
                p = cf.get("path")
                bl.addWidget(label(f"{cf.get('workflow')}/{cf.get('skill')} → {cf.get('target')}\n{p} · bản ở đây đã bị sửa tay {when(cf.get('at'))}"))
                bl.addWidget(row(self.pbtn("Giữ bản sửa tay", "resolve_conflict", lambda _=False, p=p: self._resolve(p, "keep_mine")),
                                 self.pbtn("Dùng bản nguồn (có sao lưu)", "resolve_conflict", lambda _=False, p=p: self._resolve(p, "use_source")),
                                 self.pbtn("Đưa bản sửa tay thành bản nháp", "edit_draft", lambda _=False, p=p: self.run(
                                     lambda: self.c("candidate-adopt", {"path": p}), "Đã tạo bản nháp từ bản sửa tay.",
                                     lambda r: self._pick_candidate(r.get("id"))))))
            if pinned:
                bl.addWidget(label("Đang ghim (giữ bản sửa tay)", "h3"))
                for cf in pinned:
                    bl.addWidget(row(label(f"{cf.get('workflow') or ''}/{cf.get('skill') or ''} → {cf.get('path')}"), None,
                                     self.pbtn("Bỏ ghim", "resolve_conflict", lambda _=False, p=cf.get("path"): self._resolve(p, "unpin")),
                                     stretch_end=False))
            lay.addWidget(box)
        lay.addStretch(1)
        return w

    def _resolve(self, path, action):
        if action == "use_source" and not confirm(self, "Thay bản sửa tay bằng bản nguồn? Bản sửa tay được sao lưu trước."):
            return
        self.run(lambda: self.c("resolve", {"path": path, "action": action}),
                 lambda r: f"Đã dùng bản nguồn. Sao lưu: {r['backup']}" if r.get("backup") else "Đã cập nhật.", lambda _r: self.render())

    @staticmethod
    def sync_report(r):
        out = html_table(["Kỹ năng", "Đích", "Kết quả"], [[esc(x.get("skill")), esc(x.get("target")),
                                                           esc(x.get("status")) + (" · " + esc(x["error"]) if x.get("error") else "")]
                                                          for x in r.get("report") or []])
        if r.get("verify"):
            out += "<h3>Xác minh (so tệp)</h3>" + html_table(["Kỹ năng", "Đích", "Kết quả"], [
                [esc(v.get("skill")), esc(v.get("target")),
                 ("<b>khớp</b>" + (" <small>(đang ghim)</small>" if v.get("pinned") else "")) if v.get("ok")
                 else f"<b>{esc('; '.join(v.get('problems') or []) or 'lệch')}</b>"] for v in r["verify"]])
        return out

    # ------------------------------------------------------------------ 4. Phân công agent
    def load_agents(self):
        return self.c("agents", {"workflow": self.ui["workflow"]})

    def build_agents(self, d):
        w, lay = self.page()
        wf = self.wf_combo(self.ui["workflow"], short=True)
        wf.currentIndexChanged.connect(lambda _i: (self.ui.__setitem__("workflow", wf.currentData()), self.render()))
        agents = d.get("agents") or []
        ids = [a.get("id") for a in agents]
        skills_all = d.get("skills") or []
        assigned = sum(1 for a in agents if a.get("enabled") and a.get("skills"))
        lay.addWidget(row(field("Workflow", wf), None, self.holder(Pill(f"{assigned} phân công", "accent")), stretch_end=False))
        fields, cards = {}, []
        for a in agents:
            box, bl = card()
            box.setObjectName("section")
            head = QHBoxLayout()
            head.setSpacing(12)
            ic = QLabel()
            ic.setObjectName("statIcon")
            ic.setFixedSize(40, 40)
            ic.setAlignment(Qt.AlignCenter)
            ic.setPixmap(icons.pixmap("sparkles", colors()["accent_fg"], 20))
            head.addWidget(ic, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(label(str(a.get("name") or a.get("id")), "h2", wrap=False))
            role_txt = AGENT_ROLE.get(a.get("category"), a.get("category") or "")
            sub = label(role_txt + (f" · ô cũ: {a['slot']}" if a.get("slot") else ""), "muted", wrap=False)
            sub.setToolTip(str(a.get("done") or ""))
            col.addWidget(sub)
            head.addLayout(col, 1)
            on = bool(a.get("enabled"))
            head.addWidget(Pill("Đã gán" if on and a.get("skills") else ("Đang tắt" if not on else "Chưa gán"),
                                "ok" if on and a.get("skills") else "muted"), 0, Qt.AlignTop)
            bl.addLayout(head)
            main = QComboBox()
            main.addItem("— Chưa chọn —", "")
            for s in skills_all:
                main.addItem(s, s)
            cur = (a.get("skills") or [""])[0]
            if cur and main.findData(cur) < 0:
                main.addItem(cur, cur)
            main.setCurrentIndex(max(0, main.findData(cur)))
            bl.addWidget(field("Kỹ năng chính", main))
            more = QWidget()
            ml = QVBoxLayout(more)
            ml.setContentsMargins(0, 4, 0, 0)
            ml.setSpacing(8)
            en = Switch(checked=on)
            eng = QComboBox()
            for e, t in (("auto", "Tự động"), ("claude", "Claude Code"), ("codex", "Codex"), ("gemini", "Gemini CLI")):
                eng.addItem(t, e)
            eng.setCurrentIndex(max(0, eng.findData(a.get("engine"))))
            order = QSpinBox()
            order.setRange(0, 99)
            order.setValue(int(a.get("order") or 0))
            extra = QListWidget()
            extra.setSelectionMode(QAbstractItemView.MultiSelection)
            for s in skills_all:
                it = QListWidgetItem(s)
                extra.addItem(it)
                it.setSelected(s in (a.get("skills") or [])[1:])
            extra.setFixedHeight(84)
            dep = QListWidget()
            dep.setSelectionMode(QAbstractItemView.MultiSelection)
            for i in ids:
                if i != a.get("id"):
                    it = QListWidgetItem(i)
                    dep.addItem(it)
                    it.setSelected(i in (a.get("depends") or []))
            dep.setFixedHeight(84)
            ml.addWidget(switch_row("Bật agent", en))
            ml.addWidget(row(field("Engine", eng), field("Thứ tự", order), stretch_end=False))
            ml.addWidget(field("Kỹ năng phụ (chạy sau kỹ năng chính)", extra))
            ml.addWidget(field("Chạy sau agent", dep))
            bl.addWidget(self.collapsible("Tùy chọn khác", more))
            bl.addWidget(more)
            fields[a.get("id")] = (en, main, extra, eng, dep, order)
            cards.append(box)
        lay.addWidget(self.grid2(*cards))
        if d.get("plan"):
            lay.addWidget(label("Thứ tự chạy: " + " → ".join(d.get("plan") or []), "small"))
        lay.addWidget(label("Map Agent tới skill được lưu trong cấu hình workflow. Agent Rendering chỉ xếp hàng video, người dùng tự bấm gửi.", "small"))

        def save():
            out = {}
            for aid, (en, main, extra, eng, dep, order) in fields.items():
                first = main.currentData()
                rest = [extra.item(i).text() for i in range(extra.count()) if extra.item(i).isSelected() and extra.item(i).text() != first]
                out[aid] = {"enabled": en.isChecked(), "skills": ([first] if first else []) + rest, "engine": eng.currentData(),
                            "depends": [dep.item(i).text() for i in range(dep.count()) if dep.item(i).isSelected()], "order": order.value()}
            self.run(lambda: self.c("agents-save", {"workflow": self.ui["workflow"], "agents": out}),
                     "Đã lưu phân công (4 ô cũ đã ghi lại vào workflow).", lambda _r: self.render())
        save_btn = self.pbtn("  Lưu phân công", "assign_agents", save, primary=True)
        set_icon(save_btn, "check", "accent_text")
        self.set_actions(save_btn)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------ 5. Workflow builder
    def load_board(self):
        d = self.c("board", {"project": self.ui["project"]})
        projects = d.get("projects") or []
        if projects and not any(p.get("project") == self.ui["project"] for p in projects):
            self.ui["project"] = projects[0].get("project")
            d = self.c("board", {"project": self.ui["project"]})
        return d

    BOARD_COLS = (("Sẵn sàng", ("Pending", "Ready"), "warn"), ("Đang chạy", ("Running",), "accent"),
                  ("Chờ duyệt", ("Reviewing", "Approved"), "info"), ("Hoàn thành", ("Completed",), "ok"))

    def build_board(self, d):
        w, lay = self.page()
        projects = d.get("projects") or []
        proj = QComboBox()
        for p in projects:
            proj.addItem(str(p.get("project")), p.get("project"))
        if not projects:
            proj.addItem("Chưa có dự án", "")
        proj.setCurrentIndex(max(0, proj.findData(self.ui["project"])))
        proj.currentIndexChanged.connect(lambda _i: (self.ui.__setitem__("project", proj.currentData()), self.render()))
        cur = next((p for p in projects if p.get("project") == self.ui["project"]), {})
        wf_name = next((x.get("name") for x in (self.info or {}).get("workflows") or [] if x.get("slug") == cur.get("workflow")),
                       cur.get("workflow") or "—")
        wf = QComboBox()
        wf.addItem(str(wf_name))
        wf.setEnabled(False)
        wf.setToolTip("Workflow của dự án được chọn lúc lập kế hoạch.")
        lay.addWidget(row(field("Dự án", proj), field("Workflow", wf), stretch_end=True))
        plan_btn = self.pbtn("  Lập kế hoạch", "manage_workflow", self._board_plan_dialog)
        set_icon(plan_btn, "plus", "text")
        ver_btn = button("Xác minh", icon="shield", slot=self._board_verify_pick)
        acts = [plan_btn, ver_btn]
        if self.ui["project"]:
            acts.append(self.pbtn("Hủy dự án", "manage_workflow", self._board_cancel, danger=True))
        self.set_actions(*acts)
        items = d.get("items") or []
        n = lambda states: sum(1 for i in items if i.get("state") in states)
        lay.addWidget(stat_row(StatCard("layers", "Tác vụ", str(len(items))), StatCard("zap", "Đang chạy", str(n(("Running",)))),
                               StatCard("file", "Chờ duyệt", str(n(("Reviewing", "Approved")))),
                               StatCard("check", "Hoàn thành", str(n(("Completed",))))))
        cols = list(self.BOARD_COLS)
        if n(("Failed", "Blocked", "Cancelled")):
            cols.append(("Lỗi / dừng", ("Failed", "Blocked", "Cancelled"), "danger"))
        board = QWidget()
        bl = QHBoxLayout(board)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(12)
        for title, states, kind in cols:
            colw, cl = section(None)
            colw.setMinimumHeight(520)
            mine = [i for i in items if i.get("state") in states]
            cl.addWidget(row(label(title, "h2", wrap=False), None, self._count_badge(len(mine), kind), stretch_end=False))
            for i in mine:
                cl.addWidget(self._board_card(i, kind))
            cl.addStretch(1)
            bl.addWidget(colw, 1)
        lay.addWidget(board, 1)
        if not projects:
            lay.addWidget(label("Chưa có dự án. Bấm «Lập kế hoạch» để tạo việc theo phân công agent.", "muted"))
        lay.addWidget(note("Chỉ thao tác hợp lệ theo trạng thái và quyền mới được backend cho phép. Việc tốn phí (tạo video) không bao giờ "
                           "tự thử lại.", "accent", "shield"))
        return w

    def _count_badge(self, n, kind):
        b = QLabel(str(n))
        b.setObjectName("navBadge")
        b.setFixedSize(22, 22)
        b.setAlignment(Qt.AlignCenter)
        return b

    def _board_card(self, i, kind):
        f = QFrame()
        f.setObjectName("sceneRow")
        fl = QVBoxLayout(f)
        fl.setContentsMargins(10, 8, 10, 8)
        fl.setSpacing(6)
        title = f"SCENE {i['scene_id']}" if i.get("scene_id") else f"#{i.get('id')}"
        menu_btn = QToolButton()
        menu_btn.setObjectName("topIcon")
        menu_btn.setIcon(icons.icon("more-h", colors()["muted"]))
        menu_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(menu_btn)
        for text, slot in self.board_actions(i):
            menu.addAction(text, slot)
        if not menu.actions():
            a = menu.addAction("Không có thao tác hợp lệ")
            a.setEnabled(False)
        menu_btn.setMenu(menu)
        fl.addWidget(row(label(title, "strong", wrap=False), None, menu_btn, stretch_end=False))
        sub = label(str(i.get("title") or i.get("step") or ""), "small", wrap=False)
        sub.setToolTip(str(i.get("note") or i.get("title") or ""))
        fl.addWidget(sub)
        pill = Pill(st(i.get("state")) + (" · TỐN PHÍ" if i.get("costly") else ""), kind)
        pill.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        fl.addWidget(pill)
        tl = QHBoxLayout()
        tl.setSpacing(6)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("clock", colors()["muted"], 13))
        tl.addWidget(ic)
        tl.addWidget(label("Cập nhật " + (time.strftime("%H:%M · %d/%m", time.localtime(float(i["updated"]))) if i.get("updated") else "gần đây"), "small", wrap=False), 1)
        fl.addLayout(tl)
        return f

    def board_actions(self, i):
        """[(chữ, slot)] — thao tác backend cho phép với việc này."""
        iid, out = int(i.get("id")), []
        if not self.can("manage_workflow"):
            return out
        if i.get("costly"):
            if i.get("state") == "Ready" or (i.get("state") == "Running" and not i.get("submitted")):
                out.append(("Đánh dấu đã gửi", lambda: self.run(lambda: self.c("board-submitted", {"id": iid}),
                                                                "Đã ghi nhận: bạn đã tự gửi tác vụ tạo video.", lambda _r: self.render())))
            if i.get("submitted") and i.get("state") not in ("Completed", "Cancelled", "Approved") and i.get("verified") != "ok":
                out.append(("Xác minh: có video", lambda: self._board_verify(iid, "ok")))
                out.append(("Xác minh: không có video", lambda: self._board_verify(iid, "failed")))
            if i.get("state") == "Failed":
                out.append(("Thử lại (tốn phí)", lambda: self._board_retry(iid, True)))
        elif i.get("state") == "Failed":
            out.append(("Thử lại", lambda: self._board_retry(iid, False)))
        for target in i.get("actions") or []:
            if target == "Ready" and i.get("state") == "Failed":
                continue
            if i.get("costly") and target == "Running":
                continue
            out.append(("→ " + st(target), lambda t=target: self._board_move(iid, t)))
        return out

    def _board_verify_pick(self):
        """Nút «Xác minh»: các việc tốn phí đã gửi nhưng chưa xác minh của dự án đang xem."""
        def got(d):
            todo = [i for i in d.get("items") or [] if i.get("costly") and i.get("submitted") and i.get("verified") != "ok"
                    and i.get("state") not in ("Completed", "Cancelled", "Approved")]
            if not todo:
                self.toast("Không có việc tạo video nào đang chờ xác minh.")
                return
            names = [f"#{i['id']} {i.get('scene_id') or ''} {i.get('title') or ''}" for i in todo]
            pick, ok = QInputDialog.getItem(self, "Xác minh", "Việc đã gửi (bạn đã kiểm tra trên nền tảng):", names, 0, False)
            if not ok:
                return
            item = todo[names.index(pick)]
            res, ok = QInputDialog.getItem(self, "Xác minh", "Kết quả:", ["Có video", "Không có video"], 0, False)
            if ok:
                self._board_verify(int(item["id"]), "ok" if res == "Có video" else "failed")
        if self.ui["project"]:
            run_async(lambda: self.c("board", {"project": self.ui["project"]}), got, lambda e: self.toast(e, True))

    def _board_plan_dialog(self):
        name, wf, scenes = line(placeholder="vd: Wildlife · Tập 03"), self.wf_combo(self.ui["workflow"]), textedit(height=120)

        def plan():
            project = name.text().strip()
            self.run(lambda: self.c("board-plan", {"project": project, "workflow": wf.currentData(), "scenes": scenes.toPlainText()}),
                     lambda r: f"Đã tạo {len(r.get('items') or [])} việc.", lambda _r: (self.ui.__setitem__("project", project), self.render()))
        self.form_dialog("Lập kế hoạch", [("Tên dự án", name), ("Workflow", wf), ("Scene ID (mỗi dòng một cảnh)", scenes)],
                         "Tạo kế hoạch theo phân công agent", plan,
                         "Pending → Ready → Running → Reviewing → Approved → Completed (+ Failed / Blocked / Cancelled).")

    def _board_move(self, iid, target):
        note_text = ""
        if target in ("Failed", "Blocked"):
            note_text, ok = QInputDialog.getText(self, "Ghi chú", "Ghi chú:")
            if not ok:
                return
        self.run(lambda: self.c("board-move", {"id": iid, "target": target, "note": note_text or ""}), None, lambda _r: self.render())

    def _board_verify(self, iid, result):
        note_text, ok = QInputDialog.getText(self, "Xác minh", "Ghi chú xác minh (bạn đã kiểm tra trên nền tảng):")
        if ok:
            self.run(lambda: self.c("board-verify", {"id": iid, "result": result, "note": note_text or ""}), None, lambda _r: self.render())

    def _board_retry(self, iid, costly):
        if costly and not confirm(self, "Việc này TỐN PHÍ. Bạn đã xác minh trên nền tảng là KHÔNG có video và đồng ý tạo lại (phát sinh chi phí mới)?"):
            return
        self.run(lambda: self.c("board-retry", {"id": iid, "confirm": costly}), "Đã đưa lại về Sẵn sàng.", lambda _r: self.render())

    def _board_cancel(self):
        if confirm(self, "Hủy mọi việc chưa xong của dự án này?"):
            self.run(lambda: self.c("board-cancel", {"project": self.ui["project"]}), "Đã hủy.", lambda _r: self.render())

    # ------------------------------------------------------------------ 8. Nhật ký
    def load_logs(self):
        d = {"logs": self.c("logs"), "task": None, "task_error": ""}
        tasks = d["logs"].get("tasks") or []
        if not self.ui["task"] and tasks:
            self.ui["task"] = tasks[0].get("id")
        if self.ui["task"]:
            try:
                d["task"] = self.c("task", {"id": self.ui["task"]})
            except Exception as error:  # noqa: BLE001
                d["task_error"] = str(error)
        return d

    TASK_KIND = {"Running": "accent", "Completed": "ok", "Failed": "danger", "Chat": "info", "Stopped": "muted"}

    def build_logs(self, d):
        w, lay = self.page()
        data = d["logs"]
        tasks = data.get("tasks") or []
        self.set_actions(button("Làm mới", icon="refresh", slot=lambda: self.render()))
        search = QLineEdit(self.ui.get("log_q", ""))
        search.setPlaceholderText("Tìm tác vụ hoặc tên workflow...")
        search.addAction(icons.icon("search", colors()["muted"]), QLineEdit.LeadingPosition)
        search.setFixedWidth(210)
        eng = QComboBox()
        eng.addItem("Tất cả engine", "")
        eng.addItem("Claude Code", "claude")
        eng.addItem("Codex", "codex")
        eng.addItem("Gemini CLI", "gemini")
        eng.setCurrentIndex(max(0, eng.findData(self.ui.get("log_eng", ""))))
        running = sum(1 for t in tasks if t.get("state") == "Running")
        lay.addWidget(row(search, eng, None, self.holder(Pill(f"● {running} tác vụ đang chạy", "accent" if running else "muted")),
                          stretch_end=False))
        box, bl = section("Tác vụ gần đây")
        holder = QVBoxLayout()
        bl.addLayout(holder)
        names = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}

        def refill():
            self.ui.update(log_q=search.text(), log_eng=eng.currentData() or "")
            while holder.count():
                it = holder.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            q, e = search.text().strip().lower(), eng.currentData()
            shown = [t for t in tasks if (not q or q in f"{t.get('label')} {t.get('id')} {t.get('project') or ''}".lower())
                     and (not e or t.get("engine") == e)]
            rows = [[str(t.get("id") or "")[:14], t.get("label") or "", names.get(t.get("engine"), t.get("engine") or "—"),
                     time.strftime("%H:%M", time.localtime(float(t.get("started") or 0))) if t.get("started") else "—",
                     Pill(st(t.get("state")), self.TASK_KIND.get(t.get("state"), "muted"))] for t in shown]
            if rows:
                sel = next((i for i, t in enumerate(shown) if t.get("id") == self.ui["task"]), None)
                holder.addWidget(self.dtable(["ID", "TÁC VỤ", "ENGINE", "BẮT ĐẦU", "TRẠNG THÁI"], rows, {0: 150, 2: 200, 3: 150, 4: 150},
                                             stretch=1, max_rows=8, selected=sel,
                                             select=lambda r: (self.ui.__setitem__("task", shown[r].get("id")), self.render(quiet=True))))
            else:
                holder.addWidget(label("Chưa có tác vụ." if not tasks else "Không có tác vụ khớp bộ lọc.", "muted"))
        search.textChanged.connect(lambda _t: refill())
        eng.currentIndexChanged.connect(lambda _i: refill())
        refill()
        runs = data.get("runs") or []
        if runs:
            bl.addWidget(label("Lần chạy workflow: " + " · ".join(
                f"{r.get('workflow')} {r.get('file') or ('đang chạy' if r.get('running') else '')}" for r in runs[:4]), "small"))
        lay.addWidget(box)
        t = d["task"]
        logbox, ll = section(f"Nhật ký · {t.get('id')}" if t else "Nhật ký")
        if d["task_error"]:
            ll.addWidget(label(d["task_error"], "error"))
        elif t:
            pills = [Pill(names.get(t.get("engine"), t.get("engine") or "—"), "accent"),
                     Pill("● " + st(t.get("state")), self.TASK_KIND.get(t.get("state"), "muted"))]
            if t.get("chat"):
                pills.append(Pill("Cửa sổ trò chuyện", "info"))
            acts = [button("Sao chép", icon="copy", slot=lambda: (QApplication.clipboard().setText(t.get("log") or ""),
                                                                self.toast("Đã sao chép nhật ký (đã che thông tin xác thực).")))]
            if t.get("state") == "Running":
                acts.append(self.pbtn("Dừng tác vụ", "run_workflow", lambda: self.run(
                    lambda: self.c("task-stop", {"id": t.get("id")}), "Đã dừng.", lambda _r: self.render())))
                set_icon(acts[-1], "pause", "text")
            if t.get("project"):
                acts.append(self.pbtn("Lấy kết quả", "run_workflow", lambda: self._collect(t.get("project"))))
            if t.get("kind") == "review-revise" and t.get("chat") and t.get("file"):
                acts.append(self.pbtn("Áp dụng bản sửa", "edit_script", lambda: self.run(
                    lambda: self.c("review-apply-revise", {"file": t["file"], "note": t.get("note") or ""}),
                    lambda r: f"Đã áp dụng bản sửa → phiên bản {r.get('version')}. Cần duyệt lại.", lambda _r: self._to_review(t["file"]))))
            if t.get("kind") == "review-rewrite" and t.get("chat") and t.get("file"):
                acts.append(self.pbtn("Áp dụng cảnh viết lại", "edit_script", lambda: self.run(
                    lambda: self.c("review-apply-rewrite", {"file": t["file"], "scene": int(t.get("scene") or 0)}),
                    lambda r: f"Đã áp dụng cảnh {t.get('scene')} → phiên bản {r.get('version')}. Cần duyệt lại.",
                    lambda _r: self._to_review(t["file"]))))
            ll.addWidget(row(*pills, None, *acts, stretch_end=False))
            info = f"{t.get('label')} · bắt đầu {when(t.get('started'))}" + (f" · xong {when(t['finished'])}" if t.get("finished") else "") \
                + (f" · {t['error']}" if t.get("error") else "")
            ll.addWidget(label(info, "error" if t.get("error") else "small"))
            chk = t.get("check")
            if chk:
                ll.addWidget(note("Kiểm tra theo sườn: " + esc("đủ hồi" if chk.get("ok") else "; ".join(chk.get("errors") or []))
                                  + esc(" · " + "; ".join(chk["warnings"]) if chk.get("warnings") else ""),
                                  "ok" if chk.get("ok") else "danger", "check" if chk.get("ok") else "alert"))
            view = self.mono(t.get("log") or "", 250)
            ll.addWidget(view)
            follow = QCheckBox("Tự cuộn khi đang ở cuối")
            follow.setChecked(self.ui.get("log_follow", True))
            follow.toggled.connect(lambda on: self.ui.__setitem__("log_follow", on))
            ll.addWidget(follow)
            if follow.isChecked():
                QTimer.singleShot(0, lambda: view.verticalScrollBar().setValue(view.verticalScrollBar().maximum()))
        else:
            ll.addWidget(label("Chọn một tác vụ để xem nhật ký (thông tin xác thực đã được che).", "muted"))
        ll.addStretch(1)
        lay.addWidget(logbox, 1)
        return w

    def _to_review(self, file):
        """Kết quả Agent đã áp dụng: mở bước 04 Kiểm duyệt trong không gian Viết kịch bản (không giữ trong Skill Center)."""
        opener = getattr(self.window, "open_script_review", None)
        if opener:
            opener(file)
        else:
            self.render()

    def _collect(self, project):
        def after(r):
            if r.get("ready"):
                self._to_review(r.get("file"))
        self.run(lambda: self.c("outline-collect", {"project": project}),
                 lambda r: (f"Đã lấy kết quả: {'đủ hồi theo sườn' if (r.get('check') or {}).get('ok') else 'thiếu hồi — xem chi tiết'}. Mở Duyệt kịch bản."
                            if r.get("ready") else r.get("message") or ""), after)

    # ------------------------------------------------------------------ 9. Lịch sử phiên bản
    def load_versions(self):
        lib = self.c("library")
        if not self.ui["skill"]:
            self.ui["skill"] = ((lib.get("skills") or [{}])[0]).get("id") or ""
        d = {"lib": lib, "skill": None, "diff": None}
        if self.ui["skill"]:
            d["skill"] = self.c("skill", {"id": self.ui["skill"]})
            vers = d["skill"].get("versions") or []
            cur = (d["skill"].get("manifest") or {}).get("version")
            vid = self.ui.get("version_id")
            if not any(v.get("id") == vid for v in vers):
                vid = next((v.get("id") for v in vers if v.get("version") != cur), None)
                self.ui["version_id"] = vid
            if vid:
                try:
                    d["diff"] = self.c("version-diff", {"id": self.ui["skill"], "version_id": int(vid)})
                except Exception as error:  # noqa: BLE001
                    d["diff"] = {"error": str(error)}
        return d

    def build_versions(self, d):
        w, lay = self.page()
        sel = QComboBox()
        for s in d["lib"].get("skills") or []:
            sel.addItem(str(s.get("name") or s.get("id")), s.get("id"))
            sel.setItemData(sel.count() - 1, s.get("id"), Qt.ToolTipRole)
        sel.setCurrentIndex(max(0, sel.findData(self.ui["skill"])))
        sel.currentIndexChanged.connect(lambda _i: (self.ui.update(skill=sel.currentData(), version_id=None), self.render()))
        lay.addWidget(field("Kỹ năng", sel))
        sk = d["skill"]
        vid = self.ui.get("version_id")
        back = self.pbtn("Quay lại phiên bản", "rollback", lambda: self._rollback(vid), enabled=bool(vid))
        set_icon(back, "refresh", "text")
        self.set_actions(back)
        if not sk:
            lay.addWidget(label("Chưa có kỹ năng.", "muted"))
            lay.addStretch(1)
            return w
        m = sk.get("manifest") or {}
        cur = m.get("version")
        vers = sk.get("versions") or []
        box, bl = section("Phiên bản đã lưu")
        rows = []
        for v in vers:
            live = v.get("version") == cur
            rows.append([f"v{v.get('version')}", v.get("note") or "—", time.strftime("%d/%m/%Y", time.localtime(float(v.get("created") or 0))),
                         Pill(m.get("state") if live else "Đã lưu", STATE_KIND.get(m.get("state"), "ok") if live else "muted")])
        idx = next((i for i, v in enumerate(vers) if v.get("id") == vid), None)
        bl.addWidget(self.dtable(["VERSION", "GHI CHÚ THAY ĐỔI", "NGÀY", "TRẠNG THÁI"], rows, {0: 190, 2: 230, 3: 200}, stretch=1,
                                 max_rows=6, selected=idx,
                                 select=lambda r: (self.ui.__setitem__("version_id", vers[r].get("id")), self.render(quiet=True))))
        lay.addWidget(box)
        df = d.get("diff") or {}
        before_lines, after_lines = [], []
        for ln in str(df.get("diff") or "").splitlines():
            if ln.startswith(("---", "+++", "@@")):
                if ln.startswith("@@"):
                    before_lines.append(("", "…"))
                    after_lines.append(("", "…"))
                continue
            if ln.startswith("-"):
                before_lines.append(("-", ln))
            elif ln.startswith("+"):
                after_lines.append(("+", ln))
            else:
                before_lines.append(("", ln))
                after_lines.append(("", ln))
        old_v = next((v.get("version") for v in vers if v.get("id") == vid), None)

        def panel(title, lines, empty):
            p, pl = section(title)
            view = QTextEdit()
            view.setObjectName("log")
            view.setReadOnly(True)
            view.setMinimumHeight(220)
            c = colors()
            html_lines = []
            for kind, text in lines:
                color = c["danger"] if kind == "-" else c["success"] if kind == "+" else c["text"]
                html_lines.append(f"<span style='color:{color}'>{esc(text) or '&nbsp;'}</span>")
            view.setHtml("<pre style='margin:0'>" + "<br>".join(html_lines) + "</pre>" if lines else f"<p>{esc(empty)}</p>")
            pl.addWidget(view)
            return p
        if df.get("error"):
            lay.addWidget(note(esc(df["error"]), "danger", "alert"))
        elif old_v:
            same = not df.get("diff")
            lay.addWidget(self.hbox((panel(f"v{old_v} · Trước", before_lines, "Giống bản hiện tại." if same else ""), 1),
                                    (panel(f"v{cur} · Hiện tại", after_lines, "Không khác." if same else ""), 1)))
        else:
            lay.addWidget(label("Chỉ có một phiên bản — chưa có gì để so sánh.", "muted"))
        lay.addWidget(note("Rollback chỉ được thực hiện khi người dùng có quyền và đã xác nhận; lưu lịch sử phiên bản. "
                           "Khôi phục tạo phiên bản mới (tăng số cuối) và đồng bộ lại.", "accent", "shield"))
        lay.addStretch(1)
        return w

    def _rollback(self, version_id):
        if version_id and confirm(self, "Khôi phục phiên bản này? Bản hiện tại được chụp lại trước."):
            self.run(lambda: self.c("rollback", {"id": self.ui["skill"], "version_id": int(version_id)}),
                     lambda r: f"Đã khôi phục → v{(r.get('manifest') or {}).get('version')}. Đồng bộ: {sync_count(r.get('sync'))}.",
                     lambda _r: (self.ui.__setitem__("version_id", None), self.render()))

    # ------------------------------------------------------------------ 10. Kiểm thử
    def load_testing(self):
        return {"tests": self.c("tests"), "lib": self.c("library")}

    def build_testing(self, d):
        w, lay = self.page()
        lib = d["lib"]
        skills = lib.get("skills") or []
        if not self.ui.get("test_skill") and skills:
            pend = [c.get("skill_id") for c in lib.get("candidates") or [] if c.get("state") in ("Draft", "Testing")]
            self.ui["test_skill"] = pend[0] if pend else skills[0].get("id")
        sid = self.ui.get("test_skill")
        pick = QComboBox()
        for s in skills:
            pick.addItem(str(s.get("name")), s.get("id"))
        pick.setCurrentIndex(max(0, pick.findData(sid)))
        pick.currentIndexChanged.connect(lambda _i: (self.ui.__setitem__("test_skill", pick.currentData()), self.render(quiet=True)))
        open_c = [c for c in lib.get("candidates") or [] if c.get("skill_id") == sid and c.get("state") in ("Draft", "Testing")]
        target = open_c[0] if open_c else None
        run_btn = self.pbtn("  Chạy kiểm thử", "test_skill", lambda: self._test(target["id"]), primary=True, enabled=bool(target))
        set_icon(run_btn, "play", "accent_text")
        if not target:
            run_btn.setToolTip("Kỹ năng này không có bản nháp Draft / Testing để kiểm thử. Tạo bản nháp ở Thư viện Skill.")
        self.set_actions(field("Skill", pick), run_btn)
        lay.addWidget(note("<b>Kiểm thử tĩnh / giả lập.</b> Kết quả này không phải lần chạy thật của Claude Code, Codex hay nền tảng tạo video.",
                           "accent", "help"))
        tests = [x for x in d["tests"].get("tests") or [] if x.get("skill_id") == sid]
        last = tests[0] if tests else None
        checks = (last.get("result") or {}).get("checks") or [] if last else []
        ok_n = sum(1 for k in checks if k.get("ok"))
        lay.addWidget(stat_row(StatCard("shield", "Tổng kiểm tra", str(len(checks))), StatCard("check", "Đạt", str(ok_n)),
                               StatCard("alert", "Cần sửa", str(len(checks) - ok_n))))
        title = "Kết quả kiểm thử"
        if last:
            title += f" · {'engine thật' if last.get('kind') == 'engine' else 'giả lập'} · {when(last.get('created'))}"
        box, bl = section(title)
        if checks:
            desc = lambda k: k.get("detail") or {"Định dạng SKILL.md + skill.json": "Frontmatter, nội dung và skill.json hợp lệ",
                                                  "Không chứa thông tin xác thực": "Không có khóa / token trong kỹ năng",
                                                  "Chính sách nền tảng": "Không hướng dẫn vượt CAPTCHA / giới hạn"}.get(k.get("name"), "Theo test khai báo")
            rows = [[k.get("name"), desc(k), Pill("Passed" if k.get("ok") else "Failed", "ok" if k.get("ok") else "danger")] for k in checks]
            bl.addWidget(self.dtable(["KIỂM TRA", "MÔ TẢ", "KẾT QUẢ"], rows, {0: 330, 2: 140}, stretch=1))
        else:
            bl.addWidget(label("Kỹ năng này chưa có lần kiểm thử nào." + ("" if target else " Tạo bản nháp ở Thư viện Skill để kiểm thử."), "muted"))
        lay.addWidget(box)
        fails = [k for k in checks if not k.get("ok")]
        if fails:
            eb, el = section("Chi tiết lỗi")
            for k in fails:
                el.addWidget(note(esc(f"{k.get('name')}: {k.get('detail') or 'không đạt'}"), "danger", "alert"))
            el.addWidget(self.mono("\n".join(f"CHECK: {k.get('name')}\nActual: {k.get('detail') or 'failed'}" for k in fails), 90))
            cid = last.get("candidate_id") if last else None
            fix = self.pbtn("  Mở bản nháp để sửa", "edit_draft", lambda: self._pick_candidate(cid, "library"), primary=True, enabled=bool(cid))
            set_icon(fix, "pen", "accent_text")
            el.addWidget(fix)
            lay.addWidget(eb)
        lay.addStretch(1)
        return w

    def _test(self, cid):
        self.run(lambda: self.c("candidate-test", {"id": cid}),
                 lambda r: "Kiểm thử giả lập: ĐẠT." if ((r.get("tests") or [{}])[0]).get("ok") else "Kiểm thử giả lập: KHÔNG ĐẠT — xem chi tiết.",
                 lambda _r: self.render())

    # ------------------------------------------------------------------ 11. Trung tâm lỗi
    def load_errors(self):
        return {"errors": self.c("errors"), "lib": self.c("library")}

    def build_errors(self, d):
        w, lay = self.page()
        data, causes = d["errors"], (self.info or {}).get("causes") or {}
        cstate = {c.get("id"): c.get("state") for c in d["lib"].get("candidates") or []}
        reports = data.get("reports") or []
        rows, open_n, fixing, solved = [], 0, 0, 0
        for r in reports:
            s = cstate.get(r.get("candidate"))
            if s == "Published":
                pill, solved = Pill("Đã xong", "ok"), solved + 1
            elif s == "Rejected":
                pill, solved = Pill("Đã loại", "muted"), solved + 1
            elif s in ("Testing", "Approved") or (s == "Draft" and r.get("rule")):
                pill, fixing = Pill("Đang sửa", "accent"), fixing + 1
            else:
                pill, open_n = Pill("Cần xử lý", "warn"), open_n + 1
            code = "ERR-" + str(r.get("id") or "")[-5:]
            rows.append(([code, r.get("scene_id") and f"SCENE {r['scene_id']}" or (r.get("video") or "—"),
                          r.get("description") or dict(cause_items(causes)).get(r.get("cause"), ""), r.get("skill_id") or "", pill],
                         ("candidate", r.get("candidate"))))
        for i in data.get("failed_items") or []:
            open_n += 1
            rows.append(([f"#{i.get('id')}", i.get("scene_id") and f"SCENE {i['scene_id']}" or str(i.get("project") or ""),
                          (i.get("title") or "") + (" · TỐN PHÍ" if i.get("costly") else "") + (f" · {i['note']}" if i.get("note") else ""),
                          i.get("step") or "", Pill("Lỗi" if i.get("state") == "Failed" else st(i.get("state")), "danger")], ("board", i.get("project"))))
        for t in data.get("failed_tasks") or []:
            open_n += 1
            rows.append(([str(t.get("id") or "")[:14], "TASK", f"{t.get('label')} {t.get('error') or ''}", t.get("engine") or "",
                          Pill("Lỗi", "danger")], ("task", t.get("id"))))
        for s in data.get("skill_errors") or []:
            open_n += 1
            rows.append(([s.get("id"), "manifest", "; ".join(s.get("errors") or []), s.get("name") or "", Pill("Lỗi", "danger")], ("skill", s.get("id"))))
        for c in data.get("conflicts") or []:
            open_n += 1
            rows.append((["SYNC", c.get("target") or "", f"Xung đột đồng bộ {c.get('workflow')}/{c.get('skill')}", "Đồng bộ",
                          Pill("Cần xử lý", "warn")], ("installer", None)))
        for r in data.get("requests") or []:
            rows.append((["VIDEO", r.get("workflow") or "", str(r.get("text") or "")[:200], "Yêu cầu", Pill("Ghi nhận", "muted")], (None, None)))
        lay.addWidget(stat_row(StatCard("alert", "Lỗi chưa xử lý", str(open_n)), StatCard("pen", "Đang sửa", str(fixing)),
                               StatCard("check", "Đã giải quyết", str(solved))))
        box, bl = section("Danh sách sự cố")

        def open_row(r):
            kind, ref = rows[r][1]
            if kind == "candidate" and ref:
                self._pick_candidate(ref, "library")
            elif kind == "board":
                self.ui["project"] = ref or ""
                self._tab_clicked("board")
            elif kind == "task":
                self.ui["task"] = ref
                self._tab_clicked("logs")
            elif kind == "skill":
                (self.ui.update(skill=ref, candidate=""), self._tab_clicked("library"))
            elif kind == "installer":
                self._tab_clicked("installer")
        if rows:
            t = self.dtable(["MÃ LỖI", "SCENE / TASK", "MÔ TẢ", "AGENT", "TRẠNG THÁI"], [x[0] for x in rows], {0: 150, 1: 170, 3: 210, 4: 150},
                            stretch=2, max_rows=8, select=open_row)
            t.setToolTip("Bấm một dòng để mở bản nháp / việc / tác vụ liên quan")
            bl.addWidget(t)
        else:
            bl.addWidget(label("Không có sự cố.", "muted"))
        lay.addWidget(box)

        form, fl = section("Báo lỗi / học từ video")
        skill, cause = QComboBox(), QComboBox()
        for s in d["lib"].get("skills") or []:
            skill.addItem(s.get("name") or s.get("id"), s.get("id"))
        for k, v in cause_items(causes):
            cause.addItem(v, k)
        scene, video, rule = line(placeholder="vd: 018"), line(), line(placeholder="Để trống nếu muốn nhờ AI viết")
        text = textedit(height=90, placeholder="Mô tả lỗi bạn thấy trong video")
        self.f["err_scene"] = scene
        fl.addWidget(field("Scene ID", scene))
        fl.addWidget(field("Skill cần xem xét", skill))
        fl.addWidget(field("Mô tả lỗi", text))
        adv = QWidget()
        al = QVBoxLayout(adv)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(8)
        al.addWidget(row(field("Nguyên nhân", cause), field("Video / dự án", video), stretch_end=False))
        al.addWidget(field("Luật rút ra", rule))
        fl.addWidget(self.collapsible("Nguyên nhân, video và luật rút ra", adv))
        fl.addWidget(adv)
        go = self.pbtn("  Tạo đề xuất sửa skill", "report_error", lambda: self.run(
            lambda: self.c("error-report", {"skill_id": skill.currentData(), "cause": cause.currentData(), "description": text.toPlainText(),
                                            "video": video.text(), "scene_id": scene.text(), "rule": rule.text()}),
            "Đã tạo bản nháp. Kiểm thử → duyệt → phát hành để áp dụng.", lambda _r: self.render()), primary=True)
        set_icon(go, "sparkles", "accent_text")
        fl.addWidget(go)
        pending = [r for r in reports if r.get("candidate") and cstate.get(r["candidate"]) in ("Draft", "Testing")]
        if pending:
            r = pending[0]
            eng = engine_combo()
            fl.addWidget(row(label(f"Nhờ AI viết luật cho {r.get('skill_id')}", "small", wrap=False), eng,
                             self.pbtn("Nhờ AI viết luật", "edit_draft", lambda _=False, i=r["candidate"], e=eng: self.run(
                                 lambda: self.c("learning-ai", {"id": i, "engine": e.currentData()}),
                                 "Agent đang viết luật vào bản nháp (chỉ sửa khu chờ). Theo dõi ở Nhật ký.")), stretch_end=False))
        fl.addStretch(1)
        steps, sl = section("Quy trình cải tiến")
        for n, (icon_name, t1, t2) in enumerate((("alert", "Báo lỗi", "Đã ghi nhận"), ("pen", "Tạo ứng viên", "Bản nháp, chưa phát hành"),
                                                  ("shield", "Kiểm thử & duyệt", "Cần xác minh"), ("check", "Phát hành", "Chỉ khi được duyệt")), 1):
            tile = self._tile(icon_name, t1, t2)
            tile.layout().addWidget(self._count_badge(n, "accent"))
            sl.addWidget(tile)
        sl.addStretch(1)
        lay.addWidget(self.hbox((form, 1), (steps, 1)))
        self.set_actions(self._new_report_btn())
        lay.addStretch(1)
        return w

    def _new_report_btn(self):
        b = self.pbtn("  Báo lỗi mới", "report_error", lambda: (self.area.ensureWidgetVisible(self.f["err_scene"]),
                                                               self.f["err_scene"].setFocus()), primary=True)
        set_icon(b, "plus", "accent_text")
        return b

    # ------------------------------------------------------------------ 12. Phân quyền
    def load_permissions(self):
        return self.c("permissions")

    def build_permissions(self, d):
        w, lay = self.page()
        roles = list((d.get("roles") or {}).keys())
        owner = self.can("manage_permissions")
        owner_only = d.get("owner_only") or []
        lay.addWidget(note("<b>Quyền được xác minh phía backend.</b> Giao diện chỉ trình bày trạng thái và khóa hành động không hợp lệ.",
                           "ok", "shield"))
        me, ml = section("Vai trò hiện tại")
        role_name = str((self.info or {}).get("role_name") or "")
        tile = self._tile("shield", role_name or "—", f"{len((self.info or {}).get('allowed') or [])} quyền trong Skill Center",
                          ("Đã xác minh", "ok"))
        ml.addWidget(tile)
        pol, pl = section("Chính sách duyệt")
        sw = Switch(checked=bool((self.info or {}).get("review_required")))
        sw.setEnabled(owner)
        sw.toggled.connect(lambda on: self.run(lambda: self.c("review-setting", {"required": bool(on)}),
                                               lambda r: "Đã bật: mọi kịch bản phải duyệt trước khi vào Studio." if r.get("review_required")
                                               else "Đã tắt: chỉ kịch bản đã mở bản duyệt mới phải duyệt.", lambda _r: self.load()))
        pl.addWidget(switch_row("Yêu cầu duyệt kịch bản trước khi vào Studio", sw))
        pl.addWidget(label("Thiết lập có hiệu lực theo quyền và workflow." + ("" if owner else " Chỉ Super Admin đổi được."), "small"))
        pl.addStretch(1)
        lay.addWidget(self.hbox((me, 1), (pol, 1)))
        box, bl = section("Ma trận phân quyền")
        matrix = {r: set((d.get("matrix") or {}).get(r) or []) for r in roles}
        cells = []
        t = table(["QUYỀN"] + [str(d["roles"][r]).upper() for r in roles], stretch_col=0)
        t.setShowGrid(False)
        t.setAlternatingRowColors(False)
        t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        rows = []
        for a, text in (d.get("actions") or {}).items():
            line_cells = [text]
            for r in roles:
                b = QToolButton()
                b.setObjectName("permCell")
                b.setCheckable(True)
                b.setChecked(a in matrix[r])
                editable = owner and r != "super_admin" and a not in owner_only
                b.setEnabled(editable)
                b.setCursor(Qt.PointingHandCursor if editable else Qt.ArrowCursor)
                b.setAutoRaise(True)
                paint = lambda on, b=b: (b.setText("✓" if on else "—"),
                                         b.setStyleSheet(f"color:{colors()['success'] if on else colors()['muted']}; font-weight:800; border:0;"))
                paint(b.isChecked())
                b.toggled.connect(paint)
                if a in owner_only and r != "super_admin":
                    b.setToolTip("Chỉ Super Admin")
                cells.append((r, a, b))
                line_cells.append(self.holder(b))
            rows.append(line_cells)
        fill(t, rows)
        for i in range(len(rows)):
            t.setRowHeight(i, 35)
            it = t.item(i, 0)
            f = it.font()
            f.setBold(True)
            it.setFont(f)
        for col in range(1, len(roles) + 1):
            t.horizontalHeader().setSectionResizeMode(col, QHeaderView.Fixed)
            t.setColumnWidth(col, 150)
        t.setFixedHeight(t.horizontalHeader().height() + 4 + 35 * len(rows))
        bl.addWidget(t)
        lay.addWidget(box)

        def save():
            out = {}
            for r, a, b in cells:
                if b.isChecked():
                    out.setdefault(r, []).append(a)
            self.run(lambda: self.c("permissions-save", {"matrix": out}), "Đã lưu phân quyền.", lambda _r: self.load())
        sv = self.pbtn("  Lưu quyền", "manage_permissions", save, primary=True)
        set_icon(sv, "check", "accent_text")
        self.set_actions(sv)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------ 13. Skill Engine V3 & GitHub
    def load_v3(self):
        overview = self.c("v3-overview")
        gh = self.c("v3-github-sources")
        return {**overview, "sources": gh.get("sources") or [], "proposals": gh.get("proposals") or []}

    def build_v3(self, data):
        w, lay = self.page()
        skills = list(data.get("skills") or [])
        agents = list(data.get("agents") or [])
        sources = list(data.get("sources") or [])
        proposals = list(data.get("proposals") or [])

        # Map skill_id -> list of agent roles using it
        agents_by_skill = {}
        for ag in agents:
            for sid in ag.get("available_skills") or []:
                agents_by_skill.setdefault(sid, []).append(ag.get("role", ""))

        pending_by_skill = {}
        for prop in proposals:
            if prop.get("status") in ("pending", "pending_approval"):
                pending_by_skill[prop.get("skill_id")] = prop

        # Top summary stats
        lay.addWidget(stat_row(
            StatCard("box", "Tổng số Skill V3", str(data.get("total_skills", len(skills)))),
            StatCard("check", "Đang hoạt động", str(data.get("active_skills", 0))),
            StatCard("alert", "Chưa được dùng", str(data.get("unused_skills", 0))),
            StatCard("sparkles", "Đề xuất nâng cấp", str(data.get("pending_proposals", 0))),
        ))

        # Required top action bar buttons
        btn_check_gh = self.pbtn(
            "CHECK GITHUB UPDATES",
            "test_skill",
            lambda: self.run(
                lambda: self.api.post("/api/skills/v3-github-check", {"live": True}, timeout=320),
                github_check_text,
                lambda _r: self.render(),
            ),
        )
        btn_update_all = self.pbtn(
            "UPDATE ALL SKILLS",
            "publish",
            lambda: self.run(
                lambda: self.c("v3-update-all"),
                lambda r: f"Đã áp dụng {r.get('applied_count', 0)} đề xuất nâng cấp (bỏ qua {r.get('skipped_count', 0)}).",
                lambda _r: self.render(),
            ),
            primary=True,
        )
        btn_quality = self.pbtn(
            "RUN SKILL QUALITY TEST",
            "test_skill",
            self._v3_run_quality_test,
        )
        btn_rollback = self.pbtn(
            "ROLLBACK SKILL VERSION",
            "rollback",
            lambda: self._v3_rollback_selected(tbl, visible_skills),
        )
        self.set_actions(btn_check_gh, btn_quality, btn_rollback, btn_update_all)

        # Search & filter bar
        box, bl = section("Danh sách Skill V3.0 (Progressive Disclosure L1 / L2 / L3)")
        q_edit = QLineEdit(self.ui.get("v3_query", ""))
        q_edit.setPlaceholderText("Tìm Skill theo tên, ID, mô tả hoặc từ khóa kích hoạt...")
        cat_combo = QComboBox()
        cats = sorted({str(s.get("category") or "") for s in skills if s.get("category")})
        cat_combo.addItem("Tất cả danh mục", "")
        for cat in cats:
            cat_combo.addItem(cat, cat)
        cur_cat = self.ui.get("v3_cat", "")
        if cur_cat in cats:
            cat_combo.setCurrentIndex(cats.index(cur_cat) + 1)

        btn_import = self.pbtn("Import Skill", "import_skill", self._v3_import_dialog)
        btn_export = button("Export Skill", slot=lambda: self._v3_export_selected(tbl, visible_skills))
        btn_preview = button("Preview Skill", slot=lambda: self._v3_preview_selected(tbl, visible_skills))
        btn_edit = self.pbtn("Edit / Upgrade", "publish", lambda: self._v3_edit_selected(tbl, visible_skills))
        btn_compare = button("Compare Versions", slot=lambda: self._v3_compare_selected(tbl, visible_skills))
        btn_toggle = self.pbtn("Enable / Disable", "publish", lambda: self._v3_toggle_selected(tbl, visible_skills))
        btn_test_one = self.pbtn("Test Skill", "test_skill", lambda: self._v3_test_selected(tbl, visible_skills))
        bl.addWidget(row(q_edit, cat_combo, btn_preview, btn_edit, btn_test_one, btn_compare, btn_toggle, btn_import, btn_export))

        tbl = table(
            ["Skill ID", "Tên Skill", "Phiên bản", "Nâng cấp", "Trạng thái", "Điểm chất lượng", "Nguồn GitHub / License", "Agents sử dụng"],
            stretch_col=1,
        )
        tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        visible_skills = []

        def populate():
            visible_skills.clear()
            q = q_edit.text().strip().lower()
            cat = cat_combo.currentData() or ""
            self.ui["v3_query"] = q
            self.ui["v3_cat"] = cat
            rows = []
            for s in skills:
                if cat and s.get("category") != cat:
                    continue
                hay = f"{s.get('skill_id', '')} {s.get('name', '')} {s.get('description', '')} {s.get('category', '')}".lower()
                if q and q not in hay:
                    continue
                visible_skills.append(s)
                sid = s["skill_id"]
                enabled = s.get("enabled", True)
                prop = pending_by_skill.get(sid)
                upgrade_txt = f"Có đề xuất ({prop.get('proposal_id', '')})" if prop else "Mới nhất"
                src_refs = s.get("source_references") or []
                if src_refs:
                    first = src_refs[0]
                    src_txt = f"{first.get('repo', '')}@{str(first.get('commit_sha', ''))[:7]} ({first.get('license', '')})"
                else:
                    src_txt = "HanaMedia Native"
                ag_txt = ", ".join(agents_by_skill.get(sid, [])) or "Chưa gán"
                score = s.get("quality_score")
                score_txt = f"{score:.1f}/100" if isinstance(score, (int, float)) else "Chưa chạy test"
                rows.append([
                    sid,
                    s.get("name", sid),
                    f"v{s.get('version', '3.0.0')}",
                    upgrade_txt,
                    "Đang bật" if enabled else "Đã tắt",
                    score_txt,
                    src_txt,
                    ag_txt,
                ])
            fill(tbl, rows)
            for i in range(tbl.rowCount()):
                tbl.setRowHeight(i, 36)
            tbl.setMinimumHeight(min(440, tbl.horizontalHeader().height() + 36 * max(4, tbl.rowCount()) + 8))

        q_edit.textChanged.connect(lambda _t: populate())
        cat_combo.currentIndexChanged.connect(lambda _i: populate())
        populate()
        bl.addWidget(tbl)
        lay.addWidget(box)

        # GitHub Knowledge Source Registry table
        sbox, sbl = section(f"GitHub Knowledge Source Registry ({len(sources)} nguồn đã xác minh)")
        stbl = table(["Repository", "Stars", "License", "Commit SHA", "Review Status", "Related Skills"], stretch_col=0)
        srows = []
        for src in sources:
            srows.append([
                src.get("repo", ""),
                str(src.get("stars", 0)),
                str(src.get("license", "")),
                str(src.get("commit_sha", ""))[:10],
                str(src.get("review_status", "")),
                ", ".join(src.get("related_skills") or []),
            ])
        fill(stbl, srows)
        stbl.setMinimumHeight(220)
        sbl.addWidget(stbl)
        lay.addWidget(sbox)

        # Prompt Quality Evaluator & V4 Optimizer inline tool
        pbox, pbl = section("Prompt Quality Evaluator (Thang 100 điểm) & V4.0 Optimizer")
        p_in = textedit("", height=72, placeholder="Nhập prompt cảnh quay cần chấm điểm hoặc tối ưu theo model mục tiêu...")
        p_model = QComboBox()
        for m in ("muse", "veo", "flow", "seedance", "kling", "hailuo", "image_gen"):
            p_model.addItem(m, m)
        p_mode = QComboBox()
        for md in ("text_to_video", "image_to_video", "reference_to_video"):
            p_mode.addItem(md, md)
        p_locked = QCheckBox("Khóa prompt (không tự sửa)")
        p_out = textedit("", height=110, readonly=True, placeholder="Kết quả chấm điểm rubric 100 điểm & prompt sau tối ưu sẽ hiện ở đây...")

        def eval_prompt():
            txt = p_in.toPlainText().strip()
            if not txt:
                self.toast("Nhập prompt cần chấm điểm trước.", True)
                return
            self.run(
                lambda: self.c("v3-evaluate-prompt", {"prompt": txt, "model": p_model.currentData(), "mode": p_mode.currentData(), "locked": p_locked.isChecked()}),
                lambda r: f"Điểm rubric: {r.get('overall_score', 0)}/100 ({r.get('band', '')}).",
                lambda r: p_out.setPlainText(json.dumps(r, ensure_ascii=False, indent=2)),
            )

        def opt_prompt():
            txt = p_in.toPlainText().strip()
            if not txt:
                self.toast("Nhập prompt cần tối ưu trước.", True)
                return
            self.run(
                lambda: self.c("v3-optimize-prompt", {"prompt": txt, "model": p_model.currentData(), "mode": p_mode.currentData(), "locked": p_locked.isChecked()}),
                lambda r: f"Tối ưu xong: {r.get('evaluation', {}).get('overall_score', 0)}/100.",
                lambda r: p_out.setPlainText(
                    f"FINAL PROMPT ({r.get('evaluation', {}).get('overall_score', 0)}/100 — {r.get('evaluation', {}).get('band', '')}):\n"
                    f"{r.get('final_prompt', '')}\n\n"
                    f"Revisions: {r.get('revisions', 0)} | Locked preserved: {r.get('locked', False)}"
                ),
            )

        pbl.addWidget(p_in)
        pbl.addWidget(row(label("Model:", "muted", wrap=False), p_model, label("Mode:", "muted", wrap=False), p_mode, p_locked,
                          button("Chấm điểm 100đ", slot=eval_prompt), button("Tối ưu Prompt V4.0", primary=True, slot=opt_prompt)))
        pbl.addWidget(p_out)
        lay.addWidget(pbox)
        lay.addStretch(1)
        return w

    def _v3_selected_skill(self, tbl, visible_skills):
        idx = tbl.currentRow()
        if idx < 0 or idx >= len(visible_skills):
            self.toast("Chọn một Skill trong bảng trước.", True)
            return None
        return visible_skills[idx]

    def _v3_preview_selected(self, tbl, visible_skills):
        s = self._v3_selected_skill(tbl, visible_skills)
        if not s:
            return
        sid = s["skill_id"]
        def show_dlg(res):
            dlg = QDialog(self)
            dlg.setWindowTitle(f"Preview Skill V3 — {sid}")
            dlg.resize(760, 560)
            dl = QVBoxLayout(dlg)
            dl.addWidget(label(f"{res.get('name')} (v{res.get('version')}) · {res.get('category')}", "strong"))
            view = textedit(json.dumps(res, ensure_ascii=False, indent=2), height=460, readonly=True)
            dl.addWidget(view, 1)
            dl.addWidget(row(button("Đóng", slot=dlg.accept)))
            dlg.exec()
        self.run(lambda: self.c("v3-get", {"skill_id": sid, "level": 3}), None, show_dlg)

    def _v3_edit_selected(self, tbl, visible_skills):
        s = self._v3_selected_skill(tbl, visible_skills)
        if not s:
            return
        sid = s["skill_id"]
        def open_editor(res):
            dlg = QDialog(self)
            dlg.setWindowTitle(f"Edit / Upgrade Skill — {sid}")
            dlg.resize(740, 540)
            dl = QVBoxLayout(dlg)
            note_in = QLineEdit()
            note_in.setPlaceholderText("Mô tả thay đổi nghiệp vụ (hệ thống từ chối tăng phiên bản hình thức không có nội dung mới)")
            inst_in = textedit(res.get("instructions", ""), height=380)
            dl.addWidget(label("Ghi chú nâng cấp:", "fieldLabel", wrap=False))
            dl.addWidget(note_in)
            dl.addWidget(label("Instructions (Markdown):", "fieldLabel", wrap=False))
            dl.addWidget(inst_in, 1)
            def save_upgrade():
                self.run(
                    lambda: self.c("v3-upgrade", {"skill_id": sid, "updated_fields": {"instructions": inst_in.toPlainText()}, "note": note_in.text().strip() or "Cập nhật hướng dẫn Skill"}),
                    lambda r: f"Đã nâng cấp {sid} lên v{r.get('version')}.",
                    lambda _r: (dlg.accept(), self.render()),
                )
            dl.addWidget(row(button("Hủy", slot=dlg.reject), button("Lưu & Tăng phiên bản", primary=True, slot=save_upgrade)))
            dlg.exec()
        self.run(lambda: self.c("v3-get", {"skill_id": sid, "level": 3}), None, open_editor)

    def _v3_compare_selected(self, tbl, visible_skills):
        s = self._v3_selected_skill(tbl, visible_skills)
        if not s:
            return
        sid = s["skill_id"]
        def show_diff(res):
            dlg = QDialog(self)
            dlg.setWindowTitle(f"Compare Versions — {sid}")
            dlg.resize(740, 500)
            dl = QVBoxLayout(dlg)
            txt = res.get("diff") or json.dumps(res, ensure_ascii=False, indent=2)
            dl.addWidget(textedit(txt, height=420, readonly=True), 1)
            dl.addWidget(row(button("Đóng", slot=dlg.accept)))
            dlg.exec()
        self.run(lambda: self.c("v3-compare", {"skill_id": sid}), None, show_diff)

    def _v3_toggle_selected(self, tbl, visible_skills):
        s = self._v3_selected_skill(tbl, visible_skills)
        if not s:
            return
        nxt = not bool(s.get("enabled", True))
        self.run(
            lambda: self.c("v3-toggle", {"skill_id": s["skill_id"], "enabled": nxt}),
            lambda _r: f"Đã {'bật' if nxt else 'tắt'} kỹ năng {s['skill_id']}.",
            lambda _r: self.render(),
        )

    def _v3_test_selected(self, tbl, visible_skills):
        s = self._v3_selected_skill(tbl, visible_skills)
        if not s:
            return
        self.run(
            lambda: self.c("v3-test", {"skill_id": s["skill_id"]}),
            lambda r: f"Test {s['skill_id']}: {r.get('passed', 0)}/{r.get('total', 0)} PASS (điểm {r.get('avg_score', 0)}).",
            lambda _r: self.render(),
        )

    def _v3_run_quality_test(self):
        def show_summary(r):
            self.toast(f"Quality Test V3: {r.get('passed', 0)}/{r.get('total', 0)} PASS · Điểm TB {r.get('avg_score', 0)}/100.")
            self.render()
        self.run(lambda: self.c("v3-test", {}), None, show_summary)

    def _v3_rollback_selected(self, tbl, visible_skills):
        s = self._v3_selected_skill(tbl, visible_skills)
        if not s:
            return
        if not confirm(self, f"Khôi phục {s['skill_id']} về phiên bản sao lưu gần nhất?", "Khôi phục phiên bản Skill"):
            return
        self.run(
            lambda: self.c("v3-rollback", {"skill_id": s["skill_id"]}),
            lambda r: f"Đã khôi phục {s['skill_id']} về v{r.get('version')}.",
            lambda _r: self.render(),
        )

    def _v3_export_selected(self, tbl, visible_skills):
        s = self._v3_selected_skill(tbl, visible_skills)
        if not s:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Xuất Skill JSON", f"{s['skill_id']}.json", "JSON (*.json)")
        if not path:
            return
        def write_out(res):
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(res, fh, ensure_ascii=False, indent=2)
            self.toast(f"Đã xuất {s['skill_id']} ra {path}.")
        self.run(lambda: self.c("v3-export", {"skill_id": s["skill_id"]}), None, write_out)

    def _v3_import_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Nhập Skill V3 JSON", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
        except (OSError, ValueError) as exc:
            self.toast(f"Không đọc được file JSON: {exc}", True)
            return
        self.run(
            lambda: self.c("v3-import", {"skill": payload}),
            lambda r: f"Đã nhập kỹ năng {r.get('skill_id')} (v{r.get('version')}).",
            lambda _r: self.render(),
        )

