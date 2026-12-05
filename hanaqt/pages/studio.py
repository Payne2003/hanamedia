"""Studio · Video Queue (studioView + jobView của bản web): hàng đợi Muse / Veo và khung tạo video."""
import re
import time
import uuid

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QCursor, QDesktopServices, QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHeaderView,
                               QHBoxLayout, QLabel, QLineEdit, QMenu, QPlainTextEdit, QProgressBar, QPushButton,
                               QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from .. import icons
from ..api import run_async
from ..base import Page, scroll
from ..settings_store import prefs
from ..visuals import ImagePicker, SceneArt, load_pixmap
from ..widgets import (colors, Pill, Segmented, StatCard, Switch, button, confirm, field, fill, hline, label, note,
                       page_header, row, section, set_icon, stat_row, switch_row, table, themed)

STATUS = {"waiting": "Chờ", "running": "Đang chạy", "done": "Xong", "error": "Lỗi"}
VEO_STAGES = {"waiting": "Đang chờ", "preparing": "Đang chuẩn bị", "submitted": "Đang tạo", "done": "Đã tải",
              "error": "Lỗi", "uncertain": "Chưa rõ kết quả"}
ASPECTS = [("16:9", "16:9 Ngang"), ("9:16", "9:16 Dọc"), ("1:1", "1:1 Vuông"), ("4:3", "4:3"), ("3:4", "3:4"), ("", "Để Muse tự chọn")]
DURATIONS = [("10", "10 giây"), ("8", "8 giây"), ("6", "6 giây"), ("5", "5 giây"), ("4", "4 giây"), ("3", "3 giây"),
             ("2", "2 giây"), ("", "Để Muse tự chọn")]
RESOLUTIONS = [("4K", "4K Ultra HD"), ("1080p", "1080p Full HD"), ("720p", "720p HD"), ("", "Giữ nguyên của Muse")]


def combo(items, current=None):
    c = QComboBox()
    for value, text in items:
        c.addItem(text, value)
    if current is not None:
        i = c.findData(current)
        if i >= 0:
            c.setCurrentIndex(i)
    return c


def post_label(p):
    if not p:
        return ""
    if p == "running":
        return "⏳ đang nâng"
    if p.startswith("upscaled:"):
        return "✓ đã nâng " + p[9:]
    if p.startswith("ok:"):
        return "✓ đủ " + p[3:]
    if p.startswith("error:"):
        return "⚠ lỗi nâng"
    return ""


def job_progress(job, now=None):
    """Cùng công thức với jobProgress() của web/app.js."""
    now = now or time.time()
    if job.get("status") == "done":
        return 100
    progress = int(float(job.get("progress") or 0))
    if job.get("status") != "running":
        return progress
    if job.get("phase") == "Muse đang tạo video":
        elapsed = max(0, now - float(job.get("updated") or now))
        return min(90, max(progress, 20 + int(elapsed * .2)))
    return min(99, progress)


def split_prompts(text, mode):
    if mode == "blank":
        parts = re.split(r"\r?\n\s*\r?\n", text)
    elif mode == "custom":
        parts = re.split(r"^\s*---\s*$", text, flags=re.M)
    else:
        parts = re.split(r"\r?\n", text)
    return [p.strip() for p in parts if p.strip()]


def ordered_prompts(jobs):
    first = {}
    for j in jobs:
        t = float(j.get("created") or 0)
        if j.get("batch") not in first or t < first[j.get("batch")]:
            first[j.get("batch")] = t
    jobs = sorted(jobs, key=lambda j: (first.get(j.get("batch"), 0), str(j.get("batch")), float(j.get("ordinal") or 0),
                                       float(j.get("created") or 0)))
    return [str(j.get("prompt") or "").strip() for j in jobs if str(j.get("prompt") or "").strip()]


SCENE_ICONS = {"waiting": "clock", "running": "zap", "done": "check", "error": "alert"}
PILL_KIND = {"waiting": "muted", "running": "accent", "done": "ok", "error": "danger", "uncertain": "warn"}
PAGE_SIZE = 12


def scene_label(job, index):
    sid = job.get("scene_id")
    if sid:
        text = str(sid)
        return text.upper() if text.lower().startswith("scene") else f"SCENE {text}"
    return f"SCENE {index:03d}"


def short_prompt(text, n=64):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"



def _mid(widget, stretch=False):
    """Ô bảng: widget nằm giữa theo chiều dọc, giữ kích thước tự nhiên (không bị kéo cao theo dòng)."""
    holder = QWidget()
    h = QHBoxLayout(holder)
    h.setContentsMargins(8, 0, 8, 0)
    if stretch:
        h.addWidget(widget, 1, Qt.AlignVCenter)
    else:
        h.addWidget(widget, 0, Qt.AlignVCenter)
        h.addStretch(1)
    return holder

class JobCard(QFrame):
    """Thẻ một cảnh trong lưới hàng đợi."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.job = None
        self.setObjectName("jobCard")
        self.setFixedHeight(224)
        self.setMinimumWidth(230)
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(0)
        self.art = SceneArt(113)
        lay.addWidget(self.art)
        self.check = QCheckBox(self.art)
        self.check.move(10, 9)
        self.check.toggled.connect(self._toggled)
        body = QVBoxLayout()
        body.setContentsMargins(11, 10, 11, 8)
        body.setSpacing(4)
        top = QHBoxLayout()
        self.title = label("", "h3", wrap=False)
        self.pill = Pill("", "muted")
        top.addWidget(self.title, 1)
        top.addWidget(self.pill)
        body.addLayout(top)
        self.sub = label("", "small", wrap=False)
        body.addWidget(self.sub)
        body.addStretch(1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        body.addWidget(self.bar)
        foot = QHBoxLayout()
        self.spec = label("", "small", wrap=False)
        foot.addWidget(self.spec, 1)
        self.more = QToolButton()
        self.more.setObjectName("topIcon")
        self.more.setPopupMode(QToolButton.InstantPopup)
        self.more.setMenu(QMenu(self.more))
        self.more.setCursor(Qt.PointingHandCursor)
        foot.addWidget(self.more)
        body.addLayout(foot)
        lay.addLayout(body, 1)

    def _toggled(self, on):
        if self.job:
            self.page._select(self.job["id"], on)

    def _sync_check(self, hover=False):
        self.check.setVisible(bool(getattr(self, "selectable", False)) and
                              (hover or self.underMouse() or bool(self.page.selected)))

    def enterEvent(self, event):
        self._sync_check(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._sync_check(False)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.job:
            self.page.open_detail(self.job)
        super().mouseReleaseEvent(event)

    def show_job(self, job, index, selectable, selected, veo):
        self.job = job
        status = job.get("status")
        group = job["_group"]
        done = status == "done"
        aspect = job.get("aspect") or ""
        duration = "8s" if veo else (f"{job['duration']}s" if job.get("duration") else "")
        scene = scene_label(job, index) + (f" · {duration}" if duration else "")
        if veo:
            text = VEO_STAGES.get(status, status)
            progress = 100 if done else (50 if group == "running" else 0)
            title = short_prompt(job.get("prompt"), 40)
            sub = " · ".join(x for x in (job.get("model"), "Google Flow" if (job.get("provider") or "chrome") == "chrome" else "Google API") if x)
        else:
            text = STATUS.get(status, status)
            progress = job_progress(job)
            title = job.get("name") or short_prompt(job.get("prompt"), 40)
            if status == "error":
                sub = job.get("error") or "Dừng khi gặp lỗi"
            elif status == "running":
                sub = job.get("phase") or short_prompt(job.get("prompt"))
            else:
                sub = short_prompt(job.get("prompt"))
        kind = PILL_KIND.get("uncertain" if status == "uncertain" else group, "muted")
        self.art.set("art" if done else "status", seed=job.get("id"), status_icon=SCENE_ICONS.get(group, "clock"),
                     status_text=text, caption=scene, badge=aspect if done else "", play=done)
        self.title.setText(title)
        self.title.setToolTip(job.get("prompt") or "")
        self.pill.set(text, kind)
        self.sub.setText(sub)
        self.sub.setToolTip(sub)
        self.bar.setValue(progress)
        self.bar.setProperty("kind", "ok" if done else "")
        self.bar.style().unpolish(self.bar)
        self.bar.style().polish(self.bar)
        res = "" if veo else (job.get("resolution") or "")
        post = post_label(job.get("post_status")) if done and job.get("resolution") and not veo else ""
        self.spec.setText(" · ".join(x for x in (res, duration, post) if x) or aspect)
        self.check.blockSignals(True)
        self.check.setChecked(selected)
        self.check.setEnabled(selectable)
        self.selectable = selectable
        self._sync_check()
        self.check.blockSignals(False)
        self.page.fill_menu(self.more.menu(), job)
        name = "download" if done else "more"
        set_icon(self.more, "download" if name == "download" else "more-h", "muted", size=15)


class StudioPage(Page):
    key = "studio"
    title = "Studio · Video Queue"

    def __init__(self, window):
        super().__init__(window)
        self.provider = "muse"
        self.filter = "all"
        self.view_mode = prefs.get("hq-studio-view", "grid") or "grid"
        self.page_index = 0
        self.veo = {"jobs": [], "running": False}
        self.visible = []
        self.selected = set()
        self.busy = False
        self.parallel_max = 0
        self.pending_batch = prefs.get_json("huy-runner-pending")
        saved = prefs.get_json("hana-video-settings") or {}
        self.fixed = [c for c in saved.get("fixed") or [] if isinstance(c, dict) and c.get("token")][:10]
        self.prompt_images = {}   # index -> {"prompt": str, "assets": [{token,name}]}
        self.cards = []
        self.live = set()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.views = QStackedWidget()
        outer.addWidget(self.views)
        queue_view = QWidget()
        queue_view.setObjectName("pageInner")
        self.views.addWidget(queue_view)
        self.detail = PromptStudio(self)
        self.views.addWidget(self.detail)

        root = QVBoxLayout(queue_view)
        root.setContentsMargins(28, 30, 28, 12)
        root.setSpacing(16)

        # ---- đầu trang ----
        self.folder_btn = button("Thư mục kết quả", icon="folder", slot=self.open_or_pick_folder)
        self.header = page_header("Workspace / Production", "Studio · Muse",
                                  "Tạo video từ prompt & ảnh tham chiếu, tự động quản lý từng cảnh.",
                                  [self.folder_btn, button("Cài đặt", icon="settings", slot=lambda: self.window.show_page("settings"))])
        root.addWidget(self.header)
        self.provider_tabs = Segmented([("muse", "Muse"), ("veo", "Veo 3")])
        self.provider_tabs.changed.connect(self.set_provider)
        self.project_pill = Pill("", "accent")
        self.engine_pill = Pill("", "ok")
        bar = QHBoxLayout()
        bar.addWidget(self.provider_tabs)
        bar.addStretch(1)
        bar.addWidget(self.project_pill)
        bar.addWidget(self.engine_pill)
        root.addLayout(bar)

        self.st_total = StatCard("layers", "Tổng tác vụ", "0", "Trong hàng đợi")
        self.st_running = StatCard("zap", "Đang chạy", "0", "Tự động điều phối")
        self.st_done = StatCard("check", "Video đã xong", "0", "Sẵn sàng tải")
        self.st_error = StatCard("alert", "Cần kiểm tra", "0", "Xem lỗi / kết quả")
        root.addWidget(stat_row(self.st_total, self.st_running, self.st_done, self.st_error))

        main = QHBoxLayout()
        main.setSpacing(16)
        root.addLayout(main, 1)

        # ---- hàng đợi ----
        left = QVBoxLayout()
        left.setSpacing(10)
        head = QHBoxLayout()
        self.heading = label("Hàng đợi", "h1", wrap=False)
        self.heading.setTextFormat(Qt.RichText)
        self.heading_count = self.heading
        self.copy_btn = button("Sao chép tất cả", icon="copy", slot=self.copy_all)
        self.pause_btn = button("Dừng nhận mới", icon="pause", slot=self.pause)
        self.run_btn = button("Chạy", primary=True, icon="play", slot=self.run)
        head.addWidget(self.heading)
        head.addStretch(1)
        for b in (self.copy_btn, self.pause_btn, self.run_btn):
            head.addWidget(b)
        left.addLayout(head)
        frow = QHBoxLayout()
        self.filters = Segmented([("all", "Tất cả"), ("waiting", "Chờ"), ("running", "Đang chạy"), ("done", "Xong"), ("error", "Lỗi")])
        self.filters.changed.connect(self.set_filter)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm prompt…")
        self.search.setFixedWidth(160)
        themed(self.search, lambda c: self._search_icon(c))
        self.search.textChanged.connect(lambda: (self._reset_page(), self.render()))
        frow.addWidget(self.filters)
        frow.addStretch(1)
        frow.addWidget(self.search)
        left.addLayout(frow)
        srow = QHBoxLayout()
        self.select_all = QCheckBox("Chọn tất cả")
        self.select_all.clicked.connect(self.toggle_all)
        self.delete_btn = button("Xóa (0)", icon="trash", slot=self.delete_selected)
        self.delete_btn.setProperty("small", True)
        self.grid_btn = QToolButton()
        self.list_btn = QToolButton()
        for b, mode, ic in ((self.grid_btn, "grid", "grid"), (self.list_btn, "list", "list")):
            b.setObjectName("viewToggle")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            set_icon(b, ic, "muted", "accent_fg", 16)
            b.clicked.connect(lambda _=False, m=mode: self.set_view(m))
        srow.addWidget(self.select_all)
        srow.addWidget(self.delete_btn)
        srow.addStretch(1)
        srow.addWidget(self.grid_btn)
        srow.addWidget(self.list_btn)
        left.addLayout(srow)

        self.warn_note = note("", "warn", "alert")
        self.warn_note.hide()
        left.addWidget(self.warn_note)
        self.queue_stack = QStackedWidget()
        grid_host = QWidget()
        self.grid = QGridLayout(grid_host)
        self.grid.setContentsMargins(0, 0, 4, 0)
        self.grid.setSpacing(13)
        self.grid.setAlignment(Qt.AlignTop)
        self.grid_area = scroll(grid_host)
        self.empty = label("Hàng đợi trống. Nhập prompt ở khung Tạo video bên phải.", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.grid.addWidget(self.empty, 0, 0, 1, 3)
        self.queue_stack.addWidget(self.grid_area)
        self.table = table(["", "#", "Trạng thái", "Tiến độ", "Prompt", "Tài khoản", "Thao tác"], stretch_col=4)
        # Prompt dài: một dòng, cắt "…" (không để mỗi dòng cao vọt và ô trạng thái bị kéo dài theo)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.table.verticalHeader().setDefaultSectionSize(52)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.open_row(r))
        self.queue_stack.addWidget(self.table)
        left.addWidget(self.queue_stack, 1)
        foot = QHBoxLayout()
        self.shown = label("", "small", wrap=False)
        self.pager = label("", "small", wrap=False)
        self.prev_btn = QToolButton()
        self.next_btn = QToolButton()
        for b, ic, step in ((self.prev_btn, "chevron-left", -1), (self.next_btn, "chevron-right", 1)):
            b.setObjectName("topIcon")
            set_icon(b, ic, "muted", size=14)
            b.clicked.connect(lambda _=False, s=step: self.turn_page(s))
        foot.addWidget(self.shown, 1)
        foot.addWidget(self.pager)
        foot.addWidget(self.prev_btn)
        foot.addWidget(self.next_btn)
        left.addLayout(foot)
        main.addLayout(left, 1)

        # ---- khung tạo video ----
        panel = QFrame()
        panel.setObjectName("section")
        panel.setProperty("compose", True)
        panel.setFixedWidth(330)
        compose = QFrame()
        compose.setObjectName("compose")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(0, 0, 0, 0)
        cwrap = QVBoxLayout(compose)
        cwrap.setContentsMargins(0, 0, 0, 0)
        cwrap.setSpacing(0)
        pl.addWidget(compose)
        inner = QWidget()
        cl = QVBoxLayout(inner)
        cl.setContentsMargins(14, 14, 14, 6)
        cl.setSpacing(6)
        area = scroll(inner)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        cwrap.addWidget(area, 1)
        top = QHBoxLayout()
        self.compose_title = label("Tạo video", "h2", wrap=False)
        top.addWidget(self.compose_title, 1)
        imp = button("Nhập tệp", icon="upload", slot=self.import_file)
        imp.setProperty("small", True)
        top.addWidget(imp)
        cl.addLayout(top)
        self.mode_tabs = Segmented([("text", "Prompt → video"), ("image", "Ảnh → video")])
        self.mode_tabs.changed.connect(lambda _k: self._mode_changed())
        self.veo_tabs = Segmented([("flow", "Google Flow")])
        self.veo_tabs.hide()
        cl.addWidget(self.mode_tabs)
        cl.addWidget(self.veo_tabs)
        self.count = label("Prompt · 0 tác vụ", "fieldLabel", wrap=False)
        cl.addWidget(self.count)
        self.prompts = QPlainTextEdit()
        self.prompts.setPlaceholderText("Mỗi dòng là một prompt. Viết mô tả video bạn muốn tạo…")
        self.prompts.setPlainText(prefs.get("huy-runner-draft", ""))
        self.prompts.setFixedHeight(58)
        self.prompts.textChanged.connect(self.count_prompts)
        cl.addWidget(self.prompts)

        # gắn ảnh riêng từng prompt (Ảnh → video)
        self.image_box = QWidget()
        ib = QVBoxLayout(self.image_box)
        ib.setContentsMargins(0, 0, 0, 0)
        ib.setSpacing(5)
        self.image_prompt = QComboBox()
        self.image_prompt.currentIndexChanged.connect(self.render_assignments)
        pick = button("Chọn ảnh", icon="image", slot=self.pick_prompt_images)
        ib.addWidget(field("Ảnh cho prompt", self.image_prompt))
        self.assigned = label("", "small")
        ib.addWidget(row(pick, None, stretch_end=False))
        ib.addWidget(self.assigned)
        self.image_box.hide()
        cl.addWidget(self.image_box)

        self.separator = combo([("line", "Mỗi dòng một prompt"), ("blank", "Dòng trống"), ("custom", "---")])
        self.separator.currentIndexChanged.connect(self.count_prompts)
        cl.addWidget(field("Ký tự ngăn cách", self.separator))
        cl.addWidget(hline())
        cl.addWidget(label("THIẾT LẬP VIDEO", "groupLabel", wrap=False))

        # Muse
        self.muse_box = QWidget()
        mg = QGridLayout(self.muse_box)
        mg.setContentsMargins(0, 0, 0, 0)
        mg.setHorizontalSpacing(10)
        mg.setVerticalSpacing(6)
        self.v_aspect = combo(ASPECTS, saved.get("aspect", "16:9"))
        self.v_duration = combo(DURATIONS, str(saved.get("duration") or "10") if saved.get("duration") != 0 else "")
        self.v_resolution = combo(RESOLUTIONS, saved.get("resolution", "1080p"))
        self.v_account = QComboBox()
        self.v_account.addItem("Xoay vòng nick", None)
        self.v_project = QLineEdit(saved.get("folder", ""))
        self.v_project.setMaxLength(80)
        self.v_project.setPlaceholderText("Trống = tự đặt theo ngày giờ")
        self.v_stitch = Switch(checked=bool(saved.get("stitch")))
        mg.addWidget(field("Tỉ lệ khung", self.v_aspect), 0, 0)
        mg.addWidget(field("Thời lượng", self.v_duration), 0, 1)
        mg.addWidget(field("Độ phân giải", self.v_resolution), 1, 0)
        mg.addWidget(field("Nick Muse", self.v_account), 1, 1)
        mg.addWidget(field("Tên dự án", self.v_project), 2, 0, 1, 2)
        mg.addWidget(switch_row("Tự ghép thành video dài", self.v_stitch), 3, 0, 1, 2)
        chars = QHBoxLayout()
        chars.addWidget(label("Ảnh nhân vật cố định", wrap=False), 1)
        add_char = button("+ Nhân vật", slot=self.pick_fixed)
        add_char.setProperty("small", True)
        chars.addWidget(add_char)
        mg.addLayout(chars, 4, 0, 1, 2)
        self.fixed_tile = QFrame()
        self.fixed_tile.setObjectName("tile")
        ft = QHBoxLayout(self.fixed_tile)
        ft.setContentsMargins(10, 8, 8, 8)
        ft.setSpacing(10)
        fic = QLabel()
        fic.setFixedSize(30, 30)
        fic.setAlignment(Qt.AlignCenter)
        themed(fic, lambda c: fic.setPixmap(icons.pixmap("image", c["accent_fg"], 18)))
        ft.addWidget(fic)
        fcol = QVBoxLayout()
        fcol.setSpacing(0)
        self.fixed_name = label("", "h3")
        self.fixed_sub = label("", "small")
        fcol.addWidget(self.fixed_name)
        fcol.addWidget(self.fixed_sub)
        ft.addLayout(fcol, 1)
        self.fixed_clear = QToolButton()
        self.fixed_clear.setObjectName("topIcon")
        self.fixed_clear.setToolTip("Bỏ tất cả ảnh nhân vật cố định")
        set_icon(self.fixed_clear, "x", "muted", size=14)
        self.fixed_clear.clicked.connect(self.clear_fixed)
        ft.addWidget(self.fixed_clear)
        mg.addWidget(self.fixed_tile, 5, 0, 1, 2)
        self.parallel = QComboBox()
        mg.addWidget(field("Số luồng", self.parallel), 6, 0, 1, 2)
        self.cost = QDoubleSpinBox()
        self.cost.setRange(0.01, 100000)
        self.cost.setValue(1)
        self.operation = combo([("auto", "Tự gửi & tải"), ("assisted", "Điền sẵn để tôi gửi")])
        # Không có trong ảnh thiết kế nhưng là chức năng thật (credit, cách gửi, Chrome ẩn): giữ, thu gọn dưới "Tùy chọn nâng cao".
        self.advanced_btn = QPushButton("Tùy chọn nâng cao")
        self.advanced_btn.setProperty("ghost", True)
        self.advanced_btn.setCheckable(True)
        self.advanced_btn.setCursor(Qt.PointingHandCursor)
        set_icon(self.advanced_btn, "chevron-right", "muted", size=12)
        self.advanced = QWidget()
        ag = QGridLayout(self.advanced)
        ag.setContentsMargins(0, 0, 0, 0)
        ag.setHorizontalSpacing(10)
        ag.setVerticalSpacing(6)
        ag.addWidget(field("Credit / video", self.cost), 0, 0)
        ag.addWidget(field("Cách chạy", self.operation), 0, 1)
        self.headless = Switch()
        ag.addWidget(switch_row("Chạy ẩn cửa sổ Chrome", self.headless), 1, 0, 1, 2)
        self.advanced.hide()
        self.advanced_btn.toggled.connect(lambda on: (self.advanced.setVisible(on), set_icon(
            self.advanced_btn, "chevron-down" if on else "chevron-right", "muted", size=12)))
        mg.addWidget(self.advanced_btn, 7, 0, 1, 2, Qt.AlignLeft)
        mg.addWidget(self.advanced, 8, 0, 1, 2)
        cl.addWidget(self.muse_box)
        for w in (self.v_aspect, self.v_duration, self.v_resolution, self.v_account):
            w.currentIndexChanged.connect(self.save_video_settings)
        self.v_stitch.toggled.connect(self.save_video_settings)
        self.v_project.editingFinished.connect(self.save_video_settings)

        # Veo 3
        self.veo_box = QWidget()
        vg = QGridLayout(self.veo_box)
        vg.setContentsMargins(0, 0, 0, 0)
        vg.setHorizontalSpacing(10)
        vg.setVerticalSpacing(7)
        self.veo_aspect = combo([("16:9", "16:9 Ngang"), ("9:16", "9:16 Dọc")])
        veo_duration = combo([("8", "8 giây")])
        veo_duration.setEnabled(False)
        self.veo_model = combo([(m, m.replace(" - ", " – ")) for m in ("Veo 3.1 - Fast", "Veo 3.1 - Quality", "Veo 3.1 - Lite")])
        self.veo_method = combo([("chrome", "Google Flow · Chrome"), ("api", "Google API key")])
        self.veo_method.setEnabled(False)
        self.veo_method.setToolTip("Đổi phương thức trong Cài đặt › Veo 3 & Google Flow.")
        vg.addWidget(field("Tỉ lệ khung", self.veo_aspect), 0, 0)
        vg.addWidget(field("Thời lượng", veo_duration), 0, 1)
        vg.addWidget(field("Mô hình Veo", self.veo_model), 1, 0, 1, 2)
        vg.addWidget(field("Phương thức", self.veo_method), 2, 0, 1, 2)
        vg.addWidget(note("Kết quả chưa rõ sẽ không tự gửi lại.", "muted", "shield"), 3, 0, 1, 2)
        self.veo_box.hide()
        cl.addWidget(self.veo_box)
        cl.addStretch(1)
        self.create_btn = button("Chạy ngay", primary=True, icon="zap", slot=lambda: self.add_jobs(True))
        self.add_btn = button("Chỉ thêm vào hàng đợi", icon="plus", slot=lambda: self.add_jobs(False))
        actions = QVBoxLayout()
        actions.setContentsMargins(14, 6, 14, 14)
        actions.setSpacing(7)
        actions.addWidget(self.create_btn)
        actions.addWidget(self.add_btn)
        cwrap.addLayout(actions)
        main.addWidget(panel)
        for c in inner.findChildren(QComboBox):
            c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(6)
        inner.setMinimumWidth(0)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.veo_timer = QTimer(self, interval=2500, timeout=self.load_veo)
        self.set_view(self.view_mode)
        self.render_fixed()
        self.count_prompts()

    def _search_icon(self, c):
        for a in self.search.actions():
            self.search.removeAction(a)
        self.search.addAction(QIcon(icons.pixmap("search", c["muted"], 14)), QLineEdit.LeadingPosition)

    # ---- trạng thái ----
    def on_state(self, state):
        super().on_state(state)
        engine = state.get("engine") or {}
        self.folder_btn.setToolTip(engine.get("output_folder") or "Chưa chọn thư mục lưu")
        self._hardware(engine)
        self._accounts(state.get("accounts") or [])
        if self.provider == "muse":
            self.render()
        if self.views.currentWidget() is self.detail:
            self.detail.on_state(state)

    def _hardware(self, engine):
        hw = engine.get("hardware")
        if not hw:
            return
        mx = int(engine.get("max_parallel") or 1)
        if mx != self.parallel_max:
            prev = self.parallel.currentData() or 0
            first = not self.parallel_max
            self.parallel_max = mx
            self.parallel.clear()
            for i in range(1, mx + 1):
                self.parallel.addItem(f"{i} tài khoản đồng thời", i)
            self.parallel.setCurrentIndex((mx if first else min(prev or mx, mx)) - 1)
        ram = f"RAM {hw.get('ram_gb')} GB" if hw.get("ram_gb") else "RAM ?"
        gpu = f", GPU {hw['gpu']}" if hw.get("gpu") else ""
        self.parallel.setToolTip(f"Máy này: {ram}, CPU {hw.get('cores')} nhân{gpu} → tối đa {mx} luồng.")

    def _accounts(self, accounts):
        current = self.v_account.currentData()
        wanted = [(None, "Xoay vòng nick")] + [(a["id"], f"Tài khoản {i + 1} · {a.get('email', '')}") for i, a in enumerate(accounts)]
        if [self.v_account.itemData(i) for i in range(self.v_account.count())] != [w[0] for w in wanted]:
            self.v_account.blockSignals(True)
            self.v_account.clear()
            for value, text in wanted:
                self.v_account.addItem(text, value)
            saved = (prefs.get_json("hana-video-settings") or {}).get("account_id")
            i = self.v_account.findData(current or saved)
            self.v_account.setCurrentIndex(max(0, i))
            self.v_account.blockSignals(False)

    def on_show(self):
        super().on_show()
        if self.views.currentWidget() is self.detail:
            self.window.crumb_now.setText("Prompt Studio")
        if self.provider == "veo":
            self.load_veo()
            self.veo_timer.start()

    def on_hide(self):
        super().on_hide()
        self.veo_timer.stop()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.view_mode == "grid" and self.state is not None:
            self._layout_cards()

    # ---- điều khiển ----
    def set_provider(self, provider):
        self.provider = provider
        self.provider_tabs.set_current(provider)
        self.selected.clear()
        self.set_filter("all")
        veo = provider == "veo"
        self.header.title.setText("Studio · Veo 3" if veo else "Studio · Muse")
        self.header.subtitle.setText("Google Flow / API · 8 giây mỗi cảnh" if veo else
                                     "Tạo video từ prompt & ảnh tham chiếu, tự động quản lý từng cảnh.")
        self.veo_box.setVisible(veo)
        self.veo_tabs.setVisible(veo)
        self.muse_box.setVisible(not veo)
        self.mode_tabs.setVisible(not veo)
        self._mode_changed()
        if veo:
            self.load_veo()
            self.veo_timer.start()
        else:
            self.veo_timer.stop()
            self.render()

    def _mode_changed(self):
        image = self.provider == "muse" and self.mode_tabs.current() == "image"
        self.image_box.setVisible(image)
        self.compose_title.setText("Ảnh → video" if image else "Tạo video")
        self.render_assignments()

    def set_filter(self, key):
        self.filter = key
        self.filters.set_current(key)
        self._reset_page()
        self.render()

    def set_view(self, mode):
        self.view_mode = mode
        prefs.set("hq-studio-view", mode)
        self.grid_btn.setChecked(mode == "grid")
        self.list_btn.setChecked(mode == "list")
        self.queue_stack.setCurrentIndex(0 if mode == "grid" else 1)
        self.render()

    def _reset_page(self):
        self.page_index = 0

    def turn_page(self, step):
        self.page_index = max(0, self.page_index + step)
        self.render()

    def count_prompts(self):
        n = len(split_prompts(self.prompts.toPlainText(), self.separator.currentData()))
        self.count.setText(f"Prompt · {n} tác vụ")
        prefs.set("huy-runner-draft", self.prompts.toPlainText())
        self.remap_assignments()
        self.render_assignments()

    def remap_assignments(self):
        """Ảnh gắn theo NỘI DUNG prompt: thêm / xóa / đổi chỗ dòng thì ảnh đi theo đúng prompt của nó (không lệch số thứ tự).
        Prompt bị sửa chữ thì giữ ảnh ở vị trí cũ (hiện cảnh báo gắn lại)."""
        if not self.prompt_images:
            return
        prompts = split_prompts(self.prompts.toPlainText(), self.separator.currentData())
        old = dict(self.prompt_images)
        new, used = {}, set()
        for i, p in enumerate(prompts):
            if old.get(i) and old[i]["prompt"] == p:
                new[i] = old[i]
                used.add(i)
        for i, p in enumerate(prompts):
            if i in new:
                continue
            match = next((k for k, e in sorted(old.items()) if k not in used and e["prompt"] == p), None)
            if match is not None:
                new[i] = old[match]
                used.add(match)
        for k, e in old.items():  # prompt bị sửa chữ: giữ ở chỗ cũ nếu chỗ đó còn trống
            if k not in used and k < len(prompts) and k not in new:
                new[k] = e
        self.prompt_images = new

    def video_options(self):
        return {"aspect": self.v_aspect.currentData(), "duration": int(self.v_duration.currentData() or 0),
                "resolution": self.v_resolution.currentData(), "stitch": self.v_stitch.isChecked(),
                "characters": [c["token"] for c in self.fixed],
                "account_id": self.v_account.currentData(), "folder": self.v_project.text().strip()}

    def save_video_settings(self, *_):
        options = self.video_options()
        prefs.set_json("hana-video-settings", {**options, "fixed": self.fixed})

    def start_body(self):
        return {"parallel": int(self.parallel.currentData() or 1), "headless": self.headless.isChecked(),
                "automatic": self.operation.currentData() == "auto"}

    def run(self):
        if self.provider == "veo":
            return self.call(lambda: self.api.post("/api/veo/start", {"provider": self.veo.get("method") or "chrome"}),
                             lambda _r: self.load_veo())
        self.post("/api/start", self.start_body(), ok_message="Đã bật bộ chạy.")

    def pause(self):
        if self.provider == "veo":
            return self.call(lambda: self.api.post("/api/veo/pause", {}), lambda _r: self.load_veo())
        self.post("/api/pause", {}, ok_message="Đã dừng nhận thêm. Tác vụ đang chạy vẫn tiếp tục tải video.")

    def open_or_pick_folder(self):
        if (self.state or {}).get("engine", {}).get("output_folder"):
            self.post("/api/open-folder", refresh=False)
        else:
            self.toast("Chọn thư mục trong cửa sổ vừa mở.")
            self.post("/api/folder", {})

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Nhập prompt từ tệp", "", "Văn bản (*.txt *.md *.csv);;Tất cả (*)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8-sig") as f:
                text = f.read(2_000_000)
        except (OSError, UnicodeDecodeError) as error:
            return self.toast(f"Không đọc được tệp: {error}", True)
        current = self.prompts.toPlainText().rstrip()
        self.prompts.setPlainText((current + "\n" if current else "") + text.strip())
        self.toast("Đã nhập prompt từ tệp.")

    # ---- ảnh nhân vật cố định / ảnh từng prompt ----
    def render_fixed(self):
        n = len(self.fixed)
        self.fixed_name.setText(self.fixed[0].get("name") or "Ảnh nhân vật" if n else "Chưa có ảnh nhân vật")
        self.fixed_sub.setText(f"{n} ảnh đính kèm" if n else "Bấm + Nhân vật để chọn từ thư viện")
        self.fixed_tile.setToolTip("\n".join(c.get("name") or "" for c in self.fixed))
        self.fixed_clear.setVisible(bool(n))

    def pick_fixed(self):
        dlg = ImagePicker(self, self.api, "Ảnh nhân vật cố định (tối đa 10)", exclude=[c["token"] for c in self.fixed])

        def chosen(items):
            if len(self.fixed) + len(items) > 10:
                return self.toast("Tối đa 10 ảnh nhân vật cố định.", True)
            self.fixed.extend(items)
            self.save_video_settings()
            self.render_fixed()
        dlg.picked.connect(chosen)
        dlg.exec()

    def clear_fixed(self):
        self.fixed = []
        self.save_video_settings()
        self.render_fixed()

    def render_assignments(self):
        if not hasattr(self, "image_prompt"):
            return
        prompts = split_prompts(self.prompts.toPlainText(), self.separator.currentData())
        prev = self.image_prompt.currentIndex()
        self.image_prompt.blockSignals(True)
        self.image_prompt.clear()
        for i, p in enumerate(prompts):
            self.image_prompt.addItem(f"{i + 1}. {short_prompt(p, 40)}", i)
        if not prompts:
            self.image_prompt.addItem("Nhập prompt trước", None)
        self.image_prompt.setCurrentIndex(prev if 0 <= prev < len(prompts) else 0)
        self.image_prompt.blockSignals(False)
        idx = self.image_prompt.currentData()
        entry = self.prompt_images.get(idx) if idx is not None else None
        if entry:
            warn = "⚠ Prompt đã đổi; hãy gắn lại ảnh. " if idx >= len(prompts) or entry["prompt"] != prompts[idx] else ""
            self.assigned.setText(warn + ", ".join(a["name"] for a in entry["assets"]))
        else:
            self.assigned.setText("Chưa gắn ảnh cho prompt này." if prompts else "")

    def pick_prompt_images(self):
        prompts = split_prompts(self.prompts.toPlainText(), self.separator.currentData())
        idx = self.image_prompt.currentData()
        if idx is None or idx >= len(prompts):
            return self.toast("Nhập prompt trước khi gắn ảnh.", True)
        current = [a["token"] for a in (self.prompt_images.get(idx) or {}).get("assets") or []]
        dlg = ImagePicker(self, self.api, f"Ảnh cho prompt {idx + 1} (tối đa 10)", selected=current)

        def chosen(items):
            if len(items) > 10:
                return self.toast("Mỗi prompt tối đa 10 ảnh.", True)
            if items:
                self.prompt_images[idx] = {"prompt": prompts[idx], "assets": items}
            else:  # bỏ chọn hết = gỡ ảnh khỏi prompt này
                self.prompt_images.pop(idx, None)
            self.render_assignments()
        dlg.picked.connect(chosen)
        dlg.exec()

    # ---- thêm tác vụ ----
    def add_jobs(self, run):
        if self.busy:
            return
        prompts = split_prompts(self.prompts.toPlainText(), self.separator.currentData())
        if self.provider == "veo":
            if not 1 <= len(prompts) <= 200:
                return self.toast("Nhập từ 1 đến 200 prompt.", True)
            method = self.veo.get("method") or "chrome"
            body = {"text": "\n".join(prompts), "model": self.veo_model.currentData(), "aspect": self.veo_aspect.currentData(),
                    "provider": method}

            def work():
                self.api.post("/api/veo/enqueue", body)
                if run:
                    self.api.post("/api/veo/start", {"provider": method})
            return self._submit(work, lambda _r: (self.prompts.clear(), self.load_veo()))
        if not prompts:
            # Prompt đưa từ Không gian Agent / Content Studio / nơi khác đã nằm sẵn trong hàng đợi, ô nhập thì trống:
            # "Chạy ngay" phải bật bộ chạy cho các prompt đang chờ đó (trước đây chỉ báo "nhập prompt" và không chạy).
            if run and any(j.get("status") == "waiting" for j in (self.state or {}).get("jobs") or []):
                return self.run()
            return self.toast("Hãy nhập ít nhất một prompt.", True)
        if len(prompts) > 200:
            return self.toast("Mỗi lần thêm tối đa 200 prompt.", True)
        cost = self.cost.value()
        state = self.state or {}
        if run and (not (state.get("engine") or {}).get("output_folder") or not state.get("accounts")):
            return self.toast("Thêm tài khoản và chọn thư mục lưu trước khi chạy.", True)
        mode = "image" if self.mode_tabs.current() == "image" else "text"
        images = []
        for i, p in enumerate(prompts):
            entry = self.prompt_images.get(i) if mode == "image" else None
            if entry and entry["prompt"] != p:
                return self.toast(f"Prompt số {i + 1} đã đổi. Hãy gắn lại ảnh nhân vật.", True)
            images.append([a["token"] for a in entry["assets"]] if mode == "image" and entry else [])
        if mode == "image" and not self.fixed and any(not imgs for imgs in images):
            return self.toast("Chế độ Ảnh → video yêu cầu chọn ít nhất một ảnh cho từng prompt "
                              "(hoặc thêm Ảnh nhân vật cố định).", True)
        options = self.video_options()
        if any(len(set(options["characters"]) | set(imgs)) > 10 for imgs in images):
            return self.toast("Ảnh nhân vật cố định cộng ảnh riêng của một prompt vượt quá 10 ảnh.", True)
        signature = repr([prompts, cost, mode, images, options])
        # Cùng nội dung → cùng mã batch: backend bỏ qua lần gửi trùng (không tạo job hai lần).
        if not self.pending_batch or self.pending_batch.get("signature") != signature:
            self.pending_batch = {"signature": signature, "id": str(uuid.uuid4())}
        prefs.set_json("huy-runner-pending", self.pending_batch)
        body = {"prompts": prompts, "cost": cost, "mode": mode, "batch": self.pending_batch["id"],
                "images": images, "sources": ["" for _ in prompts], "scene_ids": [None for _ in prompts],
                "options": options}
        start = self.start_body()

        def work():
            self.api.post("/api/jobs", body)
            self.pending_batch = None
            prefs.remove("huy-runner-pending")
            if run:
                self.api.post("/api/start", start)
            return len(prompts)

        def done(n):
            self.prompts.clear()
            self.prompt_images.clear()
            self.toast(f"Đã thêm {n} tác vụ{' và bật bộ chạy' if run else ''}.")
        self._submit(work, done)

    def _submit(self, work, done):
        self.busy = True
        self.create_btn.setEnabled(False)
        self.add_btn.setEnabled(False)

        def finish(*_):
            self.busy = False
            self.create_btn.setEnabled(True)
            self.add_btn.setEnabled(True)

        def ok(result):
            finish()
            done(result)
            self.window.refresh()

        def fail(error):
            finish()
            self.toast(error, True)
        run_async(work, ok, fail)

    # ---- Veo ----
    def load_veo(self):
        run_async(lambda: self.api.get("/api/veo"), self._got_veo, lambda e: self.shown.setText(str(e)))

    def _got_veo(self, data):
        self.veo = data or {"jobs": []}
        method = self.veo.get("method") or "chrome"
        self.veo_method.setCurrentIndex(max(0, self.veo_method.findData(method)))
        self.veo_tabs.set_text("flow", "Google Flow" if method == "chrome" else "Google API")
        if self.provider == "veo":
            self.render()

    # ---- vẽ hàng đợi ----
    def _jobs(self):
        if self.provider == "veo":
            method = self.veo.get("method") or "chrome"
            group = lambda j: "running" if j.get("status") in ("preparing", "submitted") else (
                "error" if j.get("status") == "uncertain" else j.get("status"))
            return [dict(j, _group=group(j)) for j in self.veo.get("jobs") or [] if (j.get("provider") or "chrome") == method]
        jobs = [dict(j, _group=j.get("status")) for j in (self.state or {}).get("jobs") or []]
        first = {}
        for j in jobs:
            t = float(j.get("created") or 0)
            if j.get("batch") not in first or t < first[j.get("batch")]:
                first[j.get("batch")] = t
        jobs.sort(key=lambda j: (first.get(j.get("batch"), 0), str(j.get("batch")), float(j.get("ordinal") or 0),
                                 float(j.get("created") or 0)))
        for n, j in enumerate(jobs, 1):
            j["_index"] = n
        return jobs

    def render(self):
        if self.provider == "muse" and not self.state:
            return
        veo = self.provider == "veo"
        jobs = self._jobs()
        counts = {k: 0 for k in STATUS}
        for j in jobs:
            counts[j["_group"]] = counts.get(j["_group"], 0) + 1
        total = len(jobs) if veo else sum(((self.state or {}).get("totals") or {}).values())
        if not veo:
            counts.update((self.state or {}).get("totals") or {})
        labels = {"all": "Tất cả", **STATUS}
        for key in labels:
            n = total if key == "all" else counts.get(key, 0)
            self.filters.set_text(key, f"{labels[key]}  {n}")
        muted = colors()["muted"]
        self.heading.setText(f'Hàng đợi&nbsp;<span style="font-size:12px; font-weight:500; color:{muted}">{total} tác vụ</span>')
        query = self.search.text().lower()
        self.visible = [j for j in jobs if (self.filter == "all" or j["_group"] == self.filter)
                        and query in str(j.get("prompt", "")).lower()]
        runnable = ("waiting", "error", "uncertain") if veo else ("waiting", "done", "error")
        self.live = {j["id"] for j in jobs if j.get("status") in runnable}
        self.selected &= self.live
        if veo:
            running = counts.get("running", 0)
            on = bool(self.veo.get("running"))
            self.run_btn.setEnabled(not on)
            self.pause_btn.setEnabled(on and not self.veo.get("pausing"))
            hint = self.veo.get("flow_status") or "Hàng đợi Google Flow"
        else:
            engine = self.state.get("engine") or {}
            on = bool(engine.get("enabled"))
            self.run_btn.setEnabled(not on)
            self.pause_btn.setEnabled(on)
            t = self.state.get("totals") or {}
            if on:
                hint = (f"{t.get('running')} tài khoản đang xử lý · {t.get('waiting')} tác vụ đang chờ" if t.get("running") else
                        "Đợi tài khoản sẵn sàng và đủ ngân sách" if t.get("waiting") else "Sẵn sàng nhận prompt mới")
            else:
                hint = ("Đang hoàn tất tác vụ hiện tại; đã dừng nhận thêm" if t.get("running") else
                        "Đã dừng nhận thêm · hàng đợi được giữ lại")
            running = sum(int(a.get("jobs_running") or (1 if a.get("state") == "busy" else 0)) for a in self.state.get("accounts") or [])
        self.engine_pill.set("● Đang chạy" if on else "● Đã dừng", "ok" if on else "muted")
        project = self.v_project.text().strip()
        self.project_pill.set(f"Dự án: {project}" if project else "", "accent")
        self.st_total.set(total)
        self.st_running.set(running)
        self.st_done.set(counts.get("done", 0))
        self.st_error.set(counts.get("error", 0))
        self.delete_btn.setText(f"Xóa ({len(self.selected)})")
        self.delete_btn.setEnabled(bool(self.selected))
        selectable = [j for j in self.visible if j["id"] in self.live]
        self.select_all.setChecked(bool(selectable) and all(j["id"] in self.selected for j in selectable))
        if self.view_mode == "grid":
            pages = max(1, (len(self.visible) + PAGE_SIZE - 1) // PAGE_SIZE)
            self.page_index = min(self.page_index, pages - 1)
            first = self.page_index * PAGE_SIZE
            shown = self.visible[first:first + PAGE_SIZE]
            self._show_cards(shown, jobs, veo)
            page_no = f"{self.page_index + 1}" if pages == 1 else f"{self.page_index + 1}/{pages}"
            self.pager.setText(f"{first + 1 if shown else 0}–{first + len(shown)} · Trang {page_no}")
            self.prev_btn.setEnabled(self.page_index > 0)
            self.next_btn.setEnabled(self.page_index < pages - 1)
            self.pager.setVisible(True)
            for w in (self.prev_btn, self.next_btn):
                w.setVisible(pages > 1)
        else:
            self._fill_table(jobs, veo)
            for w in (self.pager, self.prev_btn, self.next_btn):
                w.setVisible(False)
        n_shown = len(self.visible[self.page_index * PAGE_SIZE:][:PAGE_SIZE]) if self.view_mode == "grid" else len(self.visible)
        self.shown.setText(f"Hiển thị {n_shown} / {total} tác vụ · tự lưu trên máy")
        self.engine_pill.setToolTip(hint)
        warn = "" if veo else (self.state.get("assign_hint") or "")
        self.warn_note.text.setText(warn)
        self.warn_note.setVisible(bool(warn))

    def _index_of(self, job, jobs):
        if self.provider == "veo":
            return len(jobs) - jobs.index(job)
        return job.get("_index") or (jobs.index(job) + 1)

    def _show_cards(self, shown, jobs, veo):
        while len(self.cards) < len(shown):
            self.cards.append(JobCard(self))
        for card_w, job in zip(self.cards, shown):
            card_w.show_job(job, self._index_of(job, jobs), job["id"] in self.live, job["id"] in self.selected, veo)
        for card_w in self.cards[len(shown):]:
            card_w.job = None
            card_w.hide()
        self.empty.setVisible(not shown)
        self._shown_count = len(shown)
        self._layout_cards()

    def _layout_cards(self):
        n = getattr(self, "_shown_count", 0)
        width = self.grid_area.viewport().width() or 900
        cols = max(1, min(4, (width + 13) // (262 + 13)))
        if getattr(self, "_layout_key", None) == (n, cols):
            return
        self._layout_key = (n, cols)
        for card_w in self.cards:
            self.grid.removeWidget(card_w)
        for i, card_w in enumerate(self.cards[:n]):
            self.grid.addWidget(card_w, i // cols, i % cols)
            card_w.show()
        for c in range(4):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)

    def _fill_table(self, jobs, veo):
        accounts = {a["id"]: f"Tài khoản {i + 1}" for i, a in enumerate((self.state or {}).get("accounts") or [])}
        rows = []
        for j in self.visible:
            box = QCheckBox()
            box.setChecked(j["id"] in self.selected)
            box.setEnabled(j["id"] in self.live)
            box.toggled.connect(lambda on, i=j["id"]: self._select(i, on))
            bar = QProgressBar()
            bar.setRange(0, 100)
            if veo:
                status = VEO_STAGES.get(j.get("status"), j.get("status"))
                bar.setValue(100 if j.get("status") == "done" else 0)
                account = ""
                name = f"#{len(jobs) - jobs.index(j)} · {j.get('aspect', '')} · 8s"
            else:
                status = STATUS.get(j.get("status"), j.get("status"))
                bar.setValue(job_progress(j))
                assigned = j.get("account_id") or j.get("assigned_account_id")
                account = accounts.get(assigned) or ("TK đã xóa" if assigned and j.get("status") != "waiting" else
                                                     "⚠ Chưa có TK" if self.state.get("assign_hint") else "Chờ tài khoản")
                spec = " · ".join(x for x in (j.get("aspect"), f"{j['duration']}s" if j.get("duration") else "", j.get("resolution")) if x)
                name = " · ".join(x for x in (j.get("name", ""), spec) if x)
            pill_w = Pill(status, PILL_KIND.get(j["_group"], "muted"))
            more = QToolButton()
            more.setObjectName("topIcon")
            more.setPopupMode(QToolButton.InstantPopup)
            more.setMenu(QMenu(more))
            set_icon(more, "list", "muted", size=15)
            self.fill_menu(more.menu(), j)
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            prompt = " ".join(str(j.get("prompt") or "").split())  # một dòng; bản đầy đủ ở tooltip / Prompt Studio
            rows.append([_mid(box), name, _mid(pill_w), _mid(bar, stretch=True), prompt, account, _mid(more)])
        fill(self.table, rows)
        for r_, j in enumerate(self.visible):
            item = self.table.item(r_, 4)
            if item:
                item.setToolTip(str(j.get("prompt") or "")[:4000])
            self.table.setRowHeight(r_, 52)
        self.table.setColumnWidth(3, 160)

    def fill_menu(self, menu, j):
        menu.clear()
        menu.addAction("Chép prompt", lambda: self._copy(j.get("prompt", "")))
        if self.provider == "veo":
            if j.get("status") == "done":
                menu.addAction("Xem video", lambda: self._open(f"/api/veo/file/{j['id']}"))
            if j.get("status") == "error":
                menu.addAction("Thử lại", lambda: self._veo("/api/veo/retry", {"id": j["id"]}))
            return
        if j.get("status") == "done" and j.get("output"):
            menu.addAction("Xem video", lambda: self._open(f"/api/media/{j['id']}"))
            menu.addAction("Tải video", lambda: self._open(f"/api/video/{j['id']}"))
        if j.get("status") == "error" and not j.get("submitted"):
            menu.addAction("Chạy lại", lambda: self.post("/api/retry", {"id": j["id"]}))
        if j.get("status") == "done" or (j.get("status") == "error" and j.get("submitted")):
            menu.addAction("Tạo lại (tốn credit)…", lambda: self.rerun(j))
        if j.get("status") == "error" and j.get("submitted"):
            menu.addAction("Lấy video từ Muse", lambda: self.post(
                "/api/jobs/fetch", {"id": j["id"]}, ok_message="Đang mở lại cuộc trò chuyện Muse để lấy video…"))
        menu.addSeparator()
        menu.addAction("Mở Prompt Studio", lambda: self.open_detail(j))

    def _veo(self, path, body):
        self.call(lambda: self.api.post(path, body), lambda _r: self.load_veo(), refresh=False)

    def _select(self, job_id, on):
        (self.selected.add if on else self.selected.discard)(job_id)
        for card_w in self.cards:
            card_w._sync_check()
        self.delete_btn.setText(f"Xóa ({len(self.selected)})")
        self.delete_btn.setEnabled(bool(self.selected))

    def toggle_all(self, on):
        live = ("waiting", "error", "uncertain") if self.provider == "veo" else ("waiting", "done", "error")
        for j in self.visible:
            if j.get("status") in live:
                (self.selected.add if on else self.selected.discard)(j["id"])
        self.render()

    def delete_selected(self):
        ids = list(self.selected)
        if not ids:
            return self.toast("Chọn ít nhất một prompt không chạy để xóa.", True)
        if self.provider == "veo":
            def work():
                for i in ids:
                    self.api.post("/api/veo/delete", {"id": i})
            return self.call(work, lambda _r: (self.selected.clear(), self.load_veo()), refresh=False)
        if not confirm(self, f"Xóa {len(ids)} prompt đã chọn khỏi hàng đợi? File video đã tải sẽ được giữ nguyên trong thư mục lưu."):
            return
        self.post("/api/jobs/delete", {"ids": ids}, done=lambda _r: self.selected.clear(),
                  ok_message=f"Đã xóa {len(ids)} prompt khỏi hàng đợi.")

    def rerun(self, j):
        sent = j.get("status") == "error"
        text = ("Prompt này có thể đã được gửi lên Muse (có thể đã tốn credit). Kiểm tra Muse trước. Vẫn chạy lại?" if sent else
                "Chạy lại prompt này để tạo video mới? Tốn thêm credit Muse; video cũ vẫn giữ trong thư mục lưu.")
        if confirm(self, text):
            self.post("/api/jobs/rerun", {"id": j["id"], "confirmed": sent},
                      ok_message="Đã đưa prompt về hàng Chờ để tạo lại video. Bấm Chạy nếu bộ chạy đang tắt.")

    def copy_all(self):
        prompts = [j.get("prompt") for j in reversed(self.visible)] if self.provider == "veo" else ordered_prompts(self.visible)
        if not prompts:
            return self.toast("Hàng đợi chưa có prompt để chép.", True)
        self._copy(("\n\n" if any("\n" in p for p in prompts) else "\n").join(prompts), f"Đã chép {len(prompts)} prompt theo thứ tự.")

    def _copy(self, text, message="Đã chép prompt."):
        QApplication.clipboard().setText(text)
        self.toast(message)

    def _open(self, path):
        QDesktopServices.openUrl(QUrl(self.api.origin + path))

    def open_row(self, row_index):
        if 0 <= row_index < len(self.visible):
            self.open_detail(self.visible[row_index])

    def open_detail(self, job):
        if self.provider == "veo":
            if job.get("status") == "done":
                self._open(f"/api/veo/file/{job['id']}")
            return
        run_async(lambda: self.api.get(f"/api/job/{job['id']}"), self._show_detail, lambda e: self.toast(e, True))

    def open_job_id(self, job_id):
        self.open_detail({"id": job_id})

    def _show_detail(self, job):
        self.detail.load(job)
        self.views.setCurrentWidget(self.detail)
        self.window.crumb_now.setText("Prompt Studio")

    def back_to_queue(self):
        self.views.setCurrentIndex(0)
        self.window.crumb_now.setText("Studio Video Queue")
        self.window.refresh()


class PromptStudio(QWidget):
    """Prompt Studio: xem / sửa một cảnh (thay jobView của web)."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.api = page.api
        self.job = {}
        self.images = []
        self.setObjectName("pageInner")
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 12)
        root.setSpacing(14)
        self.primary = button("Chạy cảnh", primary=True, icon="play", slot=self.primary_action)
        header = page_header("Studio / Prompt workspace", "Prompt Studio",
                             "Chỉnh sửa thông tin và tham chiếu của từng cảnh trước khi đưa vào bộ chạy.",
                             [button("Về hàng đợi", icon="chevron-left", slot=page.back_to_queue), self.primary])
        root.addWidget(header)
        self.st_id = StatCard("file", "Mã tác vụ", "—")
        self.st_status = StatCard("clock", "Trạng thái", "—")
        self.st_cost = StatCard("chart", "Credit dự kiến", "—")
        root.addWidget(stat_row(self.st_id, self.st_status, self.st_cost))

        body = QHBoxLayout()
        body.setSpacing(16)
        root.addLayout(body, 1)
        left, ll = section("Chi tiết prompt")
        top = QHBoxLayout()
        self.scene_pill = Pill("", "accent")
        self.status_pill = Pill("", "muted")
        top.addWidget(self.scene_pill)
        top.addStretch(1)
        top.addWidget(self.status_pill)
        ll.addLayout(top)
        self.info = label("", "small")
        ll.addWidget(self.info)
        self.prompt = QPlainTextEdit()
        self.prompt.setMinimumHeight(120)
        ll.addWidget(field("Prompt tiếng Anh", self.prompt), 1)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        self.camera = QLineEdit()
        self.camera.setPlaceholderText("Chưa có trong prompt")
        self.duration = combo(DURATIONS)
        self.aspect = combo(ASPECTS)
        self.resolution = combo(RESOLUTIONS)
        self.account = QComboBox()
        grid.addWidget(field("Kiểu góc máy", self.camera), 0, 0)
        grid.addWidget(field("Thời lượng", self.duration), 0, 1)
        grid.addWidget(field("Tỉ lệ khung", self.aspect), 1, 0)
        grid.addWidget(field("Độ phân giải", self.resolution), 1, 1)
        self.setting = QPlainTextEdit()
        self.action = QPlainTextEdit()
        for w in (self.setting, self.action):
            w.setFixedHeight(76)
            w.setPlaceholderText("Chưa có trong prompt")
        grid.addWidget(field("Bối cảnh", self.setting), 2, 0)
        grid.addWidget(field("Hành động", self.action), 2, 1)
        grid.addWidget(field("Tài khoản xử lý", self.account), 3, 0, 1, 2)
        ll.addLayout(grid)
        foot = QHBoxLayout()
        self.keep_images = QCheckBox("Giữ ảnh tham chiếu")
        self.keep_images.setChecked(True)
        self.save_btn = button("Lưu thay đổi", primary=True, icon="check", slot=self.save)
        foot.addWidget(self.keep_images)
        foot.addStretch(1)
        foot.addWidget(self.save_btn)
        ll.addLayout(foot)
        body.addWidget(left, 62)

        right = QVBoxLayout()
        right.setSpacing(16)
        prev, pl = section("Xem trước cảnh")
        self.preview = SceneArt(250, radius=10, round_bottom=True)
        self.preview.setCursor(Qt.PointingHandCursor)
        self.preview.mouseReleaseEvent = lambda _e: self.play()
        pl.addWidget(self.preview)
        prow = QHBoxLayout()
        self.p_aspect = Pill("", "muted")
        self.p_duration = Pill("", "muted")
        self.p_res = Pill("", "muted")
        for w in (self.p_aspect, self.p_duration, self.p_res):
            prow.addWidget(w)
        prow.addStretch(1)
        self.download_btn = button("Tải video", icon="download", slot=self.download)
        prow.addWidget(self.download_btn)
        pl.addLayout(prow)
        right.addWidget(prev)
        self.lib_btn = button("Chọn từ thư viện", icon="image", slot=self.pick_library)
        refs, rl = section("Ảnh tham chiếu", self.lib_btn)
        self.ref_grid = QGridLayout()
        self.ref_grid.setSpacing(14)
        rl.addLayout(self.ref_grid)
        rl.addStretch(1)
        right.addWidget(refs, 1)
        body.addLayout(right, 38)
        self.foot = label("Mọi thay đổi được lưu cục bộ trên máy.", "small")
        root.addWidget(self.foot)

    def on_state(self, state):
        live = next((j for j in state.get("jobs") or [] if j.get("id") == self.job.get("id")), None)
        if live and live.get("status") != self.job.get("status"):
            self.page.open_detail(live)

    def editable(self):
        return self.job.get("status") in ("waiting", "error")

    def load(self, job):
        self.job = job
        self.images = list(job.get("images") or [])
        status = job.get("status")
        text = STATUS.get(status, status)
        d = job.get("details") or {}
        index = int(job.get("ordinal") or 0) or 1
        scene = scene_label(job, index)
        self.st_id.set(job.get("name") or scene, job.get("folder") or "")
        sub = ("Đã gửi Muse" if job.get("submitted") else "Chưa gửi Muse") if status != "done" else "Đã tải video"
        self.st_status.set(text, job.get("phase") if status == "running" and job.get("phase") else sub)
        cost = job.get("cost")
        accounts = (self.page.state or {}).get("accounts") or []
        acc = next((f"Tài khoản {i + 1}" for i, a in enumerate(accounts) if a["id"] == job.get("assigned_account_id")), None)
        self.st_cost.set(f"{float(cost):.2f}" if cost is not None else "—", acc or "Tự động xoay nick")
        self.scene_pill.set(scene, "accent")
        self.status_pill.set(text, PILL_KIND.get(status, "muted"))
        self.info.setText("Prompt đang chạy: chỉ xem, chưa sửa được." if status == "running" else
                          "Đã có video. Tạo lại sẽ tạo video mới; video cũ vẫn giữ trong thư mục lưu." if status == "done" else
                          "Lỗi sau khi đã gửi lên Muse: kiểm tra Muse trước khi chạy lại." if status == "error" and job.get("submitted") else
                          (job.get("error") or "Có thể sửa prompt rồi lưu."))
        self.prompt.setPlainText(job.get("prompt", ""))
        self.camera.setText(d.get("camera") or "")
        self.setting.setPlainText(d.get("setting") or "")
        self.action.setPlainText(d.get("action") or "")
        dur = str(job.get("duration") or "") if job.get("duration") else ""
        if dur and self.duration.findData(dur) < 0:
            self.duration.addItem(f"{dur} giây (theo prompt)", dur)
        self.duration.setCurrentIndex(max(0, self.duration.findData(dur)))
        self.aspect.setCurrentIndex(max(0, self.aspect.findData(job.get("aspect") or "")))
        self.resolution.setCurrentIndex(max(0, self.resolution.findData(job.get("resolution") or "")))
        self.account.clear()
        self.account.addItem("Chờ tài khoản (tool tự chia)", "")
        for i, a in enumerate(accounts):
            self.account.addItem(f"Tài khoản {i + 1} · {a.get('email')}{'' if a.get('enabled') else ' (đang tắt)'}", a["id"])
        self.account.setCurrentIndex(max(0, self.account.findData(job.get("assigned_account_id") or "")))
        editable = self.editable()
        for w in (self.prompt, self.setting, self.action):
            w.setReadOnly(not editable)
        for w in (self.camera,):
            w.setReadOnly(not editable)
        for w in (self.aspect, self.duration, self.resolution, self.account, self.keep_images, self.save_btn, self.lib_btn):
            w.setEnabled(editable)
        done = status == "done" and bool(job.get("output"))
        self.preview.set("art", seed=job.get("id"), caption=f"{scene} · {job.get('name') or ''}".strip(" ·"),
                         badge=job.get("aspect") or "", play=done)
        if self.images:
            load_pixmap(self.api, f"/api/library/image/{self.images[0]}", self.preview.set_pixmap)
        self.p_aspect.set(job.get("aspect") or "", "muted")
        self.p_duration.set(f"{job['duration']}s" if job.get("duration") else "", "muted")
        self.p_res.set(job.get("resolution") or "", "muted")
        self.download_btn.setEnabled(done)
        if status == "error" and not job.get("submitted"):
            self.primary.setText("Chạy cảnh")
            self.primary.setVisible(True)
        elif status == "done" or (status == "error" and job.get("submitted")):
            self.primary.setText("Tạo lại cảnh")
            self.primary.setVisible(True)
        elif status == "waiting" and not ((self.page.state or {}).get("engine") or {}).get("enabled"):
            self.primary.setText("Bật bộ chạy")
            self.primary.setVisible(True)
        else:
            self.primary.setVisible(False)
        self.render_refs()

    def render_refs(self):
        while self.ref_grid.count():
            item = self.ref_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        names = {}
        tiles = []
        for n, token in enumerate(self.images):
            tile = QFrame()
            tile.setObjectName("refTile")
            tile.setFixedHeight(160)
            tl = QVBoxLayout(tile)
            tl.setContentsMargins(0, 0, 0, 0)
            art = SceneArt(160, radius=10, round_bottom=True)
            art.set("art", seed=token, caption=names.get(token, f"Ảnh {n + 1}"))
            load_pixmap(self.api, f"/api/library/image/{token}", art.set_pixmap)
            tl.addWidget(art)
            if self.editable():
                x = QToolButton(art)
                x.setObjectName("refRemove")
                set_icon(x, "x", "text", size=13)
                x.move(8, 8)
                x.setToolTip("Bỏ ảnh này")
                x.clicked.connect(lambda _=False, t=token: self.remove_image(t))
            tiles.append(tile)
        if self.editable() and len(self.images) < 10:
            add = QPushButton("+\nThêm ảnh\nTừ thư viện hoặc tệp")
            add.setObjectName("addTile")
            add.setFixedHeight(160)
            add.setCursor(Qt.PointingHandCursor)
            add.clicked.connect(self.add_image_menu)
            tiles.append(add)
        if not tiles:
            tiles.append(label("Cảnh này không có ảnh tham chiếu.", "muted"))
        for i, w in enumerate(tiles):
            self.ref_grid.addWidget(w, i // 2, i % 2)

    def remove_image(self, token):
        self.images = [t for t in self.images if t != token]
        self.render_refs()

    def add_image_menu(self):
        menu = QMenu(self)
        menu.addAction("Chọn từ thư viện…", self.pick_library)
        menu.addAction("Tải ảnh từ máy…", self.upload_image)
        menu.exec(QCursor.pos())

    def pick_library(self):
        dlg = ImagePicker(self, self.api, "Ảnh tham chiếu cho cảnh", exclude=self.images)

        def chosen(items):
            if len(self.images) + len(items) > 10:
                return self.page.toast("Mỗi cảnh tối đa 10 ảnh.", True)
            self.images.extend(i["token"] for i in items)
            self.render_refs()
        dlg.picked.connect(chosen)
        dlg.exec()

    def upload_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh", "", "Ảnh (*.png *.jpg *.jpeg *.webp)")
        if not path:
            return
        try:
            with open(path, "rb") as f:
                data = f.read(10_000_001)
        except OSError as error:
            return self.page.toast(str(error), True)
        if len(data) > 10_000_000:
            return self.page.toast("Ảnh phải có dung lượng tối đa 10 MB.", True)

        def done(image):
            self.images.append(image["token"])
            self.render_refs()
        run_async(lambda: self.api.post("/api/image-upload", raw=data, headers={"Content-Type": "application/octet-stream"}),
                  done, lambda e: self.page.toast(e, True))

    def save(self):
        if not self.prompt.toPlainText().strip():
            return self.page.toast("Prompt không được để trống.", True)
        details = dict(self.job.get("details") or {})
        details.update(camera=self.camera.text(), setting=self.setting.toPlainText(), action=self.action.toPlainText())
        body = {"id": self.job["id"], "prompt": self.prompt.toPlainText(), "details": details,
                "images": self.images if self.keep_images.isChecked() else [],
                "mode": "image" if self.job.get("generation_mode") == "image" else "text",
                "account_id": self.account.currentData() or None,
                "video": {"aspect": self.aspect.currentData(), "duration": float(self.duration.currentData() or 0),
                          "resolution": self.resolution.currentData()}}
        self.page.post("/api/jobs/update", body, done=lambda _r: self.page.open_detail(self.job), ok_message="Đã lưu prompt.")

    def primary_action(self):
        j = self.job
        status = j.get("status")
        if status == "error" and not j.get("submitted"):
            self.page.post("/api/retry", {"id": j["id"]}, done=lambda _r: self.page.open_detail(j))
        elif status == "done" or (status == "error" and j.get("submitted")):
            self.page.rerun(j)
        elif status == "waiting":
            self.page.post("/api/start", self.page.start_body(), ok_message="Đã bật bộ chạy.")

    def play(self):
        if self.job.get("status") == "done" and self.job.get("output"):
            self.page._open(f"/api/media/{self.job['id']}")

    def download(self):
        if self.job.get("status") == "done" and self.job.get("output"):
            self.page._open(f"/api/video/{self.job['id']}")
