"""AI Skill Center (web/skill-center.js) — 12 tab, gọi POST /api/skills/<action>.

Mọi quyền được kiểm ở backend (SkillCenter.handle); giao diện chỉ khóa nút cho dễ nhìn.
Kiểm thử ở đây là kiểm tra tĩnh / giả lập, không phải kết quả chạy thật của Claude Code / Codex hay nền tảng tạo video.
"""
import html
import json
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QHeaderView,
                               QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .. import icons
from ..api import run_async
from ..base import Page
from ..widgets import (DropZone, Pill, StatCard, button, set_icon, card, colors, confirm, fill, label, note, page_header, row, section, stat_row,
                       table)

TABS = [("overview", "Tổng quan Engine"), ("library", "Thư viện Skill"), ("installer", "Cài đặt & đồng bộ"),
        ("agents", "Phân công Agent"), ("board", "Workflow Builder"), ("outlines", "Sườn kịch bản"), ("reviews", "Duyệt kịch bản"),
        ("logs", "Nhật ký chạy"), ("versions", "Lịch sử phiên bản"), ("testing", "Kiểm thử"), ("errors", "Trung tâm lỗi"),
        ("permissions", "Phân quyền")]
TAB_ICONS = {"overview": "chart", "library": "box", "installer": "download", "agents": "users", "board": "layers",
             "outlines": "file", "reviews": "check", "logs": "terminal", "versions": "clock", "testing": "shield",
             "errors": "alert", "permissions": "key"}
TAB_SUB = {"overview": "Tình trạng môi trường, kỹ năng và công việc đang chạy.",
           "library": "Kỹ năng theo workflow, phiên bản và bản chờ kiểm thử / duyệt.",
           "installer": "Kiểm tra engine, nhập gói kỹ năng an toàn và đồng bộ sang Claude Code / Codex.",
           "agents": "Gán engine và kỹ năng cho từng vai trò agent.",
           "board": "Trạng thái từng dự án đi qua các bước của workflow.",
           "outlines": "Thư viện sườn kịch bản dùng lại cho nhiều dự án.",
           "reviews": "Duyệt, sửa và khóa kịch bản trước khi vào Studio.",
           "logs": "Tác vụ engine, log lần chạy và sổ thao tác.",
           "versions": "Các phiên bản đã chụp của từng kỹ năng và khôi phục.",
           "testing": "Kiểm tra tĩnh / giả lập trước khi phát hành.",
           "errors": "Lỗi đã phân loại theo nguyên nhân và cách xử lý.",
           "permissions": "Quyền của từng vai trò trong Skill Center."}
AUDIT_LABEL = {"install": ("Mở trình cài engine", "info"), "sync": ("Đồng bộ", "ok"), "resolve": ("Xử lý xung đột", "warn"),
               "publish": ("Đã phát hành", "ok"), "published": ("Đã phát hành", "ok"), "rollback": ("Khôi phục phiên bản", "warn"),
               "test": ("Đã kiểm thử", "info"), "testing": ("Đưa vào kiểm thử", "info"), "candidate": ("Tạo bản nháp", "accent"),
               "draft": ("Tạo bản nháp", "accent"), "approved": ("Đã duyệt", "ok"), "rejected": ("Bị loại", "danger"),
               "disabled": ("Đã tắt", "muted"), "permissions": ("Đổi phân quyền", "warn"), "learning-ai": ("Học từ AI", "accent")}
STATE_LABEL = {"Draft": "Nháp", "Testing": "Đang kiểm thử", "Approved": "Đã duyệt", "Published": "Đang dùng", "Disabled": "Tắt",
               "Rejected": "Bị loại", "Pending": "Chờ", "Ready": "Sẵn sàng", "Running": "Đang chạy", "Reviewing": "Chờ duyệt",
               "Completed": "Hoàn thành", "Failed": "Lỗi", "Blocked": "Bị chặn", "Cancelled": "Đã hủy"}
SIM_NOTE = ("Kiểm thử ở đây là kiểm tra tĩnh / giả lập (cấu trúc, luật, hồi quy chữ). Không phải kết quả chạy thật của "
            "Claude Code / Codex hay nền tảng tạo video.")
NO_PERM = "Vai trò của bạn không có quyền này"


CAUSE_LABEL = {"analysis": "Phân tích video nguồn", "script": "Kịch bản", "character": "Nhân vật", "prompt": "Prompt",
               "camera": "Góc máy", "motion": "Chuyển động", "duration": "Thời lượng", "continuity": "Liền mạch",
               "audio": "Âm thanh", "edit": "Dựng / cắt", "other": "Khác"}


def cause_items(causes):
    """Backend trả CAUSES dạng danh sách mã (cũ có thể là dict mã → tên): luôn trả [(mã, nhãn)]."""
    if isinstance(causes, dict):
        return list(causes.items())
    return [(k, CAUSE_LABEL.get(k, k)) for k in causes or []]


def esc(v):
    return html.escape(str(v if v is not None else ""))


def when(t):
    try:
        return time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(float(t))) if t else ""
    except (TypeError, ValueError):
        return ""


def st(s):
    return STATE_LABEL.get(s, s or "—")


def fmt(v):
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v if v is not None else "")


def sync_count(s):
    d = (s or {}).get("done")
    return f"Claude {d.get('claude')}, Codex {d.get('codex')}" if d else "—"


def rich(text, kind=None):
    w = label(text, kind)
    w.setTextFormat(Qt.RichText)
    return w


def html_table(headers, rows):
    head = "".join(f"<th align='left'>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table cellspacing='0' cellpadding='4' border='1' width='100%'><tr>{head}</tr>{body}</table>"


def textedit(text="", height=80, readonly=False, placeholder=""):
    t = QPlainTextEdit(text or "")
    t.setMinimumHeight(height)
    t.setReadOnly(readonly)
    if placeholder:
        t.setPlaceholderText(placeholder)
    return t


def line(text="", placeholder=""):
    w = QLineEdit(str(text if text is not None else ""))
    if placeholder:
        w.setPlaceholderText(placeholder)
    return w


def engine_combo(value="codex"):
    c = QComboBox()
    c.addItem("Claude Code", "claude")
    c.addItem("Codex", "codex")
    c.setCurrentIndex(max(0, c.findData(value)))
    return c


class SkillsPage(Page):
    key = "skills"
    title = "AI Skill Center"

    def __init__(self, window):
        super().__init__(window)
        self.tab = "overview"
        self.info = None
        self.busy = False
        self.ui = {"skill": "", "candidate": "", "workflow": "", "project": "", "outline": "", "review": "", "task": ""}
        self.f = {}          # ô nhập của tab đang mở
        self._loading = False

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
        body = QHBoxLayout()
        body.setSpacing(16)
        nav = QFrame()
        nav.setObjectName("subnav")
        nav.setFixedWidth(190)
        nl = QVBoxLayout(nav)
        nl.setContentsMargins(10, 16, 10, 12)
        nl.setSpacing(4)
        cap = label("QUẢN LÝ KỸ NĂNG", "navCaption", wrap=False)
        cap.setContentsMargins(10, 0, 0, 8)
        nl.addWidget(cap)
        self.nav = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, name in TABS:
            b = QPushButton("  " + name.replace("&", "&&"))
            b.setObjectName("subnavItem")
            b.setCheckable(True)
            b.setIcon(icons.icon(TAB_ICONS.get(key, "dot"), colors()["muted"]))
            b.setIconSize(icons.qsize(15))
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._tab_clicked(k))
            group.addButton(b)
            nl.addWidget(b)
            self.nav[key] = b
        nl.addStretch(1)
        body.addWidget(nav)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.tab_title = label("", "h1", wrap=False)
        self.tab_sub = label("", "muted")
        col.addWidget(self.tab_title)
        col.addWidget(self.tab_sub)
        self.area = QScrollArea()
        self.area.setObjectName("plainScroll")
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setWidgetResizable(True)
        col.addWidget(self.area, 1)
        body.addLayout(col, 1)
        outer.addLayout(body, 1)
        foot = label("Kỹ năng và quyền luôn được xác minh phía backend.", "small", wrap=False)
        outer.addWidget(foot)
        self._set_body(label("Đang tải…", "muted"))
        self.timer = QTimer(self, interval=5000, timeout=self._auto)

    # ------------------------------------------------------------------ hạ tầng
    def c(self, action, body=None):
        return self.api.post("/api/skills/" + action, body or {})

    def can(self, perm):
        return perm in ((self.info or {}).get("allowed") or [])

    def pbtn(self, text, perm=None, slot=None, enabled=True, primary=False, danger=False):
        b = button(text, primary=primary, danger=danger, slot=slot)
        ok = enabled and (perm is None or self.can(perm))
        b.setEnabled(ok)
        if perm and not self.can(perm):
            b.setToolTip(NO_PERM)
        return b

    def run(self, fn, ok_message=None, after=None):
        """Một thao tác tại một thời điểm (giống run() của bản web)."""
        if self.busy:
            return
        self.busy = True

        def ok(r):
            self.busy = False
            if ok_message:
                self.toast(ok_message(r) if callable(ok_message) else ok_message)
            if after:
                after(r)

        def fail(e):
            self.busy = False
            self.toast(e, True)
        run_async(fn, ok, fail)

    def wf_combo(self, value):
        cb = QComboBox()
        for w in (self.info or {}).get("workflows") or []:
            cb.addItem(f"{w.get('name')} ({w.get('slug')})", w.get("slug"))
        cb.setCurrentIndex(max(0, cb.findData(value)))
        return cb

    def _set_body(self, widget):
        old = self.area.takeWidget()
        if old is not None:
            old.deleteLater()
        self.area.setWidget(widget)

    def page(self):
        """Khung trống cho nội dung tab; trả về (widget, layout)."""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 8)
        lay.setSpacing(10)
        return w, lay

    def split(self, left, right):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 8)
        lay.addWidget(left, 2)
        lay.addWidget(right, 3)
        return w

    def pick_row(self, text, selected, slot, extra=""):
        b = QPushButton(text + (f"   {extra}" if extra else ""))
        b.setCheckable(True)
        b.setChecked(selected)
        b.setStyleSheet("text-align:left; padding:6px 8px;")
        b.clicked.connect(slot)
        return b

    # ------------------------------------------------------------------ vòng đời
    def on_show(self):
        super().on_show()
        self.load()
        self.timer.start()

    def on_hide(self):
        super().on_hide()
        self.timer.stop()

    def open_review(self, file):
        self.ui["review"] = file
        self._go("reviews")
        self.load()

    def _go(self, tab):
        self.tab = tab
        c = colors()
        for key, b in self.nav.items():
            b.setChecked(key == tab)
            b.setIcon(icons.icon(TAB_ICONS.get(key, "dot"), c["accent_fg"] if key == tab else c["muted"]))
        self.tab_title.setText(dict(TABS)[tab])
        self.tab_sub.setText(TAB_SUB.get(tab, ""))

    def _tab_clicked(self, key):
        self.tab = key
        if self.tab != "library":
            self.ui["candidate"] = ""
        self.render()

    def _auto(self):
        # Duyệt kịch bản không tự tải lại (giữ phần đang sửa); chỉ Nhật ký và Sườn khi không có ô đang gõ.
        if self.tab in ("logs", "outlines") and self.visible_now:
            fw = self.focusWidget()
            if not (fw and self.area.isAncestorOf(fw) and isinstance(fw, (QLineEdit, QPlainTextEdit))):
                self.render(quiet=True)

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
        if self.info is None or self._loading:
            return
        self._go(self.tab)
        tab = self.tab
        loader, builder = getattr(self, "load_" + tab), getattr(self, "build_" + tab)
        self._loading = True

        def ok(data):
            self._loading = False
            if tab != self.tab:
                return self.render()
            self.f = {}
            w = builder(data)
            pos = self.area.verticalScrollBar().value() if quiet else 0
            self._set_body(w)
            if quiet:
                QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(pos))

        def fail(e):
            self._loading = False
            if quiet:
                return
            w, lay = self.page()
            lay.addWidget(label(str(e), "error"))
            lay.addStretch(1)
            self._set_body(w)
        run_async(loader, ok, fail)

    refresh_tab = render

    # ------------------------------------------------------------------ 1. Tổng quan
    def load_overview(self):
        self.info = self.c("overview")
        audit = []
        if self.can("view_logs"):
            try:
                audit = (self.c("logs").get("audit") or [])[:6]
            except Exception:  # noqa: BLE001 — nhật ký là phần phụ, lỗi thì bỏ qua
                audit = []
        return {**self.info, "_audit": audit}

    def env_table(self, env, actions):
        box, lay = card()
        for c in env.get("checks") or []:
            status = ("✓ Có" if c.get("ok") else "✕ Chưa có") + (" · chưa đăng nhập" if c.get("login") is False else " · đã đăng nhập" if c.get("login") else "")
            text = f"<b>{esc(c.get('name'))}</b>{' <small>(bắt buộc)</small>' if c.get('required') else ''} · {esc(status)} · " \
                   f"{esc(c.get('version'))}<br><small>{esc(c.get('note'))}</small>"
            items = [rich(text, "ok" if c.get("ok") else "error"), None]
            if actions:
                if not c.get("ok") and c.get("install"):
                    items.append(self.pbtn("Cài", "install_engine", lambda _=False, w=c["install"]: self.run(
                        lambda: self.c("install", {"what": w}), lambda r: r.get("note") or "Đã mở trình cài.")))
                if c.get("ok") and c.get("key") in ("claude", "codex"):
                    items.append(self.pbtn("Đăng nhập", "install_engine", lambda _=False, k=c["key"]: self.run(
                        lambda: self.c("login", {"engine": k}), lambda r: r.get("note") or "Đã mở cửa sổ đăng nhập.")))
            lay.addWidget(row(*items, stretch_end=False))
        return box

    def build_overview(self, info):
        w, lay = self.page()
        c, env = info.get("counts") or {}, info.get("environment") or {}
        lay.addWidget(stat_row(StatCard("box", "Skill đang dùng", str(c.get("published", 0))),
                               StatCard("pen", "Bản nháp", str(c.get("candidates", 0))),
                               StatCard("layers", "Dự án", str(c.get("projects", 0))),
                               StatCard("shield", "Xung đột", str(c.get("conflicts", 0)))))
        mid = QHBoxLayout()
        mid.setSpacing(14)
        box, bl = section("Môi trường Engine")
        for chk in env.get("checks") or []:
            tile = QFrame()
            tile.setObjectName("sceneRow")
            tl = QHBoxLayout(tile)
            tl.setContentsMargins(12, 9, 12, 9)
            tl.setSpacing(12)
            ic = QLabel()
            ic.setObjectName("statIcon")
            ic.setFixedSize(30, 30)
            ic.setAlignment(Qt.AlignCenter)
            ic.setPixmap(icons.pixmap("monitor" if chk.get("key") in ("python", "node", "git", "ffmpeg") else "terminal",
                                      colors()["muted"], 15))
            tl.addWidget(ic)
            tc = QVBoxLayout()
            tc.setSpacing(1)
            tc.addWidget(label(str(chk.get("name") or "") + ("  · bắt buộc" if chk.get("required") else ""), "strong", wrap=False))
            sub = str(chk.get("version") or chk.get("note") or "").splitlines()[0][:70] if (chk.get("version") or chk.get("note")) else ""
            if chk.get("login") is True:
                sub = (sub + " · đã đăng nhập").strip(" ·")
            elif chk.get("login") is False:
                sub = (sub + " · chưa đăng nhập").strip(" ·")
            sl = label(sub, "small", wrap=False)
            sl.setToolTip(str(chk.get("note") or ""))
            tc.addWidget(sl)
            tl.addLayout(tc, 1)
            if chk.get("ok"):
                tl.addWidget(Pill("LIVE" if chk.get("key") in ("claude", "codex") else "OK", "ok"))
            else:
                tl.addWidget(Pill("Chưa có", "danger" if chk.get("required") else "muted"))
            bl.addWidget(tile)
        bl.addWidget(button("Kiểm tra môi trường", icon="refresh", slot=lambda: self.run(
            lambda: self.c("env", {"refresh": True}), "Đã kiểm tra lại môi trường.", lambda _r: self.load())))
        bl.addWidget(label(("Máy đủ điều kiện chạy Agent." if env.get("ready") else
                            "Chưa đủ: cần Python, FFmpeg và ít nhất Claude Code hoặc Codex. Vào mục «Cài đặt & đồng bộ».")
                           + " HanaMedia dùng phiên đăng nhập của chính Claude Code / Codex, không lưu API key.", "small"))
        bl.addStretch(1)
        mid.addWidget(box, 1)
        box, bl = section("Trạng thái kỹ năng")
        bars = (("Đang dùng", c.get("published", 0), "ok"), ("Chờ kiểm thử / duyệt", c.get("candidates", 0), "accent"),
                ("Đã tắt", c.get("disabled", 0), "warn"), ("Lỗi manifest", c.get("with_errors", 0), "danger"))
        top = max([1] + [int(v or 0) for _t, v, _k in bars])
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)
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
        bl.addLayout(grid)
        bl.addWidget(label(f"Tổng {c.get('skills', 0)} kỹ năng · {c.get('outlines', 0)} sườn kịch bản.", "small"))
        bl.addWidget(note(SIM_NOTE, "accent", "help"))
        bl.addStretch(1)
        mid.addWidget(box, 1)
        lay.addLayout(mid)
        box, bl = section("Hoạt động gần đây")
        audit = info.get("_audit") or []
        if audit:
            t = table(["THỜI GIAN", "SỰ KIỆN", "ĐỐI TƯỢNG", "TRẠNG THÁI"], stretch_col=2)
            t.setShowGrid(False)
            t.setAlternatingRowColors(False)
            t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            rows = []
            for a in audit:
                text, kind = AUDIT_LABEL.get(str(a.get("action")), (str(a.get("action")), "muted"))
                holder = QWidget()
                hl = QHBoxLayout(holder)
                hl.setContentsMargins(8, 0, 8, 0)
                hl.addWidget(Pill(str(a.get("actor") or ""), kind))
                hl.addStretch(1)
                rows.append([time.strftime("%H:%M · %d/%m", time.localtime(float(a.get("at") or 0))), text,
                             str(a.get("target") or ""), holder])
            fill(t, rows)
            for i in range(len(rows)):
                t.setRowHeight(i, 44)
            t.setColumnWidth(0, 150)
            t.setColumnWidth(1, 200)
            t.setFixedHeight(t.horizontalHeader().height() + 6 + 44 * len(rows))
            bl.addWidget(t)
        else:
            bl.addWidget(label("Chưa có thao tác nào được ghi." if self.can("view_logs") else "Vai trò của bạn không xem được nhật ký.", "muted"))
        lay.addWidget(box)
        if c.get("candidates"):
            lay.addWidget(note(f"Có {c['candidates']} bản nháp đang chờ kiểm thử / duyệt. Mở Thư viện Skill để quản lý.", "accent", "box"))
        box, bl = card()
        bl.addWidget(label("Duyệt kịch bản trước khi vào Studio", "h2"))
        chk = QCheckBox("Bắt buộc duyệt MỌI kịch bản")
        chk.setChecked(bool(info.get("review_required")))
        chk.setEnabled(self.can("manage_permissions"))
        chk.clicked.connect(lambda on: self.run(lambda: self.c("review-setting", {"required": bool(on)}),
                                                lambda r: "Đã bật bắt buộc duyệt mọi kịch bản." if r.get("review_required")
                                                else "Đã tắt bắt buộc duyệt mọi kịch bản.", lambda _r: self.load()))
        bl.addWidget(chk)
        bl.addWidget(label("Tắt: chỉ kịch bản đã mở bản duyệt (vd viết theo sườn) mới phải duyệt. Bật: mọi kết quả .json phải duyệt mới vào Studio.", "muted"))
        lay.addWidget(box)
        box, bl = card()
        bl.addWidget(label("Quyền của bạn", "h2"))
        acts = info.get("actions") or {}
        bl.addWidget(label(" · ".join(acts.get(a, a) for a in info.get("allowed") or []) or "Chỉ xem", "muted"))
        lay.addWidget(box)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------ 2. Thư viện
    def load_library(self):
        data = {"lib": self.c("library")}
        if self.ui["candidate"]:
            data["candidate"] = self.c("candidate", {"id": self.ui["candidate"]})
        elif self.ui["skill"]:
            data["skill"] = self.c("skill", {"id": self.ui["skill"]})
        return data

    def build_library(self, data):
        left, ll = card()
        groups = {}
        for s in data["lib"].get("skills") or []:
            groups.setdefault(s.get("workflow"), []).append(s)
        for wf, skills in groups.items():
            ll.addWidget(label(str(wf), "h2"))
            for s in skills:
                extra = st(s.get("state")) + (f" · {s['candidates']} bản chờ" if s.get("candidates") else "") + (" · lỗi manifest" if s.get("errors") else "")
                ll.addWidget(self.pick_row(f"{s.get('name')}  v{s.get('version')} · {s.get('category')}", s.get("id") == self.ui["skill"],
                                           lambda _=False, i=s.get("id"): self._pick_skill(i), extra))
        if not groups:
            ll.addWidget(label("Chưa có kỹ năng nào.", "muted"))
        ll.addStretch(1)
        right, rl = card()
        if "candidate" in data:
            self.candidate_view(rl, data["candidate"])
        elif "skill" in data:
            self.skill_view(rl, data["skill"])
        else:
            rl.addWidget(label("Chọn một kỹ năng để xem chi tiết.", "muted"))
        rl.addStretch(1)
        return self.split(left, right)

    def _pick_skill(self, sid):
        self.ui.update(skill=sid, candidate="")
        self.render()

    def _pick_candidate(self, cid, go=None):
        self.ui["candidate"] = cid
        if go:
            self.tab = go
        self.render()

    def skill_view(self, lay, d):
        m, sid = d.get("manifest") or {}, self.ui["skill"]
        lay.addWidget(label(f"{m.get('name')} · {st(m.get('state'))}", "h2"))
        lay.addWidget(label(f"{sid} · v{m.get('version')}", "muted"))
        lay.addWidget(label(str(m.get("description") or "")))
        lay.addWidget(label(f"Danh mục: {m.get('category')} · Engine: {', '.join(m.get('engines') or [])} · Quyền: "
                            f"{', '.join(m.get('permissions') or []) or '—'} · Tác giả: {m.get('author') or '—'}"
                            + (" · kỹ năng cũ được chuyển vào sổ (mặc định Đang dùng)" if m.get("migrated") else ""), "muted"))
        if d.get("errors"):
            lay.addWidget(label("Lỗi manifest: " + "; ".join(d["errors"]), "error"))
        state_btn = (self.pbtn("Bật lại", "publish", lambda: self._skill_state(sid, "Published")) if m.get("state") == "Disabled"
                     else self.pbtn("Tắt kỹ năng", "publish", lambda: self._skill_state(sid, "Disabled")))
        lay.addWidget(row(self.pbtn("Tạo bản nháp để sửa", "edit_draft", lambda: self._candidate_new(sid)), state_btn,
                          button("Lịch sử phiên bản", slot=lambda: (self.ui.__setitem__("skill", sid), setattr(self, "tab", "versions"), self.render()))))
        if d.get("candidates"):
            lay.addWidget(label("Bản ứng viên", "h2"))
            for cnd in d["candidates"]:
                lay.addWidget(self.pick_row(f"{cnd.get('note') or cnd.get('source')}  {when(cnd.get('updated'))}", False,
                                            lambda _=False, i=cnd.get("id"): self._pick_candidate(i), st(cnd.get("state"))))
        lay.addWidget(label("SKILL.md (bản đang dùng, chỉ đọc)", "h2"))
        lay.addWidget(textedit(d.get("skill_md"), 260, readonly=True))

    def _skill_state(self, sid, state):
        self.run(lambda: self.c("skill-state", {"id": sid, "state": state}),
                 "Đã tắt kỹ năng và gỡ bản sao do tool tạo." if state == "Disabled" else "Đã bật lại kỹ năng.", lambda _r: self.render())

    def _candidate_new(self, sid):
        note, ok = QInputDialog.getText(self, "Bản nháp", "Ghi chú cho bản sửa:", text="Sửa kỹ năng")
        if not ok:
            return
        self.run(lambda: self.c("candidate-new", {"id": sid, "note": note or "Sửa kỹ năng"}), "Đã tạo bản nháp. Bản đang dùng không đổi.",
                 lambda r: self._pick_candidate(r.get("id")))

    def candidate_view(self, lay, c):
        cid = self.ui["candidate"]
        tests = c.get("tests") or []
        last = tests[0] if tests else None
        is_open = c.get("state") in ("Draft", "Testing", "Approved")
        engine_fail = next((t for t in tests if t.get("kind") == "engine" and not t.get("ok")), None)
        lay.addWidget(row(label(f"Bản ứng viên · {st(c.get('state'))}", "h2", wrap=False), None,
                          button(f"← {c.get('skill_id')}", slot=lambda: (self.ui.__setitem__("candidate", ""), self.render())), stretch_end=False))
        lay.addWidget(label(f"Nguồn: {c.get('source')} · Từ phiên bản {c.get('base_version') or '—'} · {c.get('note') or ''} · "
                            f"Cập nhật {when(c.get('updated'))}", "muted"))
        lay.addWidget(label(SIM_NOTE, "muted"))
        if c.get("changed_since_test"):
            lay.addWidget(label("Nội dung đã đổi sau lần kiểm thử gần nhất: phải kiểm thử lại trước khi duyệt.", "error"))
        if engine_fail:
            lay.addWidget(label("Có lần kiểm thử bằng engine thật không đạt: không duyệt được.", "error"))
        text = textedit(c.get("skill_md"), 320, readonly=not (is_open and self.can("edit_draft")))
        lay.addWidget(row(
            self.pbtn("Lưu SKILL.md", "edit_draft", lambda: self.run(lambda: self.c("candidate-save", {"id": cid, "file": "SKILL.md", "text": text.toPlainText()}),
                                                                       "Đã lưu bản nháp. Cần kiểm thử lại.", lambda _r: self.render()), enabled=is_open),
            self.pbtn("Kiểm thử", "test_skill", lambda: self._test(cid), enabled=is_open),
            self.pbtn("Duyệt", "approve", lambda: self.run(lambda: self.c("approve", {"id": cid}), "Đã duyệt. Bấm Phát hành để đưa vào dùng.",
                                                           lambda _r: self.render()), enabled=c.get("state") == "Testing"),
            self.pbtn("Phát hành + đồng bộ", "publish", lambda: self._publish(cid), enabled=c.get("state") == "Approved", primary=True),
            self.pbtn("Loại", "approve", lambda: self._reject(cid), enabled=is_open, danger=True)))
        if last:
            res = last.get("result") or {}
            lay.addWidget(label(f"Kiểm thử gần nhất · {'Đạt' if last.get('ok') else 'Không đạt'} "
                                f"({'engine thật' if last.get('kind') == 'engine' else 'giả lập'}, {when(last.get('created'))})",
                                "ok" if last.get("ok") else "error"))
            lay.addWidget(label("\n".join(f"{'✓' if k.get('ok') else '✕'} {k.get('name')}" + (f" — {k['detail']}" if k.get("detail") else "")
                                          for k in res.get("checks") or [])))
        else:
            lay.addWidget(label("Chưa kiểm thử.", "muted"))
        lay.addWidget(label("Khác biệt so với bản đang dùng", "h2"))
        lay.addWidget(textedit(c.get("diff") or "(không có khác biệt)", 160, readonly=True))
        lay.addWidget(label("SKILL.md của bản ứng viên", "h2"))
        lay.addWidget(text)

    def _test(self, cid):
        self.run(lambda: self.c("candidate-test", {"id": cid}),
                 lambda r: "Kiểm thử giả lập: ĐẠT." if ((r.get("tests") or [{}])[0]).get("ok") else "Kiểm thử giả lập: KHÔNG ĐẠT — xem chi tiết.",
                 lambda _r: self.render())

    def _publish(self, cid):
        if not confirm(self, "Phát hành bản này thành bản đang dùng và đồng bộ sang Claude Code / Codex?"):
            return
        self.run(lambda: self.c("publish", {"id": cid}), lambda r: f"Đã phát hành v{r.get('version')}. Đồng bộ: {sync_count(r.get('sync'))}.",
                 lambda _r: (self.ui.__setitem__("candidate", ""), self.render()))

    def _reject(self, cid):
        note, ok = QInputDialog.getText(self, "Loại bản ứng viên", "Lý do loại:")
        if ok:
            self.run(lambda: self.c("reject", {"id": cid, "note": note or ""}), "Đã loại bản ứng viên.", lambda _r: self.render())

    # ------------------------------------------------------------------ 3. Cài đặt & đồng bộ
    def load_installer(self):
        d = {"env": self.c("env"), "conflicts": self.c("conflicts"), "verify": None}
        try:
            d["verify"] = self.c("verify", {"workflow": self.ui["workflow"]}).get("verify") or []
        except Exception as error:  # noqa: BLE001 — không có quyền / chưa có workflow: bảng đồng bộ báo lý do
            d["verify_error"] = str(error)
        return d

    def _tile(self, icon_name, title, sub, pill=None):
        tile = QFrame()
        tile.setObjectName("sceneRow")
        tl = QHBoxLayout(tile)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(12)
        ic = QLabel()
        ic.setObjectName("statIcon")
        ic.setFixedSize(32, 32)
        ic.setAlignment(Qt.AlignCenter)
        ic.setPixmap(icons.pixmap(icon_name, colors()["accent_fg"], 16))
        tl.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label(title, "strong", wrap=False))
        sl = label(sub, "small", wrap=False)
        sl.setToolTip(sub)
        col.addWidget(sl)
        tl.addLayout(col, 1)
        if pill:
            tl.addWidget(Pill(*pill))
        return tile

    def build_installer(self, d):
        w, lay = self.page()
        checks = d["env"].get("checks") or []
        engines = [c for c in checks if c.get("key") in ("claude", "codex")]
        conflicts = d["conflicts"].get("conflicts") or []
        verify = d.get("verify") or []
        synced = {v.get("skill") for v in verify} - {v.get("skill") for v in verify if not v.get("ok")}
        ready = sum(1 for c in engines if c.get("ok") and c.get("login") is not False)
        lay.addWidget(stat_row(StatCard("terminal", "Engine sẵn sàng", f"{ready}/{len(engines) or 2}"),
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
                b = self.pbtn("Cài", "install_engine", lambda _=False, wh=c["install"]: self.run(
                    lambda: self.c("install", {"what": wh}), lambda r: r.get("note") or "Đã mở trình cài."))
                set_icon(b, "download", "text")
                b.setText("  Cài")
            else:
                b = None
            if b:
                b.setProperty("small", True)
                items.append(b)
            bl.addWidget(row(*items))
        # công cụ nền (Python, FFmpeg…) chỉ hiện khi còn thiếu — đủ rồi thì xem ở Tổng quan Engine
        for c in checks:
            if c.get("key") in ("claude", "codex") or c.get("ok"):
                continue
            bl.addWidget(self._tile("monitor", f"{c.get('name')}" + (" · bắt buộc" if c.get("required") else ""),
                                    str(c.get("note") or "Chưa có trên máy"), ("Chưa có", "danger" if c.get("required") else "muted")))
            if c.get("install"):
                b = self.pbtn("  Cài", "install_engine", lambda _=False, wh=c["install"]: self.run(
                    lambda: self.c("install", {"what": wh}), lambda r: r.get("note") or "Đã mở trình cài."))
                set_icon(b, "download", "text")
                b.setProperty("small", True)
                bl.addWidget(row(b))
        hint = label("Đăng nhập mở cửa sổ chính thức của Claude Code / Codex; tool không đọc, không lưu mật khẩu hay mã xác minh.", "small")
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
        names = {"claude": ("Claude Code", ".claude/skills"), "agents": ("Codex", ".agents/skills"), "codex": ("Codex global", "~/.codex/skills")}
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
        sync_btn.setToolTip("Chép kỹ năng của workflow đang chọn tới .claude/skills, .agents/skills và ~/.codex/skills, rồi xác minh. "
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
                                     lambda r: (self.ui.__setitem__("candidate", r.get("id")), setattr(self, "tab", "library"), self.render())))))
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
        box, bl = card()
        wf = self.wf_combo(self.ui["workflow"])
        wf.currentIndexChanged.connect(lambda _i: (self.ui.__setitem__("workflow", wf.currentData()), self.render()))
        bl.addWidget(row(label("Phân công Agent", "h2", wrap=False), None, wf, stretch_end=False))
        bl.addWidget(label("9 agent; 4 ô cũ (Điều phối, Phân tích, Viết prompt, Studio) vẫn được ghi lại vào workflow như trước. "
                           "Agent Rendering chỉ xếp hàng video, người dùng tự bấm gửi.", "muted"))
        agents = d.get("agents") or []
        ids = [a.get("id") for a in agents]
        t = table(["Bật", "Agent", "Kỹ năng (theo thứ tự)", "Engine", "Chạy sau", "Thứ tự"], stretch_col=2)
        rows, fields = [], {}
        for a in agents:
            en = QCheckBox()
            en.setChecked(bool(a.get("enabled")))
            skills = QListWidget()
            skills.setSelectionMode(QAbstractItemView.MultiSelection)
            for s in d.get("skills") or []:
                it = QListWidgetItem(s)
                skills.addItem(it)
                it.setSelected(s in (a.get("skills") or []))
            skills.setMaximumHeight(80)
            eng = QComboBox()
            for e in ("auto", "claude", "codex"):
                eng.addItem(e, e)
            eng.setCurrentIndex(max(0, eng.findData(a.get("engine"))))
            dep = QListWidget()
            dep.setSelectionMode(QAbstractItemView.MultiSelection)
            for i in ids:
                if i != a.get("id"):
                    it = QListWidgetItem(i)
                    dep.addItem(it)
                    it.setSelected(i in (a.get("depends") or []))
            dep.setMaximumHeight(80)
            order = QSpinBox()
            order.setRange(0, 99)
            order.setValue(int(a.get("order") or 0))
            fields[a.get("id")] = (en, skills, eng, dep, order)
            rows.append([en, f"{a.get('name')}" + (f" (ô cũ: {a.get('slot')})" if a.get("slot") else "") + f"\n{a.get('role') or ''}",
                         skills, eng, dep, order])
        fill(t, rows)
        for r in range(t.rowCount()):
            t.setRowHeight(r, 86)
        t.setMinimumHeight(min(900, 40 + 88 * len(rows)))
        bl.addWidget(t)
        bl.addWidget(label("Thứ tự chạy: " + " → ".join(d.get("plan") or []), "muted"))

        def save():
            out = {aid: {"enabled": en.isChecked(), "skills": [skills.item(i).text() for i in range(skills.count()) if skills.item(i).isSelected()],
                         "engine": eng.currentData(), "depends": [dep.item(i).text() for i in range(dep.count()) if dep.item(i).isSelected()],
                         "order": order.value()} for aid, (en, skills, eng, dep, order) in fields.items()}
            self.run(lambda: self.c("agents-save", {"workflow": self.ui["workflow"], "agents": out}),
                     "Đã lưu phân công (4 ô cũ đã ghi lại vào workflow).", lambda _r: self.render())
        bl.addWidget(row(self.pbtn("Lưu phân công", "assign_agents", save, primary=True)))
        lay.addWidget(box)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------ 5. Workflow builder
    def load_board(self):
        return self.c("board", {"project": self.ui["project"]})

    def build_board(self, d):
        left, ll = card()
        ll.addWidget(label("Dự án", "h2"))
        for p in d.get("projects") or []:
            counts = " ".join(f"{st(s)} {n}" for s, n in (p.get("counts") or {}).items())
            ll.addWidget(self.pick_row(f"{p.get('project')} · {p.get('workflow')}", p.get("project") == self.ui["project"],
                                       lambda _=False, i=p.get("project"): (self.ui.__setitem__("project", i), self.render()), counts))
        if not d.get("projects"):
            ll.addWidget(label("Chưa có dự án.", "muted"))
        ll.addWidget(label("Tạo kế hoạch", "h2"))
        form = QFormLayout()
        name, wf, scenes = line(), self.wf_combo(self.ui["workflow"]), textedit(height=80)
        form.addRow("Tên dự án", name)
        form.addRow("Workflow", wf)
        form.addRow("Scene ID (mỗi dòng một cảnh)", scenes)
        ll.addLayout(form)

        def plan():
            project = name.text().strip()
            self.run(lambda: self.c("board-plan", {"project": project, "workflow": wf.currentData(), "scenes": scenes.toPlainText()}),
                     lambda r: f"Đã tạo {len(r.get('items') or [])} việc.", lambda _r: (self.ui.__setitem__("project", project), self.render()))
        ll.addWidget(row(self.pbtn("Tạo kế hoạch theo phân công agent", "manage_workflow", plan)))
        ll.addStretch(1)

        right, rl = card()
        head = [label(self.ui["project"] or "Chọn dự án", "h2", wrap=False), None]
        if self.ui["project"]:
            head.append(self.pbtn("Hủy dự án", "manage_workflow", self._board_cancel, danger=True))
        rl.addWidget(row(*head, stretch_end=False))
        rl.addWidget(label("Pending → Ready → Running → Reviewing → Approved → Completed (+ Failed / Blocked / Cancelled). Việc tốn phí "
                           "(tạo video) không bao giờ tự thử lại; chỉ thử lại khi đã xác minh không có video và bạn xác nhận chi phí.", "muted"))
        for i in d.get("items") or []:
            meta = " · ".join(x for x in (i.get("step"), i.get("scene_id"), "TỐN PHÍ" if i.get("costly") else "",
                                          "đã gửi" if i.get("submitted") else "", f"xác minh: {i['verified']}" if i.get("verified") else "") if x)
            rl.addWidget(label(f"#{i.get('id')} {i.get('title')} — {st(i.get('state'))}" + (f" (lần {i['attempts']})" if i.get("attempts") else "")
                               + f"\n{meta}" + (f"\n{i['note']}" if i.get("note") else ""), "error" if i.get("costly") else None))
            acts = self.board_actions(i)
            if acts:
                rl.addWidget(row(*acts))
        events = d.get("events") or []
        rl.addWidget(label(f"Sự kiện gần đây ({len(events)})", "h2"))
        rl.addWidget(label("\n".join(f"{when(e.get('at'))} · #{e.get('item_id')} {e.get('source') or ''} → {e.get('target')}  "
                                     f"{e.get('actor') or ''} {e.get('note') or ''}" for e in events), "muted"))
        rl.addStretch(1)
        return self.split(left, right)

    def board_actions(self, i):
        iid, out = int(i.get("id")), []
        b = lambda text, slot: self.pbtn(text, "manage_workflow", slot)
        if i.get("costly"):
            if i.get("state") == "Ready" or (i.get("state") == "Running" and not i.get("submitted")):
                out.append(b("Đánh dấu đã gửi", lambda: self.run(lambda: self.c("board-submitted", {"id": iid}),
                                                                "Đã ghi nhận: bạn đã tự gửi tác vụ tạo video.", lambda _r: self.render())))
            if i.get("submitted") and i.get("state") not in ("Completed", "Cancelled", "Approved") and i.get("verified") != "ok":
                out.append(b("Xác minh: có video", lambda: self._board_verify(iid, "ok")))
                out.append(b("Xác minh: không có video", lambda: self._board_verify(iid, "failed")))
            if i.get("state") == "Failed":
                out.append(b("Thử lại (tốn phí)", lambda: self._board_retry(iid, True)))
        elif i.get("state") == "Failed":
            out.append(b("Thử lại", lambda: self._board_retry(iid, False)))
        for target in i.get("actions") or []:
            if target == "Ready" and i.get("state") == "Failed":
                continue
            if i.get("costly") and target == "Running":
                continue
            out.append(b(st(target), lambda _=False, t=target: self._board_move(iid, t)))
        return out

    def _board_move(self, iid, target):
        note = ""
        if target in ("Failed", "Blocked"):
            note, ok = QInputDialog.getText(self, "Ghi chú", "Ghi chú:")
            if not ok:
                return
        self.run(lambda: self.c("board-move", {"id": iid, "target": target, "note": note or ""}), None, lambda _r: self.render())

    def _board_verify(self, iid, result):
        note, ok = QInputDialog.getText(self, "Xác minh", "Ghi chú xác minh (bạn đã kiểm tra trên nền tảng):")
        if ok:
            self.run(lambda: self.c("board-verify", {"id": iid, "result": result, "note": note or ""}), None, lambda _r: self.render())

    def _board_retry(self, iid, costly):
        if costly and not confirm(self, "Việc này TỐN PHÍ. Bạn đã xác minh trên nền tảng là KHÔNG có video và đồng ý tạo lại (phát sinh chi phí mới)?"):
            return
        self.run(lambda: self.c("board-retry", {"id": iid, "confirm": costly}), "Đã đưa lại về Sẵn sàng.", lambda _r: self.render())

    def _board_cancel(self):
        if confirm(self, "Hủy mọi việc chưa xong của dự án này?"):
            self.run(lambda: self.c("board-cancel", {"project": self.ui["project"]}), "Đã hủy.", lambda _r: self.render())

    # ------------------------------------------------------------------ 6. Sườn kịch bản
    def load_outlines(self):
        d = {"list": self.c("outlines"), "outline": None}
        o = self.ui["outline"]
        if o and o != "__new" and not o.startswith("draft:"):
            d["outline"] = self.c("outline", {"slug": o})
        return d

    def build_outlines(self, d):
        data = d["list"]
        left, ll = card()
        ll.addWidget(row(label("Thư viện sườn", "h2", wrap=False), None,
                         self.pbtn("+ Sườn mới", "edit_outline", lambda: (self.ui.__setitem__("outline", "__new"), self.render())), stretch_end=False))
        for o in data.get("outlines") or []:
            ll.addWidget(self.pick_row(f"{o.get('name')} · {o.get('genre')} · {o.get('acts')} hồi · v{o.get('version')}"
                                       + (f" · Học từ: {o['source']}" if o.get("source") else ""), o.get("slug") == self.ui["outline"],
                                       lambda _=False, s=o.get("slug"): (self.ui.__setitem__("outline", s), self.render())))
        if not data.get("outlines"):
            ll.addWidget(label("Chưa có sườn. Tạo mới hoặc trích từ đoạn chat / câu chuyện bên dưới.", "muted"))
        ll.addWidget(label("AI trích sườn", "h2"))
        ll.addWidget(label("Dán đoạn chat với Codex / Claude, câu chuyện, hoặc bản tả video. Thông tin xác thực trong văn bản bị che trước khi gửi cho engine.", "muted"))
        ex_text = textedit(height=110, placeholder="Hồi 1: ... Hồi 2: ... Hồi 3: ...")
        ex_file, ex_engine, ex_chat = line(placeholder="input/cau-chuyen.txt"), engine_combo(), QCheckBox("Mở cửa sổ trò chuyện (chat tiếp với Agent)")
        ll.addWidget(ex_text)
        form = QFormLayout()
        form.addRow("Hoặc file trong input/ (txt, md, json, srt)", ex_file)
        form.addRow("Engine", ex_engine)
        ll.addLayout(form)
        ll.addWidget(ex_chat)

        def extract():
            chat = ex_chat.isChecked()
            self.run(lambda: self.c("outline-extract", {"engine": ex_engine.currentData(), "text": ex_text.toPlainText(),
                                                        "file": ex_file.text().strip(), "chat": chat}),
                     lambda r: "Đã mở cửa sổ trò chuyện. Agent ghi sườn xong sẽ hiện ở «Bản trích chờ lưu»." if r.get("chat")
                     else "Agent đang trích sườn (chạy nền). Theo dõi ở tab Nhật ký.",
                     lambda r: (self.ui.__setitem__("task", r.get("id")), self.render()))
        ll.addWidget(row(self.pbtn("Trích sườn bằng AI", "edit_outline", extract, enabled=self.can("run_workflow"))))
        drafts = data.get("drafts") or []
        if drafts:
            ll.addWidget(label("Bản trích chờ lưu", "h2"))
            for x in drafts:
                items = [label(f"{(x.get('outline') or {}).get('name') or x.get('id')} · bản AI trích · {x.get('engine') or ''} {when(x.get('created'))}"
                               + (f"\n{x['error']}" if x.get("error") else ""), "error" if x.get("error") else None), None]
                if x.get("outline"):
                    items.append(button("Xem & lưu", slot=lambda _=False, i=x.get("id"): (self.ui.__setitem__("outline", "draft:" + i), self.render())))
                ll.addWidget(row(*items, stretch_end=False))
        ll.addStretch(1)

        right, rl = card()
        o, slug, draft_id, warnings = None, None, "", []
        sel = self.ui["outline"]
        if sel == "__new":
            o = {"name": "", "acts": [{"title": "Hồi 1", "share": 25}, {"title": "Hồi 2", "share": 50}, {"title": "Hồi 3", "share": 25}]}
        elif sel.startswith("draft:"):
            draft = next((x for x in drafts if "draft:" + str(x.get("id")) == sel), None)
            if draft:
                o, draft_id, warnings = draft.get("outline"), draft.get("id"), draft.get("warnings") or []
            else:
                rl.addWidget(label("Bản nháp không còn.", "muted"))
        elif sel:
            o, slug = d["outline"], sel
        if o:
            self.outline_editor(rl, o, slug, draft_id, warnings)
        elif not sel.startswith("draft:"):
            rl.addWidget(label("Chọn một sườn, hoặc bấm «+ Sườn mới».", "muted"))
        rl.addStretch(1)
        return self.split(left, right)

    def outline_editor(self, lay, o, slug, draft_id, warnings):
        lay.addWidget(label(o.get("name") if slug else "Bản AI trích (chưa lưu)" if draft_id else "Sườn mới", "h2"))
        if slug:
            lay.addWidget(label(f"v{o.get('version')} · {slug}", "muted"))
        warn = list(warnings) + list(o.get("warnings") or [])
        if warn:
            lay.addWidget(label(" · ".join(warn), "error"))
        f = {"name": line(o.get("name")), "genre": line(o.get("genre")), "duration": line(o.get("duration") or ""),
             "hook": line(o.get("hook")), "ending": line(o.get("ending")), "source": line((o.get("source") or {}).get("title") or ""),
             "rules": textedit("\n".join(o.get("rules") or []), 70),
             "characters": textedit("\n".join(f"{c.get('role') or ''} | {c.get('description') or ''}" for c in o.get("characters") or []), 70),
             "tags": line(", ".join(o.get("tags") or [])), "note": line(placeholder="vd: thêm hồi hậu truyện")}
        form = QFormLayout()
        for k, text in (("name", "Tên sườn"), ("genre", "Thể loại"), ("duration", "Thời lượng mục tiêu (giây)"), ("hook", "Mở đầu (hook)"),
                        ("ending", "Kết"), ("source", "Nguồn học được")):
            form.addRow(text, f[k])
        lay.addLayout(form)
        lay.addWidget(label("Các hồi", "h2"))
        acts_box = QVBoxLayout()
        lay.addLayout(acts_box)
        acts = []

        def add_act(a):
            frame = QFrame()
            frame.setObjectName("card")
            fl = QFormLayout(frame)
            w = {"title": line(a.get("title")), "share": line(a.get("share") if a.get("share") is not None else ""),
                 "purpose": line(a.get("purpose")), "events": textedit("\n".join(a.get("events") or []), 50), "frame": frame}
            fl.addRow("Tên hồi", w["title"])
            fl.addRow("Tỉ lệ thời lượng (%)", w["share"])
            fl.addRow("Mục đích", w["purpose"])
            fl.addRow("Sự kiện (mỗi dòng một)", w["events"])
            fl.addRow("", button("Bỏ hồi này", slot=lambda: (acts.remove(w), frame.deleteLater())))
            acts.append(w)
            acts_box.addWidget(frame)
        for a in o.get("acts") or []:
            add_act(a)
        lay.addWidget(row(button("+ Thêm hồi", slot=lambda: add_act({"title": f"Hồi {len(acts) + 1}"}))))
        form = QFormLayout()
        form.addRow("Luật bắt buộc (mỗi dòng một)", f["rules"])
        form.addRow("Vai nhân vật (vai | mô tả)", f["characters"])
        form.addRow("Thẻ (cách nhau dấu phẩy)", f["tags"])
        form.addRow("Ghi chú phiên bản", f["note"])
        lay.addLayout(form)

        def read():
            lines = lambda t: [s.strip() for s in t.toPlainText().split("\n") if s.strip()]

            def num(s):
                try:
                    return float(s) if "." in s else int(s)
                except ValueError:
                    return None
            chars = []
            for ln in lines(f["characters"]):
                role, _, rest = ln.partition("|")
                chars.append({"role": role.strip(), "description": rest.strip()})
            out_acts = []
            for a in acts:
                act = {"title": a["title"].text().strip(), "purpose": a["purpose"].text().strip(), "events": lines(a["events"])}
                share = num(a["share"].text().strip())
                if share:
                    act["share"] = share
                out_acts.append(act)
            src = f["source"].text().strip()
            return {"name": f["name"].text().strip(), "genre": f["genre"].text().strip(), "duration": num(f["duration"].text().strip()) or 0,
                    "hook": f["hook"].text().strip(), "ending": f["ending"].text().strip(), "source": {"title": src} if src else {},
                    "rules": lines(f["rules"]), "tags": [s.strip() for s in f["tags"].text().split(",") if s.strip()],
                    "characters": chars, "acts": out_acts}

        if draft_id:
            save = self.pbtn("Lưu vào thư viện", "edit_outline", lambda: self.run(
                lambda: self.c("outline-promote", {"draft": draft_id, "data": read()}), "Đã lưu sườn vào thư viện.",
                lambda r: (self.ui.__setitem__("outline", r.get("slug")), self.render())), primary=True)
        else:
            save = self.pbtn("Lưu phiên bản mới" if slug else "Lưu sườn", "edit_outline", lambda: self.run(
                lambda: self.c("outline-save", {"data": read(), "slug": slug or None, "note": f["note"].text()}),
                lambda r: f"Đã lưu sườn v{r.get('version')}." + (" Lưu ý: " + "; ".join(r["warnings"]) if r.get("warnings") else ""),
                lambda r: (self.ui.__setitem__("outline", r.get("slug")), self.render())), primary=True)
        btns = [save]
        if slug:
            btns.append(self.pbtn("Xóa (chuyển vào _deleted)", "edit_outline", lambda: self._outline_delete(slug), danger=True))
        lay.addWidget(row(*btns))
        if not slug:
            return
        lay.addWidget(label("Viết kịch bản mới theo sườn này", "h2"))
        lay.addWidget(label("HanaMedia gọi Claude Code / Codex trên máy bạn với sườn + kỹ năng story-outline-writer. "
                            "Kết quả dừng ở Duyệt kịch bản, không tự vào Studio.", "muted"))
        topic, chars, dur = line(), line(placeholder="Linh: cô bé chăn trâu"), QSpinBox()
        dur.setRange(10, 100000)
        dur.setValue(int(o.get("duration") or 60) if str(o.get("duration") or "").replace(".", "").isdigit() else 60)
        lang = QComboBox()
        lang.addItem("Tiếng Việt", "vi")
        lang.addItem("English", "en")
        eng, note, chat = engine_combo(), line(), QCheckBox("Mở cửa sổ trò chuyện (chat tiếp với Agent; xong bấm «Lấy kết quả» ở tab Nhật ký)")
        form = QFormLayout()
        for text, wdg in (("Chủ đề / câu chuyện mới", topic), ("Nhân vật", chars), ("Thời lượng (giây)", dur), ("Ngôn ngữ", lang),
                          ("Engine", eng), ("Ghi chú thêm", note)):
            form.addRow(text, wdg)
        lay.addLayout(form)
        lay.addWidget(chat)

        def write():
            body = {"slug": slug, "engine": eng.currentData(), "topic": topic.text(), "characters": chars.text(), "duration": dur.value(),
                    "language": lang.currentData(), "note": note.text(), "chat": chat.isChecked()}
            self.run(lambda: self.c("outline-write", body), lambda r: f"Agent đang viết dự án «{r.get('project')}». Xong sẽ dừng ở tab Duyệt kịch bản.",
                     lambda r: (self.ui.__setitem__("task", r.get("id")), setattr(self, "tab", "logs"), self.render()))
        lay.addWidget(row(self.pbtn("Viết kịch bản theo sườn", "run_workflow", write)))
        versions = o.get("versions") or []
        lay.addWidget(label(f"Phiên bản ({len(versions)})", "h2"))
        for v in versions:
            lay.addWidget(row(label(f"v{v.get('version')} · {when(v.get('at'))} · {v.get('by') or ''} {v.get('note') or ''}"), None,
                              self.pbtn("Khôi phục", "edit_outline", lambda _=False, n=v.get("version"): self.run(
                                  lambda: self.c("outline-revert", {"slug": slug, "version": int(n)}), lambda r: f"Đã khôi phục → v{r.get('version')}.",
                                  lambda _r: self.render())), stretch_end=False))

    def _outline_delete(self, slug):
        if confirm(self, "Xóa sườn này? (chuyển vào outlines/_deleted, khôi phục tay được)"):
            self.run(lambda: self.c("outline-delete", {"slug": slug}), "Đã xóa.", lambda _r: (self.ui.__setitem__("outline", ""), self.render()))

    # ------------------------------------------------------------------ 7. Duyệt kịch bản
    def load_reviews(self):
        d = {"list": self.c("reviews"), "review": None, "missing": False}
        if self.ui["review"]:
            try:
                d["review"] = self.c("review", {"file": self.ui["review"]})
            except Exception:  # noqa: BLE001 - giống bản web: chưa mở bản duyệt
                d["missing"] = True
        return d

    def build_reviews(self, d):
        data = d["list"]
        left, ll = card()
        ll.addWidget(label("Kết quả Agent", "h2"))
        ll.addWidget(label("Đang bật: mọi kịch bản phải duyệt mới vào Studio." if data.get("review_required")
                           else "Kịch bản đã mở bản duyệt phải duyệt xong mới vào Studio.", "muted"))
        for i in data.get("items") or []:
            ll.addWidget(self.pick_row(f"{i.get('name')}  {when(i.get('updated'))}", i.get("file") == self.ui["review"],
                                       lambda _=False, f=i.get("file"): (self.ui.__setitem__("review", f), self.render()),
                                       st(i.get("state")) if i.get("state") else "chưa mở duyệt"))
        if not data.get("items"):
            ll.addWidget(label("Chưa có kết quả nào trong output/.", "muted"))
        ll.addStretch(1)
        right, rl = card()
        if d["missing"]:
            rl.addWidget(label("Kết quả này chưa mở bản duyệt.", "muted"))
            rl.addWidget(row(self.pbtn("Mở bản duyệt", "edit_script", lambda: self.run(
                lambda: self.c("review-open", {"file": self.ui["review"]}), "Đã mở bản duyệt (bản Agent gốc được giữ làm v0).",
                lambda _r: self.render()), primary=True)))
        elif d["review"]:
            self.review_editor(rl, d["review"])
        else:
            rl.addWidget(label("Chọn một kết quả để mở bản duyệt.", "muted"))
        rl.addStretch(1)
        return self.split(left, right)

    @staticmethod
    def act_table_html(a):
        if not a or not a.get("rows"):
            return ""
        has_target = any(r.get("expected") is not None for r in a["rows"])
        headers = ["Hồi", "Tên", "Số cảnh", "Số giây", "Tỉ lệ"] + (["Sườn", "Lệch"] if has_target else [])
        rows = []
        for r in a["rows"]:
            cells = [esc(r.get("act")), esc(r.get("title") or ""), esc(r.get("scenes") if r.get("scenes") is not None else ""),
                     esc(r.get("seconds")), f"{esc(r.get('share'))}%"]
            if has_target:
                diff = r.get("diff") or 0
                cells += [f"{esc(r.get('expected'))}%", ("<b>" if abs(float(diff)) > 10 else "") + ("+" if float(diff) > 0 else "") + esc(diff)]
            rows.append(cells)
        out = f"<h3>Bảng tóm tắt các hồi{' · theo sườn «' + esc(a['outline']) + '»' if a.get('outline') else ''}</h3>" + html_table(headers, rows)
        out += f"<p>Tổng {esc(a.get('seconds'))} giây{' · mục tiêu ' + esc(a['target']) + ' giây' if a.get('target') else ''}. " \
               "Tool tự tính từ các cảnh của phiên bản đang xem.</p>"
        if a.get("errors"):
            out += f"<p><b>{esc(' · '.join(a['errors']))}</b></p>"
        if a.get("warnings"):
            out += f"<p>{esc(' · '.join(a['warnings']))}</p>"
        return out

    def review_editor(self, lay, v):
        file = self.ui["review"]
        editable = self.can("edit_script")
        lay.addWidget(label(f"{v.get('name')} · {st(v.get('state'))}", "h2"))
        lay.addWidget(label(f"phiên bản {v.get('version')}" + (f" · đã duyệt v{v['approved']}" if v.get("approved") is not None else ""), "muted"))
        acts = self.act_table_html(v.get("acts"))
        if acts:
            lay.addWidget(rich(acts))
        versions = v.get("versions") or []
        last = versions[-1] if versions else {}
        if last.get("summary"):
            lay.addWidget(label(f"Agent trả lời (v{last.get('v')}): {last['summary']}"))
        box, bl = card()
        bl.addWidget(label("Yêu cầu sửa kịch bản (Claude Code / Codex)", "h2"))
        rv_note = textedit(height=70, placeholder="vd: Hồi 2 ngắn lại còn 3 cảnh, thêm một cảnh đối đầu ở hồi 3, lời thoại tự nhiên hơn")
        rv_note.setEnabled(editable)
        rv_engine, rv_chat = engine_combo(), QCheckBox("mở cửa sổ chat")
        bl.addWidget(rv_note)

        def revise():
            note, chat = rv_note.toPlainText().strip(), rv_chat.isChecked()

            def after(r):
                self.ui["task"] = r.get("id")
                if not r.get("chat"):
                    self.watch_task(r.get("id"), file, "Sửa kịch bản")
            self.run(lambda: self.c("review-revise", {"file": file, "note": note, "engine": rv_engine.currentData(), "chat": chat}),
                     lambda r: "Đã mở cửa sổ chat với yêu cầu sửa. Agent ghi xong, vào Nhật ký chạy bấm «Áp dụng bản sửa»." if r.get("chat")
                     else "Agent đang sửa kịch bản (chạy nền). Xong tool tự lưu phiên bản mới.", after)
        bl.addWidget(row(label("Engine", wrap=False), rv_engine, rv_chat,
                         self.pbtn("Gửi yêu cầu sửa", "edit_script", revise, enabled=self.can("run_workflow"))))
        bl.addWidget(label("Agent đọc phiên bản đang xem (và sườn nếu có), ghi bản sửa + lời trả lời. Tool kiểm tra rồi lưu thành phiên bản mới — "
                           "bảng hồi ở trên được tính lại; bạn vẫn phải bấm Duyệt.", "muted"))
        lay.addWidget(box)
        scenes = v.get("scenes") or []
        lay.addWidget(label(f"{len(scenes)} cảnh · " + (f"{v['blocking']} lỗi chặn duyệt" if v.get("blocking") else "không có lỗi chặn")
                            + f" · {v.get('warnings')} cảnh báo. Bản Agent gốc (v0) luôn được giữ nguyên.", "error" if v.get("blocking") else "muted"))
        rw_engine, rw_chat, rw_note = engine_combo(), QCheckBox("cửa sổ chat"), line(placeholder="Ghi chú (lưu / viết lại cảnh)")
        scene_box = QVBoxLayout()
        items = []   # [{"from": i, "frame": QFrame, "fields": {...}}]

        def relayout():
            for it in items:
                scene_box.removeWidget(it["frame"])
            for it in items:
                scene_box.addWidget(it["frame"])

        def move(it, step):
            i = items.index(it)
            j = i + step
            if 0 <= j < len(items):
                items[i], items[j] = items[j], items[i]
                relayout()

        def remove(it):
            if confirm(self, "Xóa cảnh này khỏi bản duyệt? (lưu mới có hiệu lực)"):
                items.remove(it)
                it["frame"].deleteLater()

        def rewrite(n):
            def after(r):
                self.ui["task"] = r.get("id")
                if not r.get("chat"):
                    self.watch_task(r.get("id"), file, f"Viết lại cảnh {n}")
            self.run(lambda: self.c("review-rewrite", {"file": file, "scene": int(n), "note": rw_note.text(), "engine": rw_engine.currentData(),
                                                       "chat": rw_chat.isChecked()}),
                     lambda r: "Đã mở cửa sổ chat. Agent ghi xong, vào Nhật ký bấm «Áp dụng cảnh viết lại»." if r.get("chat")
                     else f"Agent đang viết lại cảnh {n}. Xong sẽ thành phiên bản mới (cần duyệt lại).", after)

        for i, s in enumerate(scenes):
            frame = QFrame()
            frame.setObjectName("card")
            fl = QVBoxLayout(frame)
            probs = s.get("problems") or {}
            it = {"from": i, "frame": frame}
            fl.addWidget(row(label(f"Cảnh {s.get('scene')}" + (f" · hồi {s.get('act')}" if s.get("act") else ""), "h2", wrap=False), None,
                             button("↑", slot=lambda _=False, it=it: move(it, -1)), button("↓", slot=lambda _=False, it=it: move(it, 1)),
                             button("Xóa", slot=lambda _=False, it=it: remove(it)),
                             self.pbtn("Agent viết lại cảnh này", "edit_script", lambda _=False, n=s.get("scene"): rewrite(n)), stretch_end=False))
            if probs.get("blocking"):
                fl.addWidget(label(" · ".join(probs["blocking"]), "error"))
            if probs.get("warnings"):
                fl.addWidget(label(" · ".join(probs["warnings"]), "muted"))
            dur = QDoubleSpinBox()
            dur.setRange(0, 100000)
            dur.setSingleStep(0.5)
            dur.setSpecialValueText(" ")
            dur.setValue(float(s["duration"]) if s.get("duration") not in (None, "") else 0)
            fields = {"title": line(s.get("title")), "duration": dur, "camera": line(s.get("camera")),
                      "description": textedit(s.get("description"), 50), "dialogue": textedit(s.get("dialogue"), 50),
                      "prompt": textedit(s.get("prompt"), 70)}
            form = QFormLayout()
            for k, text in (("title", "Tiêu đề"), ("duration", "Số giây"), ("camera", "Máy quay"), ("description", "Diễn biến"),
                            ("dialogue", "Lời thoại"), ("prompt", "Prompt (gửi nền tảng tạo video)")):
                wdg = fields[k]
                if isinstance(wdg, (QLineEdit, QPlainTextEdit)):
                    wdg.setReadOnly(not editable)
                else:
                    wdg.setEnabled(editable)
                form.addRow(text, wdg)
            fl.addLayout(form)
            it["fields"] = fields
            items.append(it)
            scene_box.addWidget(frame)

        def read_scenes():
            # bắt đầu từ cảnh gốc (giữ act, nhân vật, ghi chú…), chỉ ghi đè trường người dùng thật sự sửa
            out = []
            for n, it in enumerate(items):
                orig = {k: val for k, val in scenes[it["from"]].items() if k != "problems"}
                sc = dict(orig, _from=it["from"], scene=n + 1)
                for k, wdg in it["fields"].items():
                    before = orig.get(k)
                    if k == "duration":
                        val = wdg.value()
                        before_num = float(before) if before not in (None, "") else 0.0
                        if abs(val - before_num) > 1e-9:
                            sc[k] = val if val else None
                    else:
                        val = wdg.toPlainText() if isinstance(wdg, QPlainTextEdit) else wdg.text()
                        if str(before if before is not None else "") != val:
                            sc[k] = val
                out.append(sc)
            return out

        lay.addWidget(row(self.pbtn("Lưu phiên bản mới", "edit_script", lambda: self.run(
            lambda: self.c("review-save", {"file": file, "scenes": read_scenes(), "note": rw_note.text()}),
            lambda r: f"Đã lưu phiên bản {r.get('version')}. Cần duyệt lại.", lambda _r: self.render())),
            self.pbtn("Duyệt → cho phép vào Studio", "edit_script", lambda: self.run(
                lambda: self.c("review-approve", {"file": file}), "Đã duyệt. Quay lại Không gian Agent và bấm «Đưa vào Studio».",
                lambda _r: self.render()), primary=True)))
        lay.addWidget(row(label("Engine viết lại", wrap=False), rw_engine, rw_chat, rw_note, stretch_end=False))
        lay.addLayout(scene_box)
        lay.addWidget(label("Phiên bản", "h2"))
        diff = rich("")
        for x in versions:
            n = x.get("v")
            btns = []
            if n:
                btns.append(button(f"So với v{n - 1}", slot=lambda _=False, a=n - 1, b=n: self._diff(file, a, b, diff)))
                btns.append(button("So với bản Agent", slot=lambda _=False, b=n: self._diff(file, 0, b, diff)))
            btns.append(self.pbtn("Khôi phục", "edit_script", lambda _=False, n=n: self.run(
                lambda: self.c("review-revert", {"file": file, "version": int(n)}), lambda r: f"Đã khôi phục thành phiên bản {r.get('version')}.",
                lambda _r: self.render())))
            lay.addWidget(label(f"v{n} · {when(x.get('at'))} · {x.get('by') or ''} · {x.get('note') or ''}"
                                + (f"\nAgent: {str(x['summary'])[:300]}" if x.get("summary") else "")))
            lay.addWidget(row(*btns))
        lay.addWidget(diff)

    def _diff(self, file, a, b, target):
        def show(r):
            changes = r.get("changes") or []
            parts = [f"<h3>Khác biệt v{esc(r.get('from'))} → v{esc(r.get('to'))} ({len(changes)})</h3>"]
            for c in changes:
                kind = {"added": "thêm", "removed": "bỏ"}.get(c.get("kind"), "đổi")
                parts.append(f"<p><b>Cảnh {esc(c.get('scene'))}</b> · {kind}<br>")
                if c.get("fields"):
                    for k, val in c["fields"].items():
                        parts.append(f"<small>{esc(k)}</small>: <s>{esc(fmt(val.get('before')))}</s> → <u>{esc(fmt(val.get('after')))}</u><br>")
                else:
                    parts.append(f"<small>{esc(fmt(c.get('before') or c.get('after')))}</small>")
                parts.append("</p>")
            if not changes:
                parts.append("<p>Không khác.</p>")
            target.setText("".join(parts))
        self.run(lambda: self.c("review-diff", {"file": file, "from": int(a), "to": int(b)}), None, show)

    def watch_task(self, tid, file, text):
        """Theo dõi một tác vụ Agent chạy nền; xong thì báo + tải lại tab Duyệt kịch bản nếu đang mở đúng kịch bản."""
        def tick():
            def got(t):
                if t.get("state") == "Running":
                    QTimer.singleShot(3000, tick)
                    return
                if t.get("state") == "Completed":
                    self.toast(f"{text}: xong → phiên bản mới, cần duyệt lại.")
                elif t.get("state") != "Chat":
                    self.toast(f"{text}: không áp dụng được — {t.get('error') or 'xem Nhật ký chạy'}.", True)
                if self.tab == "reviews" and self.ui["review"] == file:
                    self.render()
            run_async(lambda: self.c("task", {"id": tid}), got, lambda _e: None)
        QTimer.singleShot(3000, tick)

    # ------------------------------------------------------------------ 8. Nhật ký
    def load_logs(self):
        d = {"logs": self.c("logs"), "task": None, "task_error": ""}
        if self.ui["task"]:
            try:
                d["task"] = self.c("task", {"id": self.ui["task"]})
            except Exception as error:  # noqa: BLE001
                d["task_error"] = str(error)
        return d

    def build_logs(self, d):
        data = d["logs"]
        left, ll = card()
        ll.addWidget(label("Tác vụ Agent (Skill Center)", "h2"))
        for t in data.get("tasks") or []:
            items = [self.pick_row(str(t.get("label")), t.get("id") == self.ui["task"],
                                   lambda _=False, i=t.get("id"): (self.ui.__setitem__("task", i), self.render()),
                                   f"{st(t.get('state'))} · {t.get('engine') or ''} {when(t.get('started'))}")]
            if t.get("state") == "Running":
                items.append(self.pbtn("Dừng", "run_workflow", lambda _=False, i=t.get("id"): self.run(
                    lambda: self.c("task-stop", {"id": i}), "Đã dừng.", lambda _r: self.render())))
            if t.get("project"):
                items.append(self.pbtn("Lấy kết quả", "run_workflow", lambda _=False, p=t.get("project"): self._collect(p)))
            if t.get("kind") == "review-revise" and t.get("chat") and t.get("file"):
                items.append(self.pbtn("Áp dụng bản sửa", "edit_script", lambda _=False, t=t: self.run(
                    lambda: self.c("review-apply-revise", {"file": t["file"], "note": t.get("note") or ""}),
                    lambda r: f"Đã áp dụng bản sửa → phiên bản {r.get('version')}. Cần duyệt lại.", lambda _r: self._to_review(t["file"]))))
            if t.get("kind") == "review-rewrite" and t.get("chat") and t.get("file"):
                items.append(self.pbtn("Áp dụng cảnh viết lại", "edit_script", lambda _=False, t=t: self.run(
                    lambda: self.c("review-apply-rewrite", {"file": t["file"], "scene": int(t.get("scene") or 0)}),
                    lambda r: f"Đã áp dụng cảnh {t.get('scene')} → phiên bản {r.get('version')}. Cần duyệt lại.",
                    lambda _r: self._to_review(t["file"]))))
            ll.addWidget(row(*items, stretch_end=False) if len(items) > 1 else items[0])
        if not data.get("tasks"):
            ll.addWidget(label("Chưa có tác vụ.", "muted"))
        ll.addWidget(label("Lần chạy workflow", "h2"))
        runs = data.get("runs") or []
        ll.addWidget(label("\n".join(f"{r.get('workflow')} · {r.get('file') or ('đang chạy' if r.get('running') else 'lần gần nhất')}  "
                                     f"{when(r.get('updated')) if r.get('updated') else (r.get('engine') or '')}" for r in runs) or "Chưa có.", "muted"))
        ll.addStretch(1)
        right, rl = card()
        t = d["task"]
        if d["task_error"]:
            rl.addWidget(label(d["task_error"], "error"))
        elif t:
            rl.addWidget(label(f"{t.get('label')} · {st(t.get('state'))}", "h2"))
            rl.addWidget(label(f"{t.get('engine')} · {'cửa sổ trò chuyện' if t.get('chat') else 'chạy nền'} · bắt đầu {when(t.get('started'))}"
                               + (f" · xong {when(t['finished'])}" if t.get("finished") else "") + (f" · {t['error']}" if t.get("error") else ""), "muted"))
            chk = t.get("check")
            if chk:
                rl.addWidget(label("Kiểm tra theo sườn: " + ("đủ hồi" if chk.get("ok") else "; ".join(chk.get("errors") or []))
                                   + (" · " + "; ".join(chk["warnings"]) if chk.get("warnings") else ""), "ok" if chk.get("ok") else "error"))
            rl.addWidget(textedit(t.get("log") or "", 260, readonly=True))
        else:
            rl.addWidget(label("Chọn một tác vụ để xem nhật ký (thông tin xác thực đã được che).", "muted"))
        rl.addWidget(label("Sổ thao tác", "h2"))
        rl.addWidget(label("\n".join(f"{when(a.get('at'))} · {a.get('actor')} {a.get('action')} {a.get('target')} {a.get('detail') or ''}"
                                     for a in data.get("audit") or []), "muted"))
        rl.addStretch(1)
        return self.split(left, right)

    def _to_review(self, file):
        self.ui["review"] = file
        self.tab = "reviews"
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
        return {"lib": lib, "skill": self.c("skill", {"id": self.ui["skill"]}) if self.ui["skill"] else None}

    def build_versions(self, d):
        w, lay = self.page()
        box, bl = card()
        sel = QComboBox()
        for s in d["lib"].get("skills") or []:
            sel.addItem(f"{s.get('id')} · v{s.get('version')}", s.get("id"))
        sel.setCurrentIndex(max(0, sel.findData(self.ui["skill"])))
        sel.currentIndexChanged.connect(lambda _i: (self.ui.__setitem__("skill", sel.currentData()), self.render()))
        bl.addWidget(row(label("Lịch sử phiên bản", "h2", wrap=False), None, sel, stretch_end=False))
        sk = d["skill"]
        if sk:
            m = sk.get("manifest") or {}
            bl.addWidget(label(f"Đang dùng: v{m.get('version')} · {st(m.get('state'))}. Khôi phục tạo phiên bản mới (tăng số cuối) và đồng bộ lại.", "muted"))
            for v in sk.get("versions") or []:
                bl.addWidget(row(label(f"v{v.get('version')} · {when(v.get('created'))} · {v.get('by') or ''} · {v.get('note') or ''}"), None,
                                 self.pbtn("Khôi phục", "rollback", lambda _=False, vid=v.get("id"): self._rollback(vid)), stretch_end=False))
            if m.get("changelog"):
                bl.addWidget(label("Changelog", "h2"))
                bl.addWidget(label("\n".join(f"v{c.get('version')} · {c.get('note')}  {c.get('date') or ''} {c.get('by') or ''}"
                                             for c in m["changelog"]), "muted"))
        else:
            bl.addWidget(label("Chưa có kỹ năng.", "muted"))
        lay.addWidget(box)
        lay.addStretch(1)
        return w

    def _rollback(self, version_id):
        if confirm(self, "Khôi phục phiên bản này? Bản hiện tại được chụp lại trước."):
            self.run(lambda: self.c("rollback", {"id": self.ui["skill"], "version_id": int(version_id)}),
                     lambda r: f"Đã khôi phục → v{(r.get('manifest') or {}).get('version')}. Đồng bộ: {sync_count(r.get('sync'))}.",
                     lambda _r: self.render())

    # ------------------------------------------------------------------ 10. Kiểm thử
    def load_testing(self):
        return {"tests": self.c("tests"), "lib": self.c("library")}

    def build_testing(self, d):
        w, lay = self.page()
        box, bl = card()
        bl.addWidget(label("Kiểm thử", "h2"))
        bl.addWidget(label(SIM_NOTE, "muted"))
        waiting = [c for c in d["lib"].get("candidates") or [] if c.get("state") in ("Draft", "Testing")]
        bl.addWidget(label(f"Bản chờ kiểm thử ({len(waiting)})", "h2"))
        for c in waiting:
            bl.addWidget(row(label(f"{c.get('skill_id')} · {c.get('note') or c.get('source')} · {st(c.get('state'))}"), None,
                             self.pbtn("Kiểm thử", "test_skill", lambda _=False, i=c.get("id"): self._test(i)),
                             button("Mở", slot=lambda _=False, i=c.get("id"): self._pick_candidate(i, "library")), stretch_end=False))
        if not waiting:
            bl.addWidget(label("Không có.", "muted"))
        bl.addWidget(label("Kết quả gần đây", "h2"))
        t = table(["Lúc", "Kỹ năng", "Loại", "Kết quả", "Chi tiết"], stretch_col=4)
        rows = [[when(x.get("created")), x.get("skill_id"), "Engine thật" if x.get("kind") == "engine" else "Giả lập",
                 "Đạt" if x.get("ok") else "Không đạt",
                 "; ".join(k.get("name") for k in (x.get("result") or {}).get("checks") or [] if not k.get("ok")) or "—"]
                for x in d["tests"].get("tests") or []]
        fill(t, rows)
        t.setMinimumHeight(min(600, 40 + 30 * len(rows)))
        bl.addWidget(t)
        lay.addWidget(box)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------ 11. Trung tâm lỗi
    def load_errors(self):
        return {"errors": self.c("errors"), "lib": self.c("library")}

    def build_errors(self, d):
        w, lay = self.page()
        data, causes = d["errors"], (self.info or {}).get("causes") or {}
        box, bl = card()
        bl.addWidget(label("Báo lỗi video → học thành luật cho kỹ năng", "h2"))
        bl.addWidget(label("Mô tả lỗi của video đã tạo. Tool tạo bản nháp có luật mới + kiểm thử hồi quy; phải kiểm thử → duyệt → phát hành "
                           "mới dùng. Không tự gửi lại tác vụ tạo video.", "muted"))
        skill, cause = QComboBox(), QComboBox()
        for s in d["lib"].get("skills") or []:
            skill.addItem(s.get("id"), s.get("id"))
        for k, v in cause_items(causes):
            cause.addItem(v, k)
        scene, video, rule, text = line(), line(), line(placeholder="Để trống nếu muốn nhờ AI viết"), textedit(height=70)
        form = QFormLayout()
        for t, wdg in (("Kỹ năng", skill), ("Nguyên nhân", cause), ("Scene ID", scene), ("Video / dự án", video), ("Luật rút ra", rule),
                       ("Mô tả lỗi", text)):
            form.addRow(t, wdg)
        bl.addLayout(form)
        bl.addWidget(row(self.pbtn("Tạo bản nháp sửa kỹ năng", "report_error", lambda: self.run(
            lambda: self.c("error-report", {"skill_id": skill.currentData(), "cause": cause.currentData(), "description": text.toPlainText(),
                                            "video": video.text(), "scene_id": scene.text(), "rule": rule.text()}),
            "Đã tạo bản nháp. Kiểm thử → duyệt → phát hành để áp dụng.", lambda _r: self.render()))))
        lay.addWidget(box)
        reports = data.get("reports") or []
        box, bl = card()
        bl.addWidget(label(f"Báo cáo lỗi ({len(reports)})", "h2"))
        for r in reports:
            bl.addWidget(label(f"{r.get('skill_id')} · {dict(cause_items(causes)).get(r.get('cause'), r.get('cause'))}  {when(r.get('at'))} {r.get('scene_id') or ''}\n"
                               f"{r.get('description') or ''}"))
            if r.get("candidate"):
                eng = engine_combo()
                cid = r["candidate"]
                bl.addWidget(row(button("Mở bản nháp", slot=lambda _=False, i=cid: self._pick_candidate(i, "library")), eng,
                                 self.pbtn("Nhờ AI viết luật", "edit_draft", lambda _=False, i=cid, e=eng: self.run(
                                     lambda: self.c("learning-ai", {"id": i, "engine": e.currentData()}),
                                     "Agent đang viết luật vào bản nháp (chỉ sửa khu chờ). Theo dõi ở Nhật ký."))))
        if not reports:
            bl.addWidget(label("Chưa có.", "muted"))
        lay.addWidget(box)
        box, bl = card()
        bl.addWidget(label("Việc lỗi / bị chặn", "h2"))
        n = 0
        for i in data.get("failed_items") or []:
            bl.addWidget(label(f"#{i.get('id')} {i.get('project')} · {i.get('title')}{' · TỐN PHÍ' if i.get('costly') else ''} · {st(i.get('state'))}"))
            n += 1
        for t in data.get("failed_tasks") or []:
            bl.addWidget(label(f"{t.get('label')} {t.get('error') or ''} · {st(t.get('state'))}"))
            n += 1
        for s in data.get("skill_errors") or []:
            bl.addWidget(label(f"{s.get('id')} · {'; '.join(s.get('errors') or [])} · manifest", "error"))
            n += 1
        for c in data.get("conflicts") or []:
            bl.addWidget(row(label(f"Xung đột đồng bộ: {c.get('workflow')}/{c.get('skill')} → {c.get('target')}"), None,
                             button("Xử lý", slot=lambda: (setattr(self, "tab", "installer"), self.render())), stretch_end=False))
            n += 1
        for r in data.get("requests") or []:
            bl.addWidget(label(f"[{r.get('workflow')}] {str(r.get('text') or '')[:300]}", "muted"))
            n += 1
        if not n:
            bl.addWidget(label("Không có.", "muted"))
        lay.addWidget(box)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------ 12. Phân quyền
    def load_permissions(self):
        return self.c("permissions")

    def build_permissions(self, d):
        w, lay = self.page()
        box, bl = card()
        bl.addWidget(label("Phân quyền", "h2"))
        bl.addWidget(label("Kiểm ở backend cho mọi thao tác. Duyệt, phát hành, khôi phục, xử lý xung đột, cài engine và sửa phân quyền luôn "
                           "chỉ dành cho Super Admin (chủ máy).", "muted"))
        roles = list((d.get("roles") or {}).keys())
        owner = self.can("manage_permissions")
        owner_only = d.get("owner_only") or []
        t = table(["Quyền"] + [d["roles"][r] for r in roles], stretch_col=0)
        checks, rows = [], []
        for a, text in (d.get("actions") or {}).items():
            cells = [text + (" (chỉ Super Admin)" if a in owner_only else "")]
            for r in roles:
                chk = QCheckBox()
                chk.setChecked(a in ((d.get("matrix") or {}).get(r) or []))
                chk.setEnabled(owner and r != "super_admin" and a not in owner_only)
                checks.append((r, a, chk))
                cells.append(chk)
            rows.append(cells)
        fill(t, rows)
        t.setMinimumHeight(min(900, 40 + 30 * len(rows)))
        bl.addWidget(t)

        def save():
            matrix = {}
            for r, a, chk in checks:
                if chk.isChecked():
                    matrix.setdefault(r, []).append(a)
            self.run(lambda: self.c("permissions-save", {"matrix": matrix}), "Đã lưu phân quyền.", lambda _r: self.load())
        bl.addWidget(row(self.pbtn("Lưu phân quyền", "manage_permissions", save, primary=True)))
        lay.addWidget(box)
        lay.addStretch(1)
        return w
