"""Studio · Video Queue (studioView + jobView của bản web): hàng đợi Muse / Veo và khung tạo video."""
from pathlib import Path
import re
import time
import uuid

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QCursor, QDesktopServices, QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHeaderView,
                               QHBoxLayout, QLabel, QLineEdit, QMenu, QPlainTextEdit, QProgressBar, QPushButton,
                               QSizePolicy, QSpinBox, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from .. import icons
from ..api import run_async
from ..base import Page, scroll
from ..settings_store import prefs
from ..visuals import ImagePicker, SceneArt, load_pixmap
from ..widgets import (colors, Pill, Segmented, StatCard, Switch, button, confirm, field, fill, hline, label, note,
                       page_header, row, section, set_icon, stat_row, switch_row, table, themed)

STATUS = {
    "waiting": "Chờ",
    "running": "Đang chạy",
    "downloading": "Đang tải lại",
    "done": "Xong",
    "error": "Lỗi",
    "needs_review": "Cần kiểm tra",
    "download_failed": "Lỗi tải",
}
STATUS_LABEL = STATUS
FILTER_STATUS = {"waiting": "Chờ", "running": "Đang chạy", "done": "Xong", "error": "Lỗi"}
SELECTABLE_MUSE = ("waiting", "done", "error", "needs_review", "download_failed")
SELECTABLE_VEO = ("waiting", "error", "uncertain", "needs_review", "download_failed")
VEO_STAGES = {"waiting": "Đang chờ", "preparing": "Đang chuẩn bị", "submitted": "Đang tạo", "done": "Đã tải",
              "error": "Lỗi", "uncertain": "Chưa rõ kết quả", "needs_review": "Cần kiểm tra",
              "download_failed": "Lỗi tải"}
ASPECTS = [("16:9", "16:9 Ngang"), ("9:16", "9:16 Dọc"), ("1:1", "1:1 Vuông"), ("4:3", "4:3"), ("3:4", "3:4"), ("", "Để Muse tự chọn")]
DURATIONS = [("10", "10 giây"), ("8", "8 giây"), ("6", "6 giây"), ("5", "5 giây"), ("4", "4 giây"), ("3", "3 giây"),
             ("2", "2 giây"), ("", "Để Muse tự chọn")]
MUSE_NETWORK_DURATIONS = [("5", "5 giây"), ("8", "8 giây"), ("10", "10 giây"), ("30", "30 giây (Muse Network)")]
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


SCENE_ICONS = {
    "waiting": "clock",
    "running": "zap",
    "downloading": "download",
    "done": "check",
    "error": "alert",
    "needs_review": "alert",
    "download_failed": "download",
}
PILL_KIND = {
    "waiting": "muted",
    "running": "accent",
    "downloading": "info",
    "done": "ok",
    "error": "danger",
    "uncertain": "warn",
    "needs_review": "warn",
    "download_failed": "danger",
}
PAGE_SIZE = 12


def _muse_group(status):
    if status == "downloading":
        return "running"
    if status in ("needs_review", "download_failed"):
        return "error"
    return status


def _worker_label(job):
    worker = job.get("network_worker") if isinstance(job, dict) else None
    if worker is None or worker == "":
        return ""
    if isinstance(worker, int) and not isinstance(worker, bool):
        return f"Đệ {worker}"
    text = str(worker).strip()
    return f"Đệ {text}" if text.isdigit() else text


def _status_tooltip(job):
    if not isinstance(job, dict):
        return ""
    status = job.get("status")
    if status == "downloading":
        return str(job.get("phase") or "Đang tải lại video (không gửi lại prompt)…")
    if status == "needs_review":
        return str(job.get("review_note") or job.get("error") or "Cần kiểm tra: không rõ cảnh số mấy hoặc chưa rõ đã gửi.")
    if status == "download_failed":
        return str(job.get("download_error") or job.get("error") or "Tải video thất bại. Bấm «Tải lại» để chỉ tải lại video.")
    if status == "error":
        return str(job.get("error") or "")
    return ""


def _can_redownload(job, veo=False):
    """Hiện nút «Tải lại» khi tác vụ lỗi tải hoặc video Muse Network đã xong nhưng thiếu file trên đĩa (chỉ tải lại, không gửi lại prompt)."""
    if veo or not isinstance(job, dict):
        return False
    status = job.get("status")
    if status in ("running", "waiting", "downloading"):
        return False
    if status == "download_failed":
        return True
    if status == "done" and job.get("network_mode"):
        out = str(job.get("output") or "").strip()
        try:
            exists = bool(out) and Path(out).is_file()
        except OSError:
            exists = False
        has_link = bool(str(job.get("download_url") or "").strip() or str(job.get("source_url") or "").strip())
        return (not exists) and has_link
    return False


def scene_label(job, index):
    sid = job.get("scene_id")
    if sid and not re.fullmatch(r"[a-f0-9]{32}", str(sid)):  # Scene ID nội bộ (hex) không đọc được: dùng số thứ tự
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


def poster_path(job, veo=False):
    """Đường dẫn ảnh bìa (khung hình thật) của video đã xong."""
    job_id = str(job.get("id") or "")
    if len(job_id) != 32:
        return None
    return f"/api/veo/file/{job_id}/poster" if veo else f"/api/video/{job_id}/poster"

class Elided(QLabel):
    """Một dòng chữ tự cắt "…" theo bề rộng thẻ (không đẩy thẻ rộng ra theo prompt dài)."""

    def __init__(self, kind=None):
        super().__init__()
        if kind:
            self.setObjectName(kind)
        self.full = ""
        self.setMinimumWidth(10)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def set_full(self, text):
        self.full = str(text or "")
        self.setToolTip(self.full if len(self.full) > 30 else "")
        self._elide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def _elide(self):
        self.setText(self.fontMetrics().elidedText(self.full, Qt.ElideRight, max(10, self.width())))


def rounded(px, size, radius=6):
    """Ảnh vuông bo góc (cắt giữa) cho ô ảnh tham chiếu nhỏ."""
    from PySide6.QtGui import QPainter, QPainterPath, QPixmap
    src = px.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    out = QPixmap(size, size)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, size, size, radius, radius)
    p.setClipPath(path)
    p.drawPixmap((size - src.width()) // 2, (size - src.height()) // 2, src)
    p.end()
    return out


class RefStrip(QWidget):
    """Dải ảnh tham chiếu đã gắn của một cảnh: tối đa 4 ảnh nhỏ + "+N"."""
    SIZE = 24

    def __init__(self, api):
        super().__init__()
        self.api = api
        self.tokens = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.thumbs = []
        for _ in range(4):
            t = QLabel()
            t.setObjectName("refThumb")
            t.setFixedSize(self.SIZE, self.SIZE)
            t.setAlignment(Qt.AlignCenter)
            lay.addWidget(t)
            self.thumbs.append(t)
        self.more = label("", "small", wrap=False)
        lay.addWidget(self.more)
        lay.addStretch(1)

    def show_tokens(self, tokens, count):
        self.tokens = list(tokens or [])[:4]
        for i, t in enumerate(self.thumbs):
            if i < len(self.tokens):
                token = self.tokens[i]
                t.clear()
                t.setText("")
                t.show()
                load_pixmap(self.api, f"/api/library/image/{token}",
                            lambda px, lab=t, tok=token, n=i: (self.tokens[n:n + 1] == [tok]) and lab.setPixmap(rounded(px, self.SIZE)))
            else:
                t.hide()
        extra = max(0, int(count or 0) - len(self.tokens))
        if not count:
            self.more.setText("Không có ảnh tham chiếu")
        else:
            self.more.setText(f"+{extra}" if extra else f"{count} ảnh")
        self.setToolTip(f"{count} ảnh tham chiếu đã gắn" if count else "Cảnh này chưa gắn ảnh tham chiếu")


class JobCard(QFrame):
    """Thẻ một cảnh trong lưới hàng đợi: gần vuông, bo góc; ảnh/ trạng thái, cảnh, tiến độ, ảnh tham chiếu đã gắn."""
    MIN_W, MAX_W = 196, 250

    def __init__(self, page):
        grid = getattr(page, "grid", None)
        parent = grid.parentWidget() if grid is not None else None
        super().__init__(parent)
        self.page = page
        self.job = None
        self.setObjectName("jobCard")
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(0)
        self.art = SceneArt(104, radius=13)
        lay.addWidget(self.art)
        self.check = QCheckBox(self.art)
        self.check.move(10, 9)
        self.check.toggled.connect(self._toggled)
        body = QVBoxLayout()
        body.setContentsMargins(12, 10, 12, 10)
        body.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.title = Elided("h3")
        self.pill = Pill("", "muted")
        top.addWidget(self.title, 1)
        top.addWidget(self.pill, 0, Qt.AlignVCenter)
        body.addLayout(top)
        self.sub = Elided("small")
        body.addWidget(self.sub)
        prog = QHBoxLayout()
        prog.setSpacing(8)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.percent = label("", "small", wrap=False)
        self.percent.setFixedWidth(34)
        self.percent.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        prog.addWidget(self.bar, 1, Qt.AlignVCenter)
        prog.addWidget(self.percent)
        body.addLayout(prog)
        body.addStretch(1)
        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.refs = RefStrip(page.api)
        foot.addWidget(self.refs, 1)
        self.redownload_btn = button("Tải lại", icon="download", slot=self._redownload)
        self.redownload_btn.setProperty("small", True)
        self.redownload_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.redownload_btn.setToolTip("Chỉ tải lại video (không gửi lại prompt)")
        foot.addWidget(self.redownload_btn)
        self.more = QToolButton()
        self.more.setObjectName("topIcon")
        self.more.setPopupMode(QToolButton.InstantPopup)
        self.more.setMenu(QMenu(self.more))
        self.more.setCursor(Qt.PointingHandCursor)
        foot.addWidget(self.more)
        body.addLayout(foot)
        lay.addLayout(body, 1)
        self.redownload_btn.hide()
        self.fit(220)

    def fit(self, width):
        """Thẻ gần vuông: cao ≈ rộng + 10; ảnh chiếm ~45% chiều cao."""
        width = int(max(self.MIN_W, min(self.MAX_W, width)))
        self.setFixedSize(width, width + 10)
        self.art.setFixedHeight(int((width + 10) * 0.44))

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

    def _redownload(self):
        if self.job and self.job.get("id"):
            self.page.redownload_job(self.job["id"])

    def show_job(self, job, index, selectable, selected, veo):
        self.job = job
        status = job.get("status")
        group = job["_group"]
        done = status == "done"
        aspect = job.get("aspect") or ""
        duration = "8s" if veo else (f"{job['duration']:g}s" if job.get("duration") else "")
        scene = scene_label(job, index)
        worker = _worker_label(job) if not veo else ""
        if veo:
            text = VEO_STAGES.get(status, status)
            progress = 100 if done else (50 if group == "running" else 0)
            sub = short_prompt(job.get("prompt"), 200)
        else:
            text = STATUS_LABEL.get(status, status)
            progress = job_progress(job)
            if status == "needs_review":
                sub = job.get("review_note") or job.get("error") or "Cần kiểm tra trạng thái trên Muse"
            elif status == "download_failed":
                sub = job.get("download_error") or job.get("error") or "Lỗi tải video — bấm Tải lại"
            elif status == "downloading":
                sub = job.get("phase") or "Đang tải lại video (không gửi lại prompt)…"
            elif status == "error":
                sub = job.get("error") or "Dừng khi gặp lỗi"
            elif status == "running":
                sub = job.get("phase") or short_prompt(job.get("prompt"), 200)
            elif status == "waiting" and str(job.get("phase") or "").startswith("Thiếu ảnh"):
                sub = job.get("phase")  # bị chặn vì thiếu ảnh nhân vật: nói rõ trên thẻ
            else:
                sub = short_prompt(job.get("prompt"), 200)
        kind = PILL_KIND.get(status, PILL_KIND.get(group, "muted"))
        if not veo and status == "waiting" and job.get("ref_state") == "blocked":
            # Reference Studio: prompt chờ ảnh cảnh / Master (chưa giao cho Muse) — nói rõ đang chờ gì.
            text, kind, sub = "Chờ ảnh", "warn", job.get("ref_note") or "Chờ ảnh tham chiếu"
        elif not veo and status == "waiting" and job.get("ref_state") == "ready":
            sub = f"Đủ ảnh {job.get('image_count') or 0}/10 · " + sub
        if worker and not str(sub or "").startswith(worker):
            sub = f"{worker} · {sub}" if sub else worker
        caption = " · ".join(x for x in (worker, (job.get("name") or "") if not veo else (job.get("model") or ""), duration, aspect) if x)
        self.art.set("video" if done else "status", seed=job.get("id"), status_icon=SCENE_ICONS.get(status, SCENE_ICONS.get(group, "clock")),
                     status_text=text, caption=caption, badge=aspect if done else "", play=done)
        # Video đã xong: ảnh bìa là khung hình thật của video (hình minh họa chỉ hiện trong lúc tải / khi thiếu file)
        self._poster = poster_path(job, veo) if done else None
        if self._poster:
            load_pixmap(self.page.api, self._poster, lambda px, p=self._poster: self._poster == p and self.art.set_pixmap(px))
        self.title.set_full(scene)
        self.title.setToolTip(job.get("prompt") or "")
        self.pill.set(text, kind)
        self.pill.setToolTip(_status_tooltip(job))
        self.sub.set_full(sub)
        self.bar.setValue(progress)
        self.percent.setText(f"{progress}%")
        bar_kind = (
            "ok" if done
            else "warn" if status == "needs_review"
            else "danger" if status in ("error", "download_failed")
            else ""
        )
        self.bar.setProperty("kind", bar_kind)
        self.bar.style().unpolish(self.bar)
        self.bar.style().polish(self.bar)
        show_redownload = _can_redownload(job, veo)
        self.redownload_btn.setVisible(show_redownload)
        if veo:
            self.refs.hide()
        else:
            self.refs.show()
            self.refs.show_tokens(job.get("image_tokens"), job.get("image_count"))
            if show_redownload and not job.get("image_count"):
                self.refs.more.setText("")
        self.check.blockSignals(True)
        self.check.setChecked(selected)
        self.check.setEnabled(selectable)
        self.selectable = selectable
        self._sync_check()
        self.check.blockSignals(False)
        self.page.fill_menu(self.more.menu(), job)
        set_icon(self.more, "download" if done else "more-h", "muted", size=15)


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
        self.fixed_over = []      # prompt đang chờ không nhận được ảnh cố định vì vượt 10 ảnh
        self.cards = []
        self.live = set()
        self._network_synced = False
        self._network_batch = None  # (chữ ký, mã lượt) của lần giao đệ chưa thành công
        self._network_user_edited = False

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
        self.api_choice = QComboBox()  # nguồn API cho tab Muse: Muse 2 / Muse Video 2 / Grok ...
        self.api_choice.setMinimumWidth(300)
        self.api_choice.setToolTip("Chọn nguồn video khi chạy bằng API (đổi ở đây cũng đổi trong Cài đặt)")
        self._choice_ids = []
        self.api_choice.currentIndexChanged.connect(self._choose_api)
        self.project_pill = Pill("", "accent")
        self.engine_pill = Pill("", "ok")
        bar = QHBoxLayout()
        bar.addWidget(self.provider_tabs)
        bar.addWidget(self.api_choice)
        bar.addStretch(1)
        bar.addWidget(self.project_pill)
        bar.addWidget(self.engine_pill)
        root.addLayout(bar)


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
        self.remake_btn = button("Ghép theo mẫu", icon="film", slot=self.window.open_style_remake)
        self.copy_btn = button("Sao chép tất cả", icon="copy", slot=self.copy_all)
        self.pause_btn = button("Dừng nhận mới", icon="pause", slot=self.pause)
        self.run_btn = button("Chạy", primary=True, icon="play", slot=self.run)
        head.addWidget(self.heading)
        head.addStretch(1)
        for b in (self.remake_btn, self.copy_btn, self.pause_btn, self.run_btn):
            head.addWidget(b)
        left.addLayout(head)

        # ---- thanh Muse Network (chỉ hiện ở tab Muse) ----
        try:
            saved_agents = int(prefs.get("hana-muse-network-agents", 3) or 3)
        except (TypeError, ValueError):
            saved_agents = 3
        saved_agents = max(1, min(50, saved_agents))
        saved_net_dur = str(prefs.get("hana-muse-network-duration", "5") or "5")
        if saved_net_dur not in {v for v, _ in MUSE_NETWORK_DURATIONS}:
            saved_net_dur = "5"
        self.network_bar = QFrame()
        self.network_bar.setObjectName("card")
        nbl = QVBoxLayout(self.network_bar)
        nbl.setContentsMargins(10, 7, 10, 7)
        nbl.setSpacing(6)
        net_top = QHBoxLayout()
        net_top.setSpacing(6)
        self.network_badge = Pill("Muse Network", "accent")
        net_top.addWidget(self.network_badge)
        net_top.addWidget(label("Số đệ (N):", "fieldLabel", wrap=False))
        self.network_agents = QSpinBox()
        self.network_agents.setRange(1, 50)
        self.network_agents.setValue(saved_agents)
        self.network_agents.setFixedWidth(64)
        self.network_agents.setToolTip("Số đệ chạy song song trong Muse Network (1–50)")
        net_top.addWidget(self.network_agents)
        net_top.addWidget(label("Thời lượng Network:", "fieldLabel", wrap=False))
        self.network_duration = combo(MUSE_NETWORK_DURATIONS, saved_net_dur)
        self.network_duration.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.network_duration.setMinimumContentsLength(8)
        self.network_duration.setToolTip("Thời lượng video Muse Network (30 giây chỉ dành cho Muse Network)")
        net_top.addWidget(self.network_duration)
        self.network_queue = QCheckBox("Xếp hàng theo đệ")
        self.network_queue.setToolTip(
            "Mặc định TẮT: cả đợt N video xong và tải đủ mới nhập đợt mới. "
            "BẬT: đệ nào xong và tải xong thì được giao ngay cảnh kế tiếp trong cùng đoạn chat."
        )
        net_top.addWidget(self.network_queue)
        net_top.addStretch(1)
        self.network_status_pill = Pill("", "ok")
        net_top.addWidget(self.network_status_pill)
        nbl.addLayout(net_top)
        net_actions = QHBoxLayout()
        net_actions.setSpacing(8)
        self.network_run_btn = button(f"Tạo cùng lúc {saved_agents} video", primary=True, icon="zap", slot=self.run_muse_network)
        self.network_run_btn.setProperty("small", True)
        self.network_run_btn.setToolTip(
            "Có prompt trong ô nhập: tạo hết các prompt đó, mỗi đợt N video. Ô nhập trống: chạy các cảnh đang chờ đã chọn, "
            "hoặc cả hàng đợi nếu không chọn cảnh nào."
        )
        self.network_stop_btn = button("Dừng Network", danger=True, icon="pause", slot=self.stop_muse_network)
        self.network_stop_btn.setProperty("small", True)
        self.open_video_folder_btn = button("Mở thư mục video", icon="folder", slot=self.open_video_folder)
        self.open_video_folder_btn.setProperty("small", True)
        self.open_video_folder_btn.setToolTip("Tự tạo (nếu chưa có) và mở thư mục <Thư mục kết quả>/Video")
        net_actions.addWidget(self.network_run_btn)
        self.network_resume_btn = button("Nhận lại video", icon="download", slot=self.resume_muse_network)
        self.network_resume_btn.setProperty("small", True)
        self.network_resume_btn.setToolTip("Mở lại đoạn chat của đợt đang dở và tải video đệ đã làm. Không gửi lại prompt.")
        self.network_resume_btn.hide()
        net_actions.addWidget(self.network_stop_btn)
        net_actions.addWidget(self.network_resume_btn)
        net_actions.addStretch(1)
        net_actions.addWidget(self.open_video_folder_btn)
        nbl.addLayout(net_actions)
        left.addWidget(self.network_bar)
        self.network_stop_btn.setEnabled(False)
        self.network_stop_btn.hide()
        self.network_agents.valueChanged.connect(self._on_network_agents_changed)
        self.network_duration.currentIndexChanged.connect(self._on_network_duration_changed)
        self.network_queue.toggled.connect(self._on_network_queue_changed)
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
        self.frow = frow
        srow = QHBoxLayout()
        self.srow = srow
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
        self.grid.setContentsMargins(0, 2, 4, 6)
        self.grid.setHorizontalSpacing(self.GAP)
        self.grid.setVerticalSpacing(self.GAP)
        self.grid.setAlignment(Qt.AlignTop)
        self.grid_area = scroll(grid_host)
        self.grid_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.empty = label("Hàng đợi trống. Nhập prompt ở khung Tạo video bên phải.", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setContentsMargins(0, 36, 0, 0)
        # trải hết 8 cột (kể cả cột 7 co giãn) → chữ nằm giữa khung hàng đợi, không dồn sang trái thành cột hẹp
        self.grid.addWidget(self.empty, 0, 0, 1, 8)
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
        panel.setFixedWidth(self.COMPOSE_WIDE)
        self.compose_panel = panel
        self.compact = False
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
        self.fixed_name = Elided("h3")  # tên file ảnh dài không dấu cách: cắt "…", không đẩy khung Tạo video rộng ra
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
        mg.addWidget(self.advanced_btn, 6, 0, 1, 2, Qt.AlignLeft)
        mg.addWidget(self.advanced, 7, 0, 1, 2)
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
        self._sync_choice(state)
        self._sync_muse_network(state)
        engine = state.get("engine") or {}
        self.folder_btn.setToolTip(engine.get("output_folder") or "Chưa chọn thư mục lưu")
        self._hardware(engine)
        self._accounts(state.get("accounts") or [])
        if self.provider == "muse":
            self.render()
        if self.views.currentWidget() is self.detail:
            self.detail.on_state(state)

    def _hardware(self, engine):
        self.parallel_max = max(1, int(engine.get("max_parallel") or 1))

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
        self._responsive()
        if self.view_mode == "grid" and self.state is not None:
            self._layout_cards()

    BUTTON_TEXT = None
    COMPOSE_WIDE, COMPOSE_COMPACT = 390, 350  # khung Tạo video: đủ rộng cho 2 cột (Tỉ lệ / Thời lượng…) thao tác thoải mái

    def _responsive(self):
        """Cửa sổ hẹp: thu gọn đầu hàng đợi để không chồng chữ (nút chỉ còn icon, ô tìm xuống hàng chọn, nhãn lọc ngắn)."""
        compact = self.width() < 1060
        if self.BUTTON_TEXT is None:
            self.BUTTON_TEXT = {b: b.text() for b in (self.copy_btn, self.pause_btn)}
        if compact == self.compact:
            return
        self.compact = compact
        self.compose_panel.setFixedWidth(self.COMPOSE_COMPACT if compact else self.COMPOSE_WIDE)
        for b, text in self.BUTTON_TEXT.items():
            b.setText("" if compact else text)
            b.setToolTip(text.strip() if compact else "")
        self.search.setFixedWidth(130 if compact else 160)
        if hasattr(self, "network_badge"):
            self.network_badge.setVisible(not compact)
        (self.frow if compact else self.srow).removeWidget(self.search)
        if compact:
            self.srow.insertWidget(self.srow.count() - 2, self.search)
        else:
            self.frow.addWidget(self.search)
        self.render()

    # ---- điều khiển ----
    def _sync_choice(self, state):
        choices = state.get("api_choices") or []
        ids = [c["id"] for c in choices]
        if ids != self._choice_ids:
            self.api_choice.blockSignals(True)
            self.api_choice.clear()
            for c in choices:
                self.api_choice.addItem(c["label"], c["id"])
            self.api_choice.blockSignals(False)
            self._choice_ids = ids
        current = state.get("api_choice")
        idx = self.api_choice.findData(current)
        if idx >= 0 and idx != self.api_choice.currentIndex():
            self.api_choice.blockSignals(True)
            self.api_choice.setCurrentIndex(idx)
            self.api_choice.blockSignals(False)

    def _choose_api(self, index):
        cid = self.api_choice.itemData(index)
        if not cid or cid == (self.state or {}).get("api_choice"):
            return
        label = self.api_choice.itemText(index)
        self.call(lambda: self.api.post("/api/muse-api", {"choice": cid}), None, f"Đã chọn nguồn: {label}", refresh=True)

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
        self.api_choice.setVisible(not veo)
        self.network_bar.setVisible(not veo)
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
        return {
            "parallel": max(1, int(self.parallel_max or 1)),
            "headless": self.headless.isChecked(),
            "automatic": self.operation.currentData() == "auto",
        }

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
            self.post("/api/folder", {}, timeout=320)

    def open_video_folder(self):
        def done(res):
            if isinstance(res, dict):
                path = str(res.get("path") or "").strip()
                if path and res.get("opened") is False:
                    self.toast(f"Thư mục video: {path}")

        self.post("/api/jobs/open-video-folder", {}, done=done, refresh=False)

    # ---- Muse Network ----
    def _update_network_run_label(self):
        n = max(1, min(50, int(self.network_agents.value())))
        self.network_run_btn.setText(f"  Tạo cùng lúc {n} video")

    def _on_network_agents_changed(self, value):
        self._network_user_edited = True
        n = max(1, min(50, int(value)))
        self._update_network_run_label()
        prefs.set("hana-muse-network-agents", n)
        self.save_network_settings()

    def _on_network_duration_changed(self, _index=0):
        self._network_user_edited = True
        dur = str(self.network_duration.currentData() or "5")
        prefs.set("hana-muse-network-duration", dur)
        self.save_network_settings()

    def _on_network_queue_changed(self, _checked=False):
        self._network_user_edited = True
        self.save_network_settings()

    def save_network_settings(self):
        n = max(1, min(50, int(self.network_agents.value())))
        dur = int(self.network_duration.currentData() or 5)
        prefs.set("hana-muse-network-agents", n)
        prefs.set("hana-muse-network-duration", str(dur))
        if self.api is None:
            return
        body = {"agent_count": n, "duration": dur, "queue_per_worker": bool(self.network_queue.isChecked())}
        run_async(lambda: self.api.post("/api/settings/muse-network", body), lambda _r: None, lambda _e: None)

    def _sync_muse_network(self, state):
        net = (state or {}).get("muse_network") or {}
        if "queue_per_worker" in net and not self._network_user_edited:
            self.network_queue.blockSignals(True)
            self.network_queue.setChecked(bool(net.get("queue_per_worker")))
            self.network_queue.blockSignals(False)
        if (not self._network_synced and not self._network_user_edited
                and not self.network_agents.hasFocus() and not self.network_duration.hasFocus()):
            changed = False
            if net.get("agent_count") is not None:
                try:
                    n = max(1, min(50, int(net["agent_count"])))
                except (TypeError, ValueError):
                    n = None
                if n is not None:
                    self.network_agents.blockSignals(True)
                    self.network_agents.setValue(n)
                    self.network_agents.blockSignals(False)
                    self._update_network_run_label()
                    prefs.set("hana-muse-network-agents", n)
                    changed = True
            if net.get("duration") is not None:
                try:
                    dur_str = str(int(net["duration"]))
                except (TypeError, ValueError):
                    dur_str = str(net["duration"]).strip()
                idx = self.network_duration.findData(dur_str)
                if idx >= 0:
                    self.network_duration.blockSignals(True)
                    self.network_duration.setCurrentIndex(idx)
                    self.network_duration.blockSignals(False)
                    prefs.set("hana-muse-network-duration", dur_str)
                    changed = True
            if changed:
                self._network_synced = True
        net_running = bool(net.get("running"))
        net_stopping = bool(net.get("stopping"))
        self.network_run_btn.setEnabled(not net_running and not self.busy)
        self.network_stop_btn.setVisible(net_running)
        resumable = int(net.get("resumable_count") or 0)
        self.network_resume_btn.setVisible(bool(resumable) and not net_running)
        self.network_resume_btn.setText(f"Nhận lại {resumable} video")
        self.network_stop_btn.setEnabled(net_running and not net_stopping)
        if net_running:
            active = net.get("active_workers")
            if isinstance(active, (list, tuple, dict)):
                active_n = len(active)
            else:
                active_n = int(active or net.get("running_count") or 0)
            total_n = int(net.get("agent_count") or self.network_agents.value())
            if net_stopping:
                self.network_status_pill.set("● Đang dừng Network…", "warn")
            elif active_n > 0:
                nudges = int(net.get("reminder_count") or 0)
                self.network_status_pill.set(
                    f"● Đang chạy {active_n}/{total_n} đệ" + (f" · đã giục {nudges} lần" if nudges else ""), "ok")
            else:
                self.network_status_pill.set("● Network đang chạy", "ok")
        else:
            self.network_status_pill.set("", "muted")

    def run_muse_network(self):
        if self.provider != "muse":
            return
        n = max(1, min(50, int(self.network_agents.value())))
        dur = int(self.network_duration.currentData() or 5)
        headless, automatic = self.headless.isChecked(), self.operation.currentData() == "auto"
        prompts = split_prompts(self.prompts.toPlainText(), self.separator.currentData())
        if prompts:
            return self._run_network_prompts(prompts, n, dur, headless, automatic)
        jobs = self._jobs()
        job_map = {j["id"]: j for j in jobs if j.get("id")}
        selected_waiting = [
            j["id"] for j in jobs
            if j.get("id") in self.selected and job_map.get(j["id"], {}).get("status") == "waiting"
        ]
        body = {
            "agent_count": n,
            "job_ids": selected_waiting,
            "run_all": bool(selected_waiting),
            "duration": dur,
            "aspect": "",  # cảnh đã trong hàng đợi giữ tỉ lệ của chính nó
            "headless": headless,
            "automatic": automatic,
        }

        def ok_msg(res):
            if isinstance(res, dict):
                started = res.get("total") or res.get("started") or res.get("count")
                if isinstance(started, list):
                    started = len(started)
                if started:
                    return f"Đã khởi chạy Muse Network cho {started} video ({dur} giây)."
            return f"Đã khởi chạy Muse Network ({n} đệ · {dur} giây)."

        self.post("/api/jobs/network-run", body, ok_message=ok_msg)

    def _run_network_prompts(self, prompts, n, dur, headless, automatic):
        """Một nút: thêm các prompt vừa nhập vào hàng đợi rồi giao cho đệ, mỗi đợt n video tới khi hết."""
        if self.busy:
            return
        if len(prompts) > 200:
            return self.toast("Mỗi lần thêm tối đa 200 prompt.", True)
        if self.fixed or self.mode_tabs.current() == "image":
            return self.toast("Muse Network chưa gửi được ảnh kèm prompt. Bỏ ảnh nhân vật và chọn chế độ chữ, "
                              "hoặc bấm «Chạy ngay».", True)
        state = self.state or {}
        if not (state.get("engine") or {}).get("output_folder") or not state.get("accounts"):
            return self.toast("Thêm tài khoản và chọn thư mục lưu trước khi chạy.", True)
        if (state.get("muse_network") or {}).get("running"):
            return self.toast("Đợt Muse Network đang chạy — chờ xong đợt này rồi gửi tiếp.", True)
        from runner.store import ensure_prompt_video_spec
        options = {**self.video_options(), "duration": min(dur, 10)}
        texts = [ensure_prompt_video_spec(p, aspect=options.get("aspect") or "", duration=options["duration"]) for p in prompts]
        signature = repr(["network", texts, self.cost.value(), options])
        # Bấm lại sau khi lỗi mạng: cùng nội dung thì cùng mã lượt, không tạo cảnh hai lần.
        if not self._network_batch or self._network_batch[0] != signature:
            self._network_batch = (signature, str(uuid.uuid4()))
        batch = self._network_batch[1]
        jobs = {"prompts": texts, "cost": self.cost.value(), "mode": "text", "batch": batch, "options": options, "network": True}
        start = {"batch": batch, "agent_count": n, "duration": dur, "aspect": options.get("aspect") or "",
                 "headless": headless, "automatic": automatic}

        def work():
            self.api.post("/api/jobs", jobs)
            return self.api.post("/api/jobs/network-run", start)

        def done(_res):
            self._network_batch = None
            self.prompts.clear()
            self.prompt_images.clear()
            self.toast(f"Đã giao {len(texts)} video cho {n} đệ ({dur} giây mỗi video).")
        self._submit(work, done)

    def resume_muse_network(self):
        self.post("/api/jobs/network-resume",
                  {"headless": self.headless.isChecked(), "automatic": self.operation.currentData() == "auto"},
                  ok_message="Đang mở lại đoạn chat để nhận video (không gửi lại prompt)…")

    def stop_muse_network(self):
        self.post("/api/jobs/network-stop", {}, ok_message="Đã gửi lệnh dừng Muse Network.")

    def redownload_job(self, job_id):
        if not job_id:
            return
        self.post("/api/jobs/redownload", {"id": job_id},
                  ok_message="Đang tải lại video (không gửi lại prompt)…")

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Nhập prompt từ tệp", "", "Văn bản (*.txt *.md *.csv);;Tất cả (*)")
        if not path:
            return
        try:
            if Path(path).stat().st_size > 2_000_000:
                return self.toast("Tệp vượt quá giới hạn 2 MB. Hãy chia nhỏ tệp trước khi nhập.", True)
            with open(path, encoding="utf-8-sig") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError) as error:
            return self.toast(f"Không đọc được tệp: {error}", True)
        current = self.prompts.toPlainText().rstrip()
        self.prompts.setPlainText((current + "\n" if current else "") + text.strip())
        self.toast("Đã nhập prompt từ tệp.")

    # ---- ảnh nhân vật cố định / ảnh từng prompt ----
    def render_fixed(self):
        n = len(self.fixed)
        self.fixed_name.set_full(self.fixed[0].get("name") or "Ảnh nhân vật" if n else "Chưa có ảnh nhân vật")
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
            self.apply_fixed_to_queue()
        dlg.picked.connect(chosen)
        dlg.exec()

    def clear_fixed(self):
        self.fixed = []
        self.save_video_settings()
        self.render_fixed()
        self.apply_fixed_to_queue()

    def apply_fixed_to_queue(self):
        """Ảnh nhân vật cố định vừa đổi: áp cho mọi prompt ĐANG CHỜ (giữ ảnh riêng của prompt; ảnh Master chỉ vào prompt có
        nhân vật đó). Prompt mới thêm sau cũng nhận qua video_options()["characters"]. Không đổi tỉ lệ / thời lượng."""
        if self.provider != "muse":
            return
        tokens = [c["token"] for c in self.fixed]
        body = {"options": {"characters": tokens}, "images_only": True}

        def ok(r):
            self.fixed_over = r.get("over") or []
            updated = int(r.get("updated") or 0)
            if self.fixed_over:
                self.toast(self.over_text(self.fixed_over), True)
            elif updated:
                self.toast(f"Đã cập nhật ảnh nhân vật cho {updated} prompt đang chờ.")
            self.window.refresh()
        run_async(lambda: self.api.post("/api/jobs/apply-settings", body), ok,
                  lambda e: self.toast(f"Chưa áp được ảnh nhân vật cho hàng đợi: {e}", True))

    @staticmethod
    def over_text(over):
        names = [f"{o.get('folder')} · {o.get('name')}" if o.get("folder") else str(o.get("name")) for o in over]
        shown = ", ".join(names[:6]) + (f" và {len(names) - 6} prompt khác" if len(names) > 6 else "")
        return (f"{len(over)} prompt đang chờ sẽ vượt 10 ảnh nếu thêm ảnh nhân vật cố định nên được giữ nguyên: {shown}. "
                "Mở Prompt Studio để bỏ bớt ảnh riêng rồi chọn lại ảnh cố định.")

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
        from runner.store import ensure_prompt_video_spec
        prompts = split_prompts(self.prompts.toPlainText(), self.separator.currentData())
        if self.provider == "veo":
            if not 1 <= len(prompts) <= 200:
                return self.toast("Nhập từ 1 đến 200 prompt.", True)
            method = self.veo.get("method") or "chrome"
            veo_aspect = self.veo_aspect.currentData() or "16:9"
            enriched_veo = [ensure_prompt_video_spec(p, aspect=veo_aspect, duration=8) for p in prompts]
            veo_sig = repr([enriched_veo, self.veo_model.currentData(), veo_aspect, method])
            if not getattr(self, "_veo_pending_batch", None) or self._veo_pending_batch.get("signature") != veo_sig:
                self._veo_pending_batch = {"signature": veo_sig, "id": str(uuid.uuid4()), "enqueued": False}
            veo_batch = self._veo_pending_batch
            body = {
                "prompts": enriched_veo,
                "expected_count": len(enriched_veo),
                "model": self.veo_model.currentData(),
                "aspect": veo_aspect,
                "provider": method,
                "batch": veo_batch["id"],
            }

            def work():
                if not veo_batch.get("enqueued"):
                    self.api.post("/api/veo/enqueue", body)
                    veo_batch["enqueued"] = True
                if run:
                    self.api.post("/api/veo/start", {"provider": method})
                return veo_batch

            def veo_done(_res):
                self._veo_pending_batch = None
                self.prompts.clear()
                self.load_veo()
            return self._submit(work, veo_done)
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
        if run and not (state.get("engine") or {}).get("output_folder"):
            return self.toast("Chọn thư mục lưu trước khi chạy.", True)
        if run and state.get("muse_method") != "api" and not state.get("accounts"):  # chạy bằng API không cần tài khoản Muse
            return self.toast("Thêm tài khoản Muse trước khi chạy (hoặc chọn chạy bằng API trong Cài đặt).", True)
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
        prompts = [ensure_prompt_video_spec(p, aspect=options.get("aspect") or "", duration=options.get("duration") or 0)
                   for p in prompts]
        over = [str(i + 1) for i, imgs in enumerate(images) if len(set(options["characters"]) | set(imgs)) > 10]
        if over:
            return self.toast(f"Prompt {', '.join(over[:20])}: ảnh nhân vật cố định cộng ảnh riêng vượt quá 10 ảnh. "
                              "Bỏ bớt ảnh riêng của các prompt này hoặc bớt ảnh cố định.", True)
        signature = repr([prompts, cost, mode, images, options])
        # Cùng nội dung → cùng mã batch: backend bỏ qua lần gửi trùng (không tạo job hai lần).
        if not self.pending_batch or self.pending_batch.get("signature") != signature:
            self.pending_batch = {"signature": signature, "id": str(uuid.uuid4()), "enqueued": False}
        prefs.set_json("huy-runner-pending", self.pending_batch)
        batch_ref = self.pending_batch
        body = {"prompts": prompts, "cost": cost, "mode": mode, "batch": batch_ref["id"],
                "images": images, "sources": ["" for _ in prompts], "scene_ids": [None for _ in prompts],
                "options": options}
        start = self.start_body()

        def work():
            if not batch_ref.get("enqueued"):
                self.api.post("/api/jobs", body)
                batch_ref["enqueued"] = True
                prefs.set_json("huy-runner-pending", batch_ref)
            if run:
                self.api.post("/api/start", start)
            self.pending_batch = None
            prefs.remove("huy-runner-pending")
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
        if hasattr(self, "network_run_btn"):
            self.network_run_btn.setEnabled(False)

        def finish(*_):
            self.busy = False
            self.create_btn.setEnabled(True)
            self.add_btn.setEnabled(True)
            if hasattr(self, "network_run_btn"):
                net_running = bool(((self.state or {}).get("muse_network") or {}).get("running"))
                self.network_run_btn.setEnabled(not net_running)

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
        if getattr(self, "_loading_veo", False):
            return
        self._loading_veo = True

        def done(data):
            self._loading_veo = False
            self._got_veo(data)

        def fail(e):
            self._loading_veo = False
            self.shown.setText(str(e))
        run_async(lambda: self.api.get("/api/veo"), done, fail)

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
                "error" if j.get("status") in ("uncertain", "needs_review", "download_failed") else j.get("status"))
            return [dict(j, _group=group(j)) for j in self.veo.get("jobs") or [] if (j.get("provider") or "chrome") == method]
        jobs = [dict(j, _group=_muse_group(j.get("status"))) for j in (self.state or {}).get("jobs") or []]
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
        counts = {k: 0 for k in FILTER_STATUS}
        for j in jobs:
            counts[j["_group"]] = counts.get(j["_group"], 0) + 1
        if veo:
            total = len(jobs)
        else:
            totals = (self.state or {}).get("totals") or {}
            if totals:
                total = sum(int(v or 0) for v in totals.values())
                counts["waiting"] = int(totals.get("waiting") or 0)
                counts["running"] = int(totals.get("running") or 0) + int(totals.get("downloading") or 0)
                counts["done"] = int(totals.get("done") or 0)
                counts["error"] = (
                    int(totals.get("error") or 0)
                    + int(totals.get("needs_review") or 0)
                    + int(totals.get("download_failed") or 0)
                )
            else:
                total = len(jobs)
        labels = {"all": "Tất cả", **FILTER_STATUS, **({"running": "Chạy"} if self.compact else {})}
        for key in labels:
            n = total if key == "all" else counts.get(key, 0)
            self.filters.set_text(key, f"{labels[key]}  {n}")
        muted = colors()["muted"]
        self.heading.setText(f'Hàng đợi&nbsp;<span style="font-size:12px; font-weight:500; color:{muted}">{total} tác vụ</span>')
        query = self.search.text().lower()
        self.visible = [j for j in jobs if (self.filter == "all" or j["_group"] == self.filter)
                        and query in str(j.get("prompt", "")).lower()]
        runnable = SELECTABLE_VEO if veo else SELECTABLE_MUSE
        self.live = {j["id"] for j in jobs if j.get("status") in runnable}
        self.selected &= self.live
        if veo:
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
            active_running = int(t.get("running") or 0) + int(t.get("downloading") or 0)
            if on:
                api = self.state.get("muse_method") == "api"
                hint = (f"{active_running} {'video' if api else 'tài khoản'} đang xử lý · {int(t.get('waiting') or 0)} tác vụ đang chờ"
                        if active_running else
                        ("Đang gửi prompt cho API" if api else "Đợi tài khoản sẵn sàng và đủ ngân sách") if t.get("waiting") else
                        "Sẵn sàng nhận prompt mới")
            else:
                hint = ("Đang hoàn tất tác vụ hiện tại; đã dừng nhận thêm" if active_running else
                        "Đã dừng nhận thêm · hàng đợi được giữ lại")
        self.engine_pill.set("● Đang chạy" if on else "● Đã dừng", "ok" if on else "muted")
        project = self.v_project.text().strip()
        self.project_pill.set(f"Dự án: {project}" if project else "", "accent")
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
        dl_info = ((self.state or {}).get("engine") or {}).get("download_engine") or {}
        dl_active = int(dl_info.get("active_downloads") or 0)
        dl_queued = int(dl_info.get("queued_downloads") or 0)
        dl_speed = str(dl_info.get("live_speed_human") or "")
        dl_mb_s = float(dl_info.get("live_speed_mb_s") or 0.0)
        dl_suffix = ""
        if dl_active > 0 or dl_queued > 0 or dl_mb_s > 0.05:
            parts = []
            if dl_active > 0:
                parts.append(f"{dl_active} đang tải")
            if dl_queued > 0:
                parts.append(f"{dl_queued} chờ tải")
            if dl_speed and dl_mb_s > 0.01:
                parts.append(dl_speed)
            if parts:
                dl_suffix = " · Tải nhanh: " + " · ".join(parts)
        self.shown.setText(f"Hiển thị {n_shown} / {total} tác vụ · tự lưu trên máy{dl_suffix}")
        if dl_info:
            dl_tip = (
                f"\nSmart Download V2: hoàn tất {int(dl_info.get('completed_downloads') or 0)}"
                f" · tốc độ {dl_speed or '0 B/s'}"
            )
            hint = f"{hint}{dl_tip}"
        self.engine_pill.setToolTip(hint)
        over_ids = {j["id"] for j in jobs if j.get("status") == "waiting"}
        self.fixed_over = [o for o in self.fixed_over if o.get("id") in over_ids]
        warn = "" if veo else " ".join(x for x in (self.state.get("assign_hint") or "",
                                                   self.over_text(self.fixed_over) if self.fixed_over else "") if x)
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

    GAP = 14

    def _layout_cards(self):
        n = getattr(self, "_shown_count", 0)
        width = max(JobCard.MIN_W, (self.grid_area.width() or 900) - 22)  # trừ thanh cuộn dọc + lề phải
        cols = max(1, min(6, (width + self.GAP) // (JobCard.MIN_W + self.GAP)))
        card_w = min(JobCard.MAX_W, (width - self.GAP * (cols - 1)) // cols)
        if getattr(self, "_layout_key", None) == (n, cols, card_w):
            return
        self._layout_key = (n, cols, card_w)
        for card_w_ in self.cards:
            self.grid.removeWidget(card_w_)
        for i, card_w_ in enumerate(self.cards[:n]):
            card_w_.fit(card_w)
            self.grid.addWidget(card_w_, i // cols, i % cols, Qt.AlignLeft | Qt.AlignTop)
            card_w_.show()
        for c in range(7):
            self.grid.setColumnStretch(c, 0)
        self.grid.setColumnStretch(7, 1)  # dư bề rộng dồn sang phải: khoảng cách giữa thẻ luôn đều

    def _fill_table(self, jobs, veo):
        accounts = {a["id"]: f"Tài khoản {i + 1}" for i, a in enumerate((self.state or {}).get("accounts") or [])}
        rows = []
        for j in self.visible:
            raw_status = j.get("status")
            worker = _worker_label(j) if not veo else ""
            box = QCheckBox()
            box.setChecked(j["id"] in self.selected)
            box.setEnabled(j["id"] in self.live)
            box.toggled.connect(lambda on, i=j["id"]: self._select(i, on))
            bar = QProgressBar()
            bar.setRange(0, 100)
            if veo:
                status = VEO_STAGES.get(raw_status, raw_status)
                bar.setValue(100 if raw_status == "done" else 0)
                account = ""
                name = f"#{len(jobs) - jobs.index(j)} · {j.get('aspect', '')} · 8s"
            else:
                status = STATUS_LABEL.get(raw_status, raw_status)
                bar.setValue(job_progress(j))
                assigned = j.get("account_id") or j.get("assigned_account_id")
                account = accounts.get(assigned) or ("TK đã xóa" if assigned and raw_status != "waiting" else
                                                     (self.state.get("api_provider_name") or "API") if self.state.get("muse_method") == "api" else
                                                     "⚠ Chưa có TK" if self.state.get("assign_hint") else "Chờ tài khoản")
                if worker:
                    account = f"{worker} · {account}" if account else worker
                refs = f"{j['image_count']} ảnh tham chiếu" if j.get("image_count") else ""
                spec = " · ".join(x for x in (j.get("aspect"), f"{j['duration']:g}s" if j.get("duration") else "", j.get("resolution"), refs) if x)
                name = " · ".join(x for x in (j.get("name", ""), spec) if x)
                if self.compact:
                    name = " · ".join(x for x in (worker, j.get("name", ""), f"{j['image_count']} ảnh" if j.get("image_count") else "") if x)
            bar_kind = (
                "ok" if raw_status == "done"
                else "warn" if raw_status == "needs_review"
                else "danger" if raw_status in ("error", "download_failed")
                else ""
            )
            if bar_kind:
                bar.setProperty("kind", bar_kind)
            pill_w = Pill(status, PILL_KIND.get(raw_status, PILL_KIND.get(j["_group"], "muted")))
            tip = _status_tooltip(j)
            if tip:
                pill_w.setToolTip(tip)
            more = QToolButton()
            more.setObjectName("topIcon")
            more.setPopupMode(QToolButton.InstantPopup)
            more.setMenu(QMenu(more))
            set_icon(more, "list", "muted", size=15)
            self.fill_menu(more.menu(), j)
            if _can_redownload(j, veo):
                act_holder = QWidget()
                ah = QHBoxLayout(act_holder)
                ah.setContentsMargins(6, 0, 6, 0)
                ah.setSpacing(4)
                dl_btn = button("Tải lại", icon="download", slot=lambda _=False, jid=j["id"]: self.redownload_job(jid))
                dl_btn.setProperty("small", True)
                dl_btn.setToolTip("Chỉ tải lại video (không gửi lại prompt)")
                ah.addWidget(dl_btn, 0, Qt.AlignVCenter)
                ah.addWidget(more, 0, Qt.AlignVCenter)
                ah.addStretch(1)
                action_cell = act_holder
            else:
                action_cell = _mid(more)
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            prompt = " ".join(str(j.get("prompt") or "").split())  # một dòng; bản đầy đủ ở tooltip / Prompt Studio
            rows.append([_mid(box), name, _mid(pill_w), _mid(bar, stretch=True), prompt, account, action_cell])
        fill(self.table, rows)
        self.table.setColumnHidden(5, self.compact)
        for r_, j in enumerate(self.visible):
            item = self.table.item(r_, 4)
            if item:
                item.setToolTip(str(j.get("prompt") or "")[:4000])
            self.table.setRowHeight(r_, 52)
        head = self.table.horizontalHeader()
        for col, narrow in ((1, 128), (3, 80)):  # cửa sổ hẹp: cột cố định gọn để cột Prompt còn chỗ
            head.setSectionResizeMode(col, QHeaderView.Interactive if self.compact else QHeaderView.ResizeToContents)
            if self.compact:
                self.table.setColumnWidth(col, narrow)
        if not self.compact:
            self.table.setColumnWidth(3, 160)

    def fill_menu(self, menu, j):
        menu.clear()
        menu.addAction("Chép prompt", lambda: self._copy(j.get("prompt", "")))
        if self.provider == "veo":
            if j.get("status") == "done":
                menu.addAction("Xem video", lambda: self._open(f"/api/veo/file/{j['id']}"))
            if j.get("status") in ("error", "download_failed"):
                menu.addAction("Thử lại", lambda: self._veo("/api/veo/retry", {"id": j["id"]}))
            return
        if _can_redownload(j, False):
            menu.addAction("Tải lại", lambda jid=j["id"]: self.redownload_job(jid))
        if j.get("status") == "done" and j.get("output"):
            menu.addAction("Xem video", lambda: self._open(f"/api/media/{j['id']}"))
            menu.addAction("Tải video", lambda: self._open(f"/api/video/{j['id']}"))
        if j.get("status") == "error" and not j.get("submitted"):
            menu.addAction("Chạy lại", lambda: self.post("/api/retry", {"id": j["id"]}))
        if j.get("status") in ("done", "needs_review") or (j.get("status") == "error" and j.get("submitted")):
            menu.addAction("Tạo lại (tốn credit)…", lambda: self.rerun(j))
        source = str(j.get("source_url") or "")
        # Chưa có mã video / liên kết trò chuyện thì không có gì để lấy: không hiện nút chắc chắn báo lỗi.
        if j.get("status") == "error" and j.get("submitted") and source not in ("", "muse-api:"):
            api = source.startswith("muse-api:")
            menu.addAction("Lấy video đã tạo", lambda: self.post(
                "/api/jobs/fetch", {"id": j["id"]}, ok_message="Đang tải lại video đã đặt qua API, không đặt lại." if api
                else "Đang mở lại cuộc trò chuyện Muse để lấy video…"))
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
        live = SELECTABLE_VEO if self.provider == "veo" else SELECTABLE_MUSE
        for j in self.visible:
            if j.get("status") in live:
                (self.selected.add if on else self.selected.discard)(j["id"])
        self.render()

    def delete_selected(self):
        ids = list(self.selected)
        if not ids:
            return self.toast("Chọn ít nhất một prompt không chạy để xóa.", True)
        if self.provider == "veo":
            if not confirm(self, f"Xóa {len(ids)} prompt Veo đã chọn khỏi hàng đợi?"):
                return
            def work():
                for i in ids:
                    self.api.post("/api/veo/delete", {"id": i})
            return self.call(work, lambda _r: (self.selected.clear(), self.load_veo()),
                             ok_message=f"Đã xóa {len(ids)} prompt Veo khỏi hàng đợi.", refresh=False)
        if not confirm(self, f"Xóa {len(ids)} prompt đã chọn khỏi hàng đợi? File video đã tải sẽ được giữ nguyên trong thư mục lưu."):
            return
        self.post("/api/jobs/delete", {"ids": ids}, done=lambda _r: self.selected.clear(),
                  ok_message=f"Đã xóa {len(ids)} prompt khỏi hàng đợi.")

    def rerun(self, j):
        sent = j.get("status") in ("error", "needs_review", "download_failed")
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

    TILE = 104

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.api = page.api
        self.job = {}
        self.images = []
        self.setObjectName("pageInner")
        inner = QWidget()
        inner.setObjectName("pageInner")
        inner.setMinimumHeight(860)  # cửa sổ thấp: cuộn trang thay vì ép dẹt các ô nhập
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        area = scroll(inner)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(area)
        root = QVBoxLayout(inner)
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
        self.prompt.setMinimumHeight(260)
        self.prompt.setPlaceholderText("Nhập nội dung prompt cho cảnh này…")
        ll.addWidget(field("Prompt", self.prompt), 1)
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
        prow.addStretch(1)
        self.download_btn = button("Tải video", icon="download", slot=self.download)
        prow.addWidget(self.download_btn)
        pl.addLayout(prow)
        right.addWidget(prev)
        self.lib_btn = button("Chọn từ thư viện", icon="image", slot=self.pick_library)
        refs, rl = section("Ảnh tham chiếu", self.lib_btn)
        self.refs_title = refs.title
        ref_host = QWidget()
        self.ref_grid = QGridLayout(ref_host)
        self.ref_grid.setContentsMargins(0, 0, 6, 0)
        self.ref_grid.setSpacing(10)
        self.ref_grid.setAlignment(Qt.AlignTop)
        self.ref_area = scroll(ref_host)  # tối đa 10 ảnh: cuộn trong khung, ô ảnh không đè lên nhau
        self.ref_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.ref_area.setFrameShape(QFrame.NoFrame)
        self.ref_area.setMinimumHeight(130)
        rl.addWidget(self.ref_area, 1)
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
        self.keep_images.setChecked(True)
        status = job.get("status")
        text = STATUS_LABEL.get(status, status)
        worker = _worker_label(job)
        queued = next((j for j in self.page._jobs() if j.get("id") == job.get("id")), None) if self.page.provider == "muse" else None
        index = (queued or {}).get("_index") or int(job.get("ordinal") or 0) + 1
        scene = scene_label(job, index)
        self.st_id.set(job.get("name") or scene, job.get("folder") or "")
        sub = ("Đã tải video" if status == "done" else
               "Đang tải lại video (không gửi lại prompt)…" if status == "downloading" else
               "Lỗi tải video — bấm Tải lại" if status == "download_failed" else
               "Cần kiểm tra trạng thái trên Muse" if status == "needs_review" else
               ("Đã gửi Muse" if job.get("submitted") else "Chưa gửi Muse"))
        phase_text = job.get("phase") if status in ("running", "downloading") and job.get("phase") else sub
        if worker:
            phase_text = f"{worker} · {phase_text}" if phase_text else worker
        self.st_status.set(text, phase_text)
        cost = job.get("cost")
        accounts = (self.page.state or {}).get("accounts") or []
        acc = next((f"Tài khoản {i + 1}" for i, a in enumerate(accounts) if a["id"] == job.get("assigned_account_id")), None)
        acc_text = " · ".join(x for x in (worker, acc or "Tự động xoay nick") if x)
        self.st_cost.set(f"{float(cost):.2f}" if cost is not None else "—", acc_text)
        self.scene_pill.set(scene, "accent")
        self.status_pill.set(text, PILL_KIND.get(status, "muted"))
        self.status_pill.setToolTip(_status_tooltip(job))
        self.info.setText(
            "Prompt đang chạy: chỉ xem, chưa sửa được." if status == "running" else
            "Đang tải lại video (không gửi lại prompt): chỉ xem, vui lòng đợi tải xong." if status == "downloading" else
            "Đã có video. Tạo lại sẽ tạo video mới; video cũ vẫn giữ trong thư mục lưu." if status == "done" else
            (_status_tooltip(job) or "Cần kiểm tra trên Muse trước khi chạy lại.") if status == "needs_review" else
            (_status_tooltip(job) or "Tải video thất bại. Bấm «Tải lại» để chỉ tải lại video.") if status == "download_failed" else
            "Lỗi sau khi đã gửi lên Muse: kiểm tra Muse trước khi chạy lại." if status == "error" and job.get("submitted") else
            (job.get("error") or "Chỉ cần chỉnh prompt và ảnh tham chiếu rồi bấm Lưu thay đổi.")
        )
        self.prompt.setPlainText(job.get("prompt", ""))
        editable = self.editable()
        self.prompt.setReadOnly(not editable)
        for w in (self.keep_images, self.save_btn, self.lib_btn):
            w.setEnabled(editable)
        done = status == "done" and bool(job.get("output"))
        self.preview.set("video", seed=job.get("id"), caption=f"{scene} · {job.get('name') or ''}".strip(" ·"),
                         badge=job.get("aspect") or "", play=done)
        self._poster = poster_path(job, False) if done else None
        if self._poster:  # đã có video: xem trước bằng khung hình thật của video
            load_pixmap(self.api, self._poster, lambda px, p=self._poster: self._poster == p and self.preview.set_pixmap(px))
        elif self.images:  # ảnh về trễ khi đã mở cảnh khác thì bỏ, không vẽ nhầm cảnh
            self._poster = f"/api/library/image/{self.images[0]}"
            load_pixmap(self.api, self._poster, lambda px, p=self._poster: self._poster == p and self.preview.set_pixmap(px))
        self.download_btn.setEnabled(done)
        if status == "downloading":
            self.primary.setEnabled(False)
            self.primary.setVisible(False)
        elif status == "download_failed":
            self.primary.setText("Tải lại")
            self.primary.setEnabled(True)
            self.primary.setVisible(True)
        elif status == "error" and not job.get("submitted"):
            self.primary.setText("Chạy cảnh")
            self.primary.setEnabled(True)
            self.primary.setVisible(True)
        elif status in ("done", "needs_review") or (status == "error" and job.get("submitted")):
            self.primary.setText("Tạo lại cảnh")
            self.primary.setEnabled(True)
            self.primary.setVisible(True)
        elif status == "waiting" and not ((self.page.state or {}).get("engine") or {}).get("enabled"):
            self.primary.setText("Bật bộ chạy")
            self.primary.setEnabled(True)
            self.primary.setVisible(True)
        else:
            self.primary.setEnabled(False)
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
            tile.setFixedHeight(self.TILE)
            tl = QVBoxLayout(tile)
            tl.setContentsMargins(0, 0, 0, 0)
            art = SceneArt(self.TILE, radius=10, round_bottom=True)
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
            add = QPushButton("+\nThêm ảnh")
            add.setToolTip("Từ thư viện hoặc tệp")
            add.setObjectName("addTile")
            add.setFixedHeight(self.TILE)
            add.setCursor(Qt.PointingHandCursor)
            add.clicked.connect(self.add_image_menu)
            tiles.append(add)
        if not tiles:
            tiles.append(label("Cảnh này không có ảnh tham chiếu.", "muted"))
        cols = 3 if len(tiles) > 2 else 2
        for i, w in enumerate(tiles):
            self.ref_grid.addWidget(w, i // cols, i % cols)
        self.refs_title.setText(f"Ảnh tham chiếu · {len(self.images)}/10" if self.images else "Ảnh tham chiếu")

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

        job_id = self.job.get("id")

        def done(image):
            if self.job.get("id") != job_id:  # đã mở cảnh khác trong lúc tải ảnh lên
                return self.page.toast("Ảnh đã vào thư viện nhưng chưa gắn vì bạn đã mở cảnh khác.", True)
            if image["token"] in self.images:
                return
            if len(self.images) >= 10:
                return self.page.toast("Mỗi cảnh tối đa 10 ảnh.", True)
            self.images.append(image["token"])
            self.render_refs()
        run_async(lambda: self.api.post("/api/image-upload", raw=data, headers={"Content-Type": "application/octet-stream"}),
                  done, lambda e: self.page.toast(e, True))

    def save(self):
        if not self.prompt.toPlainText().strip():
            return self.page.toast("Prompt không được để trống.", True)
        chosen_images = list(self.images) if self.keep_images.isChecked() else []
        body = {"id": self.job["id"], "prompt": self.prompt.toPlainText(),
                "images": chosen_images,
                "mode": "image" if chosen_images else "text",
                "account_id": self.job.get("assigned_account_id") if self.job.get("assigned_manual") else None}
        self.page.post("/api/jobs/update", body, done=lambda _r: self.page.open_detail(self.job), ok_message="Đã lưu prompt.")

    def unsaved(self):
        """Người dùng đã sửa chữ / ảnh của cảnh mà chưa bấm Lưu thay đổi."""
        images = list(self.images) if self.keep_images.isChecked() else []
        return self.editable() and (self.prompt.toPlainText().strip() != str(self.job.get("prompt") or "").strip()
                                    or images != list(self.job.get("images") or []))

    def primary_action(self):
        j = self.job
        status = j.get("status")
        if self.unsaved():
            return self.page.toast("Cảnh có thay đổi chưa lưu. Bấm «Lưu thay đổi» trước khi chạy để không chạy nội dung cũ.", True)
        if status == "download_failed":
            self.page.redownload_job(j["id"])
        elif status == "error" and not j.get("submitted"):
            self.page.post("/api/retry", {"id": j["id"]}, done=lambda _r: self.page.open_detail(j))
        elif status in ("done", "needs_review") or (status == "error" and j.get("submitted")):
            self.page.rerun(j)
        elif status == "waiting":
            self.page.post("/api/start", self.page.start_body(), ok_message="Đã bật bộ chạy.")

    def play(self):
        if self.job.get("status") == "done" and self.job.get("output"):
            self.page._open(f"/api/media/{self.job['id']}")

    def download(self):
        if self.job.get("status") == "done" and self.job.get("output"):
            self.page._open(f"/api/video/{self.job['id']}")
