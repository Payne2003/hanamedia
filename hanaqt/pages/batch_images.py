"""Tạo ảnh hàng loạt (Batch Images) — chạy N đệ Muse Network song song qua đoạn chat phụ."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

try:
    from shiboken6 import isValid as _qt_is_valid
except ImportError:  # pragma: no cover
    def _qt_is_valid(_obj) -> bool:
        return True

from .. import icons
from ..api import ApiError, run_async
from ..base import Page, scroll
from ..i18n import i18n
from ..settings_store import prefs
from ..widgets import (
    Pill,
    button,
    confirm,
    field,
    hline,
    label,
    page_header,
    set_icon,
    table,
    themed,
)

ASPECT_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4")

FILTER_OPTIONS = [
    ("all", "Tất cả"),
    ("waiting", "Chờ"),
    ("running", "Đang chạy"),
    ("done", "Xong"),
    ("error", "Lỗi"),
    ("needs_review", "Cần kiểm tra"),
]

STATUS_LABELS = {
    "waiting": "Chờ",
    "queued": "Chờ",
    "pending": "Chờ",
    "submitting": "Đang gửi",
    "sending": "Đang gửi",
    "running": "Đang tạo",
    "generating": "Đang tạo",
    "polling": "Đang tạo",
    "downloading": "Đang tải",
    "done": "Xong",
    "completed": "Xong",
    "download_failed": "Lỗi tải",
    "needs_review": "Cần kiểm tra",
    "uncertain": "Cần kiểm tra",
    "error": "Lỗi",
    "failed": "Lỗi",
}

STATUS_KINDS = {
    "waiting": "muted",
    "queued": "muted",
    "pending": "muted",
    "submitting": "info",
    "sending": "info",
    "running": "accent",
    "generating": "accent",
    "polling": "accent",
    "downloading": "info",
    "done": "ok",
    "completed": "ok",
    "download_failed": "warn",
    "needs_review": "warn",
    "uncertain": "warn",
    "error": "danger",
    "failed": "danger",
}

RUNNING_STATUSES = frozenset({"submitting", "sending", "running", "generating", "polling", "downloading"})
WAITING_STATUSES = frozenset({"waiting", "queued", "pending"})
DONE_STATUSES = frozenset({"done", "completed"})
REVIEW_STATUSES = frozenset({"needs_review", "uncertain"})
ERROR_STATUSES = frozenset({"error", "failed", "download_failed"})

PREF_AGENTS_KEY = "hana-batch-image-agents"
PREF_ASPECT_KEY = "hana-batch-image-aspect"
PREF_ACCOUNT_KEY = "hana-batch-image-account"
PREF_DRAFT_KEY = "hana-batch-image-draft"

MAX_REF_IMAGES = 10
MAX_IMAGE_BYTES = 10_000_000
MAX_TXT_BYTES = 2_000_000
MAX_THUMB_CACHE = 120

DEFAULT_WARN_NOTE = "Lỗi tạo ảnh được tách biệt hoàn toàn — không làm dừng hàng đợi video đang chạy."
APPROVAL_PHASE_KEYWORDS = ("phê duyệt", "chat chính", "chấp nhận")


def _is_approval_phase(text: str) -> bool:
    """Nhận biết chuỗi phase đang chờ phê duyệt / chấp nhận gửi file ở Đoạn chat chính."""
    lower = str(text or "").strip().lower()
    if not lower:
        return False
    return any(kw in lower for kw in APPROVAL_PHASE_KEYWORDS)


def parse_prompts(text: str) -> list[str]:
    """Tách văn bản thành danh sách prompt không rỗng theo từng dòng."""
    return [line.strip() for line in re.split(r"\r?\n", str(text or "")) if line.strip()]


def short_prompt(text: str, limit: int = 84) -> str:
    """Rút gọn prompt thành một dòng để hiển thị gọn trong bảng."""
    one_line = " ".join(str(text or "").split())
    return one_line if len(one_line) <= limit else one_line[: limit - 1] + "…"


def status_group(status: str) -> str:
    """Nhóm trạng thái chi tiết về 5 nhóm bộ lọc chính."""
    st = str(status or "waiting").strip().lower()
    if st in WAITING_STATUSES:
        return "waiting"
    if st in RUNNING_STATUSES:
        return "running"
    if st in DONE_STATUSES:
        return "done"
    if st in REVIEW_STATUSES:
        return "needs_review"
    if st in ERROR_STATUSES:
        return "error"
    return "waiting"


def status_label(status: str) -> str:
    """Nhãn tiếng Việt cho từng trạng thái chi tiết."""
    st = str(status or "waiting").strip().lower()
    return STATUS_LABELS.get(st, st or "Chờ")


def status_kind(status: str) -> str:
    """Màu pill cho từng trạng thái."""
    st = str(status or "waiting").strip().lower()
    return STATUS_KINDS.get(st, "muted")


def _extract_token(item) -> str:
    if isinstance(item, dict):
        return str(item.get("token") or "")
    return str(item or "")


def _panel_scroll(inner: QWidget):
    """Vùng cuộn trong suốt đặt bên trong thẻ #section."""
    area = scroll(inner)
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    area.setStyleSheet("QScrollArea { background: transparent; border: 0; }")
    area.viewport().setAutoFillBackground(False)
    return area


def _mid(widget: QWidget, stretch: bool = False) -> QWidget:
    """Ô bảng: canh giữa theo chiều dọc mà không kéo giãn chiều cao widget."""
    holder = QWidget()
    lay = QHBoxLayout(holder)
    lay.setContentsMargins(6, 0, 6, 0)
    lay.setSpacing(4)
    if stretch:
        lay.addWidget(widget, 1, Qt.AlignVCenter)
    else:
        lay.addWidget(widget, 0, Qt.AlignVCenter)
        lay.addStretch(1)
    return holder


class _ElidedLabel(QLabel):
    """Một dòng chữ tự cắt '…' theo bề rộng khả dụng, không đẩy rộng khung cha."""

    def __init__(self, kind: str | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        if kind:
            self.setObjectName(kind)
        self._full = ""
        self.setMinimumWidth(10)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def set_full(self, text: str) -> None:
        self._full = str(text or "")
        self.setToolTip(self._full if len(self._full) > 22 else "")
        self._elide()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        self.setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(10, self.width())))


def _compact_tool_button(
    text: str,
    *,
    primary: bool = False,
    icon: str | None = None,
    slot=None,
    tip: str | None = None,
) -> QPushButton:
    """Nút thao tác gọn cho thanh công cụ Hàng đợi — không bị cắt chữ ở bề rộng 290px+."""
    btn = button(text, primary=primary, icon=icon, slot=slot, tip=tip)
    btn.setProperty("small", True)
    if icon:
        set_icon(btn, icon, "accent_text" if primary else "text", size=11)
        btn.setText(text)
    btn.setStyleSheet('QPushButton[small="true"] { padding: 4px 4px; font-size: 11px; }')
    return btn


class _CompactFilterBar(QFrame):
    """Thanh lọc 2 hàng × 3 cột theo theme (không thanh cuộn ngang, không cắt chữ ở màn 1280px)."""

    changed = Signal(str)

    def __init__(
        self,
        options,
        current: str | None = None,
        columns: int = 3,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("segmented")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._columns = max(1, int(columns))
        self.lay = QGridLayout(self)
        self.lay.setContentsMargins(4, 4, 4, 4)
        self.lay.setHorizontalSpacing(3)
        self.lay.setVerticalSpacing(3)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        self.setStyleSheet("QFrame#segmented QPushButton { padding: 4px 5px; font-size: 11px; }")
        self.set_options(options, current)

    def set_options(self, options, current: str | None = None) -> None:
        keep = current or self.current()
        for btn in self.buttons.values():
            self.group.removeButton(btn)
            self.lay.removeWidget(btn)
            btn.deleteLater()
        self.buttons = {}
        for idx, opt in enumerate(options):
            key, text = opt if isinstance(opt, (tuple, list)) else (opt, opt)
            btn = QPushButton(str(text), self)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            btn.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
            self.group.addButton(btn)
            row_idx, col_idx = divmod(idx, self._columns)
            self.lay.addWidget(btn, row_idx, col_idx)
            self.buttons[key] = btn
        if self._columns == 3:
            # Cột 2 chứa nhãn dài nhất ("Đang chạy", "Cần kiểm tra") nên ưu tiên bề rộng hơn.
            self.lay.setColumnStretch(0, 10)
            self.lay.setColumnStretch(1, 8)
            self.lay.setColumnStretch(2, 14)
        else:
            for col_idx in range(self._columns):
                self.lay.setColumnStretch(col_idx, 1)
        if self.buttons:
            self.set_current(keep if keep in self.buttons else next(iter(self.buttons)))

    def set_text(self, key: str, text: str) -> None:
        btn = self.buttons.get(key)
        if btn is not None:
            btn.setText(str(text))

    def current(self) -> str | None:
        for key, btn in self.buttons.items():
            if btn.isChecked():
                return key
        return None

    def set_current(self, key: str) -> None:
        btn = self.buttons.get(key)
        if btn is not None:
            btn.setChecked(True)


class ResultImageCard(QFrame):
    """Thẻ xem trước ảnh kết quả trong Mục 4 (luôn có parent để không bật cửa sổ riêng)."""

    THUMB_H = 108

    def __init__(self, page: BatchImagesPage, parent: QWidget):
        super().__init__(parent)
        self.page = page
        self.job: dict = {}
        self._file_path: str = ""
        self.setObjectName("jobCard")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self.thumb = QLabel(self)
        self.thumb.setObjectName("refThumb")
        self.thumb.setMinimumWidth(60)
        self.thumb.setFixedHeight(self.THUMB_H)
        self.thumb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setCursor(Qt.PointingHandCursor)
        self.thumb.mouseReleaseEvent = self._on_thumb_click
        lay.addWidget(self.thumb)

        meta = QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(6)
        self.ordinal_lbl = label("#001", "sceneNo", wrap=False)
        self.worker_pill = Pill("", "accent")
        meta.addWidget(self.ordinal_lbl)
        meta.addStretch(1)
        meta.addWidget(self.worker_pill)
        lay.addLayout(meta)

        self.filename_lbl = _ElidedLabel("small", self)
        lay.addWidget(self.filename_lbl)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 2, 0, 0)
        actions.setSpacing(6)
        self.regen_btn = button("Tạo lại", icon="refresh", slot=self._on_regenerate)
        self.regen_btn.setProperty("small", True)
        self.redownload_btn = button("Tải lại", icon="download", slot=self._on_redownload)
        self.redownload_btn.setProperty("small", True)
        actions.addWidget(self.regen_btn, 1)
        actions.addWidget(self.redownload_btn, 1)
        lay.addLayout(actions)

        themed(self.thumb, self._refresh_placeholder_theme)

    def _refresh_placeholder_theme(self, palette) -> None:
        if not self._file_path or not os.path.isfile(self._file_path):
            self.thumb.setPixmap(icons.pixmap("image", palette["faint"], 26))

    def _render_thumb(self) -> None:
        if not self._file_path or not os.path.isfile(self._file_path):
            self._refresh_placeholder_theme(self.page._palette())
            return
        w = max(96, self.thumb.width() - 4) if self.thumb.width() > 20 else 144
        h = self.THUMB_H - 4
        px = self.page._load_thumb(self._file_path, w, h)
        if px is not None and not px.isNull():
            self.thumb.setPixmap(px)
            self.thumb.setText("")
        else:
            self.thumb.setPixmap(QPixmap())
            self.thumb.setText("Không đọc được ảnh")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._file_path and os.path.isfile(self._file_path):
            self._render_thumb()

    def bind(self, job: dict, ordinal: int) -> None:
        self.job = dict(job)
        status = str(job.get("status") or "done").lower()
        file_path = str(job.get("file_path") or job.get("output_path") or job.get("output") or "")
        self._file_path = file_path
        worker = str(job.get("worker_name") or job.get("worker") or job.get("agent_name") or "").strip()
        prompt = str(job.get("prompt") or "")

        self.ordinal_lbl.setText(f"#{ordinal:03d}")
        if worker:
            self.worker_pill.set(worker, "accent")
        else:
            self.worker_pill.set("—", "muted")

        exists = bool(file_path) and os.path.isfile(file_path)
        if exists:
            short_name = Path(file_path).name
            self.filename_lbl.set_full(short_name)
            self._render_thumb()
            self.thumb.setToolTip(f"Bấm để mở ảnh: {file_path}")
        else:
            short_name = Path(file_path).name if file_path else "Thiếu file ảnh"
            self.filename_lbl.set_full(short_name)
            self._refresh_placeholder_theme(self.page._palette())
            self.thumb.setToolTip(job.get("error") or "Chưa có file ảnh trên máy")

        tip = "\n".join(x for x in (short_name, short_prompt(prompt, 160), str(job.get("error") or "")) if x)
        self.setToolTip(tip)

        need_redownload = (not exists) or status == "download_failed"
        self.redownload_btn.setVisible(need_redownload)

    def _on_thumb_click(self, event) -> None:
        if event.button() == Qt.LeftButton and self._file_path and os.path.isfile(self._file_path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(self._file_path)))

    def _on_regenerate(self) -> None:
        if self.job:
            self.page.regenerate_job(self.job)

    def _on_redownload(self) -> None:
        if self.job:
            self.page.redownload_job(self.job)


class BatchImagesPage(Page):
    """Trang Tạo ảnh hàng loạt: 4 mục ngang (Nhập dữ liệu · Thiết lập · Hàng đợi · Kết quả)."""

    key = "batch_images"
    title = "Tạo ảnh hàng loạt"

    def __init__(self, window):
        super().__init__(window)
        self.ref_tokens: list[str] = []
        self._ref_names: dict[str, str] = {}
        self._batch_state: dict = {"jobs": [], "settings": {}, "running": False}
        self._jobs_all: list[dict] = []
        self._jobs_visible: list[dict] = []
        self._filter: str = "all"
        self._syncing_settings: bool = False
        self._settings_loaded: bool = False
        self._saving_settings: bool = False
        self._loading_batch: bool = False
        self._submitting: bool = False
        self._last_fetch_ts: float = 0.0
        self._state_endpoint: str = "/api/batch-images"
        self._pending_account_id: str = str(prefs.get(PREF_ACCOUNT_KEY, "") or "")
        self._thumb_cache: dict[tuple[str, float, int, int], QPixmap] = {}
        self._result_cards: list[ResultImageCard] = []
        self._result_signature: tuple = ()
        self._table_signature: tuple = ()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        page_inner = QWidget(self)
        page_inner.setObjectName("pageInner")
        outer.addWidget(page_inner)

        root = QVBoxLayout(page_inner)
        root.setContentsMargins(20, 20, 20, 12)
        root.setSpacing(12)

        # ---- đầu trang ----
        self.open_folder_btn = button("Mở thư mục ảnh", icon="folder", slot=self.open_folder)
        self.open_folder_btn.setText("Mở thư mục ảnh")
        self.run_btn = button("Chạy", primary=True, icon="play", slot=self.start_queue)
        self.stop_btn = button("Dừng", icon="pause", slot=self.stop_queue)
        self.header = page_header(
            "Workspace / Production",
            "Tạo ảnh hàng loạt",
            "Chạy N đệ Muse Network cùng lúc qua đoạn chat phụ · Tự động tải vào <thư mục lưu>/Anh/",
            [self.open_folder_btn, self.run_btn, self.stop_btn],
        )
        root.addWidget(self.header)

        # ---- thanh trạng thái gọn ----
        status_bar = QHBoxLayout()
        status_bar.setContentsMargins(0, 0, 0, 0)
        status_bar.setSpacing(10)
        self.status_pill = Pill("Sẵn sàng", "muted")
        self.stats_label = label("Chờ: 0 · Đang chạy: 0 · Xong: 0 · Lỗi: 0 · Cần kiểm tra: 0", "small", wrap=False)
        self._warn_note_mode: str = "default"
        self.warn_note = label(DEFAULT_WARN_NOTE, "small", wrap=True)
        self.warn_note.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.warn_note.setMinimumWidth(0)
        self.warn_note.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        themed(self.warn_note, self._refresh_warn_note_style)
        status_bar.addWidget(self.status_pill)
        status_bar.addWidget(self.stats_label)
        status_bar.addWidget(self.warn_note, 1)
        root.addLayout(status_bar)

        # ---- 4 mục ngang ----
        self.splitter = QSplitter(Qt.Horizontal, page_inner)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(8)
        self.splitter.setStyleSheet("QSplitter::handle { background: transparent; }")

        self.section_input = self._build_section_input()
        self.section_settings = self._build_section_settings()
        self.section_queue = self._build_section_queue()
        self.section_results = self._build_section_results()

        for idx, (panel, stretch, min_w) in enumerate((
            (self.section_input, 22, 190),
            (self.section_settings, 18, 170),
            (self.section_queue, 34, 290),
            (self.section_results, 26, 210),
        )):
            panel.setMinimumWidth(min_w)
            self.splitter.addWidget(panel)
            self.splitter.setStretchFactor(idx, stretch)
        self.splitter.setSizes([250, 210, 420, 320])
        root.addWidget(self.splitter, 1)

        # ---- đồng hồ làm mới nhẹ khi trang đang mở ----
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(2500)
        self._poll_timer.timeout.connect(self._poll_tick)

        self._render_ref_chips()
        self._on_prompts_changed()
        self._update_controls()
        i18n.languageChanged.connect(self.retranslate)

    # ==================================================================
    # Dựng 4 mục ngang
    # ==================================================================
    def _build_section_input(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("section")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(14, 14, 14, 8)
        lay.setSpacing(8)

        self.sec1_title = label("1. Nhập dữ liệu", "h2", wrap=False)
        lay.addWidget(self.sec1_title)

        p_head = QHBoxLayout()
        p_head.setContentsMargins(0, 0, 0, 0)
        p_head.setSpacing(6)
        self.prompts_lbl = label("Prompt tạo ảnh", "fieldLabel", wrap=False)
        self.prompt_count = label("0 prompt", "small", wrap=False)
        p_head.addWidget(self.prompts_lbl)
        p_head.addStretch(1)
        p_head.addWidget(self.prompt_count)
        lay.addLayout(p_head)

        self.prompts_edit = QPlainTextEdit()
        self.prompts_edit.setPlaceholderText("Dán nhiều prompt, mỗi dòng 1 ảnh...")
        self.prompts_edit.setMinimumHeight(140)
        self.prompts_edit.setPlainText(str(prefs.get(PREF_DRAFT_KEY, "") or ""))
        self.prompts_edit.textChanged.connect(self._on_prompts_changed)
        lay.addWidget(self.prompts_edit, 1)

        txt_row = QHBoxLayout()
        txt_row.setContentsMargins(0, 0, 0, 0)
        txt_row.setSpacing(6)
        self.import_txt_btn = button("Nhập file TXT", icon="upload", slot=self.import_txt)
        self.import_txt_btn.setProperty("small", True)
        self.clear_prompts_btn = button("Xóa trắng", icon="x", slot=self.clear_prompts)
        self.clear_prompts_btn.setProperty("small", True)
        txt_row.addWidget(self.import_txt_btn)
        txt_row.addWidget(self.clear_prompts_btn)
        txt_row.addStretch(1)
        lay.addLayout(txt_row)

        lay.addWidget(hline())

        self.ref_title = label("Ảnh tham chiếu (nếu cần)", "fieldLabel", wrap=False)
        lay.addWidget(self.ref_title)

        ref_btns = QHBoxLayout()
        ref_btns.setContentsMargins(0, 0, 0, 0)
        ref_btns.setSpacing(6)
        self.add_ref_btn = button("+ Thêm ảnh", icon="image", slot=self.add_ref_images)
        self.add_ref_btn.setProperty("small", True)
        self.clear_ref_btn = button("Xóa ảnh", icon="trash", slot=self.clear_ref_images)
        self.clear_ref_btn.setProperty("small", True)
        ref_btns.addWidget(self.add_ref_btn)
        ref_btns.addWidget(self.clear_ref_btn)
        ref_btns.addStretch(1)
        lay.addLayout(ref_btns)

        self.ref_chips_box = QWidget()
        self.ref_chips_layout = QVBoxLayout(self.ref_chips_box)
        self.ref_chips_layout.setContentsMargins(0, 2, 0, 2)
        self.ref_chips_layout.setSpacing(5)
        lay.addWidget(self.ref_chips_box)
        lay.addStretch(1)

        pl.addWidget(_panel_scroll(inner), 1)

        # Nút thao tác cố định ở chân mục 1
        foot = QVBoxLayout()
        foot.setContentsMargins(14, 8, 14, 14)
        foot.setSpacing(6)
        self.add_and_run_btn = button(
            "Thêm & Chạy ngay",
            primary=True,
            icon="zap",
            slot=lambda: self.enqueue_prompts(start_now=True),
        )
        self.add_only_btn = button(
            "Chỉ thêm vào hàng đợi",
            icon="plus",
            slot=lambda: self.enqueue_prompts(start_now=False),
        )
        foot.addWidget(self.add_and_run_btn)
        foot.addWidget(self.add_only_btn)
        pl.addLayout(foot)
        return panel

    def _build_section_settings(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("section")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        self.sec2_title = label("2. Thiết lập", "h2", wrap=False)
        lay.addWidget(self.sec2_title)

        self.account_combo = QComboBox()
        self.account_combo.addItem("Tự động / Xoay vòng", "")
        self.account_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.account_combo.setMinimumContentsLength(6)
        self.account_field = field("Tài khoản Muse", self.account_combo)
        lay.addWidget(self.account_field)

        self.agent_spin = QSpinBox()
        self.agent_spin.setRange(1, 50)
        self.agent_spin.setValue(self._load_saved_agent_count())
        self.agent_field = field("Số đệ (N)", self.agent_spin)
        lay.addWidget(self.agent_field)

        self.aspect_combo = QComboBox()
        for ratio in ASPECT_RATIOS:
            self.aspect_combo.addItem(ratio, ratio)
        saved_aspect = str(prefs.get(PREF_ASPECT_KEY, "16:9") or "16:9")
        idx = self.aspect_combo.findData(saved_aspect)
        self.aspect_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.aspect_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.aspect_combo.setMinimumContentsLength(5)
        lay.addWidget(field("Tỉ lệ khung hình", self.aspect_combo))

        self.provider_combo = QComboBox()
        self.provider_combo.addItem("Google Flow (Veo 3, miễn phí)", "flow")
        self.provider_combo.addItem("Muse Network (cũ)", "muse")
        lay.addWidget(field("Nguồn tạo ảnh", self.provider_combo))

        self.tabs_combo = QComboBox()
        self.tabs_combo.addItem("1 tab", 1)
        self.tabs_combo.addItem("2 tab (thử nghiệm)", 2)
        self.tabs_field = field("Số tab", self.tabs_combo)
        lay.addWidget(self.tabs_field)

        self.queue_check = QCheckBox("Xếp hàng theo đệ")
        self.queue_check.setToolTip("Đệ nào xong thì nhận ảnh kế tiếp ngay trong cùng đoạn chat.")
        lay.addWidget(self.queue_check)

        lay.addWidget(hline())

        self.folder_edit = QLineEdit()
        self.folder_edit.setReadOnly(True)
        self.folder_edit.setPlaceholderText("Chưa chọn thư mục lưu…")
        lay.addWidget(field("Thư mục lưu", self.folder_edit))

        self.pick_folder_btn = button("Chọn thư mục", icon="folder", slot=self.pick_folder)
        self.pick_folder_btn.setProperty("small", True)
        lay.addWidget(self.pick_folder_btn)

        self.folder_hint = label("Ảnh tự lưu vào <thư mục lưu>/Anh/ (001_, 002_...)", "small")
        lay.addWidget(self.folder_hint)

        lay.addStretch(1)

        # Kết nối tín hiệu sau khi khởi tạo giá trị mặc định
        self.account_combo.currentIndexChanged.connect(self._on_setting_changed)
        self.agent_spin.valueChanged.connect(self._on_agent_count_changed)
        self.aspect_combo.currentIndexChanged.connect(self._on_setting_changed)
        self.queue_check.toggled.connect(self._on_setting_changed)
        self.tabs_combo.currentIndexChanged.connect(self._on_setting_changed)
        self.provider_combo.currentIndexChanged.connect(self._on_setting_changed)
        self.provider_combo.currentIndexChanged.connect(self._sync_provider_view)
        self._sync_provider_view()

        pl.addWidget(_panel_scroll(inner), 1)
        return panel

    def _sync_provider_view(self, *_args) -> None:
        """Google Flow không dùng tài khoản Muse, số đệ, số tab hay xếp hàng: ẩn các mục đó để giao diện gọn."""
        muse_only = self.provider_combo.currentData() != "flow"
        for widget in (self.account_field, self.agent_field, self.tabs_field, self.queue_check):
            widget.setVisible(muse_only)

    def _build_section_queue(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("section")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(4)
        self.sec3_title = label("3. Hàng đợi", "h2", wrap=False)
        self.queue_run_btn = _compact_tool_button(
            "Chạy",
            primary=True,
            icon="play",
            slot=self.start_queue,
            tip="Bắt đầu chạy hàng đợi tạo ảnh",
        )
        self.queue_stop_btn = _compact_tool_button(
            "Dừng",
            icon="pause",
            slot=self.stop_queue,
            tip="Dừng hàng đợi tạo ảnh",
        )
        head.addWidget(self.sec3_title, 1)
        head.addWidget(self.queue_run_btn)
        head.addWidget(self.queue_stop_btn)
        lay.addLayout(head)

        tools = QHBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(3)
        self.retry_failed_btn = _compact_tool_button(
            "Chạy lại lỗi",
            icon="refresh",
            slot=self.retry_failed,
            tip="Chạy lại các ảnh bị lỗi",
        )
        self.delete_selected_btn = _compact_tool_button(
            "Xóa chọn",
            icon="trash",
            slot=self.delete_selected,
            tip="Xóa các tác vụ đã chọn khỏi hàng đợi",
        )
        self.clear_done_btn = _compact_tool_button(
            "Xóa xong",
            icon="x",
            slot=self.clear_done,
            tip="Xóa các tác vụ đã xong khỏi danh sách",
        )
        tools.addWidget(self.retry_failed_btn)
        tools.addWidget(self.delete_selected_btn)
        tools.addWidget(self.clear_done_btn)
        tools.addStretch(1)
        lay.addLayout(tools)

        self.filter_tabs = _CompactFilterBar(FILTER_OPTIONS, current="all", columns=3, parent=panel)
        self.filter_tabs.changed.connect(self.set_filter)
        lay.addWidget(self.filter_tabs)

        self.queue_table = table(["#", "Prompt", "Trạng thái", "Đệ làm", "Thao tác"], stretch_col=1)
        self.queue_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.queue_table.setWordWrap(False)
        self.queue_table.setTextElideMode(Qt.ElideRight)
        self.queue_table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.queue_table.verticalHeader().setDefaultSectionSize(42)
        self.queue_table.itemSelectionChanged.connect(self._update_controls)
        lay.addWidget(self.queue_table, 1)
        return panel

    def _build_section_results(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("section")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        self.sec4_title = label("4. Kết quả", "h2", wrap=False)
        self.result_count = label("0 ảnh", "small", wrap=False)
        head.addWidget(self.sec4_title)
        head.addStretch(1)
        head.addWidget(self.result_count)
        lay.addLayout(head)

        res_tools = QHBoxLayout()
        res_tools.setContentsMargins(0, 0, 0, 0)
        res_tools.setSpacing(4)
        self.result_open_btn = _compact_tool_button("Mở thư mục ảnh", icon="folder", slot=self.open_folder)
        self.result_open_btn.setText("Mở thư mục ảnh")
        res_tools.addWidget(self.result_open_btn)
        res_tools.addStretch(1)
        lay.addLayout(res_tools)

        self._result_host = QWidget()
        self.result_grid = QGridLayout(self._result_host)
        self.result_grid.setContentsMargins(0, 2, 4, 6)
        self.result_grid.setHorizontalSpacing(8)
        self.result_grid.setVerticalSpacing(8)
        self.result_grid.setAlignment(Qt.AlignTop)
        self.result_grid.setColumnStretch(0, 1)
        self.result_grid.setColumnStretch(1, 1)

        self.result_empty = label("Chưa có ảnh hoàn tất. Ảnh tải về sẽ hiển thị tại đây.", "muted")
        self.result_empty.setAlignment(Qt.AlignCenter)
        self.result_empty.setContentsMargins(8, 28, 8, 8)
        self.result_grid.addWidget(self.result_empty, 0, 0, 1, 2)

        self.result_area = _panel_scroll(self._result_host)
        lay.addWidget(self.result_area, 1)
        return panel

    # ==================================================================
    # Vòng đời trang (Page lifecycle)
    # ==================================================================
    def _alive(self) -> bool:
        try:
            return bool(_qt_is_valid(self))
        except RuntimeError:
            return False

    @staticmethod
    def _palette() -> dict:
        from ..widgets import colors
        return colors()

    @staticmethod
    def _load_saved_agent_count() -> int:
        raw = prefs.get(PREF_AGENTS_KEY, 5)
        try:
            val = int(raw)
        except (TypeError, ValueError):
            val = 5
        return max(1, min(50, val))

    def on_show(self) -> None:
        super().on_show()
        self.refresh_batch(quiet=True)
        if not self._poll_timer.isActive():
            self._poll_timer.start()

    def on_hide(self) -> None:
        super().on_hide()
        if self._poll_timer.isActive():
            self._poll_timer.stop()

    def on_state(self, state) -> None:
        super().on_state(state)
        if not isinstance(state, dict) or not self._alive():
            return
        self._sync_accounts(state.get("accounts") or [])
        bi_state = state.get("batch_images") or {}
        if "tabs" in bi_state and not self._saving_settings:
            idx = self.tabs_combo.findData(int(bi_state.get("tabs") or 1))
            self.tabs_combo.blockSignals(True)
            self.tabs_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.tabs_combo.blockSignals(False)
        if "provider" in bi_state and not self._saving_settings:
            pidx = self.provider_combo.findData(str(bi_state.get("provider") or "flow"))
            self.provider_combo.blockSignals(True)
            self.provider_combo.setCurrentIndex(pidx if pidx >= 0 else 0)
            self.provider_combo.blockSignals(False)
            self._sync_provider_view()
        if "queue_per_worker" in bi_state and not self._saving_settings:
            self.queue_check.blockSignals(True)
            self.queue_check.setChecked(bool(bi_state.get("queue_per_worker")))
            self.queue_check.blockSignals(False)
        engine_folder = str(((state.get("engine") or {}).get("output_folder")) or "").strip()
        if engine_folder and not self.folder_edit.text().strip():
            self.folder_edit.setText(engine_folder)
            self.folder_edit.setToolTip(engine_folder)

        bi = state.get("batch_images")
        if isinstance(bi, dict):
            if "jobs" in bi or "items" in bi:
                self._apply_batch_state(bi)
            else:
                self._apply_summary_hint(bi)
                if self.visible_now and (time.monotonic() - self._last_fetch_ts) >= 2.0:
                    self.refresh_batch(quiet=True)
        elif self.visible_now and (time.monotonic() - self._last_fetch_ts) >= 2.5:
            self.refresh_batch(quiet=True)

    def retranslate(self, _locale: str = "") -> None:
        if not self._alive():
            return
        try:
            self.header.title.setText("Tạo ảnh hàng loạt")
            self.header.subtitle.setText(
                "Chạy N đệ Muse Network cùng lúc qua đoạn chat phụ · Tự động tải vào <thư mục lưu>/Anh/"
            )
            self.open_folder_btn.setText("Mở thư mục ảnh")
            self.result_open_btn.setText("Mở thư mục ảnh")
            self.sec1_title.setText("1. Nhập dữ liệu")
            self.sec2_title.setText("2. Thiết lập")
            self.sec3_title.setText("3. Hàng đợi")
            self.sec4_title.setText("4. Kết quả")
        except RuntimeError:
            return

    def _poll_tick(self) -> None:
        if not self._alive() or not self.visible_now:
            return
        self.refresh_batch(quiet=True)

    # ==================================================================
    # Đồng bộ tài khoản & thiết lập
    # ==================================================================
    def _sync_accounts(self, accounts: list) -> None:
        current = str(self.account_combo.currentData() or "")
        wanted = [("", "Tự động / Xoay vòng")]
        for idx, acc in enumerate(accounts):
            if not isinstance(acc, dict) or not acc.get("id"):
                continue
            email = str(acc.get("email") or acc.get("name") or "").strip()
            text = f"Tài khoản {idx + 1} · {email}" if email else f"Tài khoản {idx + 1}"
            wanted.append((str(acc["id"]), text))

        existing = [(str(self.account_combo.itemData(i) or ""), self.account_combo.itemText(i))
                    for i in range(self.account_combo.count())]
        if existing == wanted:
            return

        target = current or self._pending_account_id
        self._syncing_settings = True
        try:
            self.account_combo.blockSignals(True)
            self.account_combo.clear()
            for val, text in wanted:
                self.account_combo.addItem(text, val)
            pos = self.account_combo.findData(target)
            self.account_combo.setCurrentIndex(pos if pos >= 0 else 0)
            self.account_combo.blockSignals(False)
        finally:
            self._syncing_settings = False

    def _on_agent_count_changed(self, value: int) -> None:
        clamped = max(1, min(50, int(value)))
        prefs.set(PREF_AGENTS_KEY, clamped)
        if self._syncing_settings:
            return
        self._save_settings()

    def _on_setting_changed(self, *_args) -> None:
        if self._syncing_settings:
            return
        aspect = str(self.aspect_combo.currentData() or self.aspect_combo.currentText() or "16:9")
        account_id = str(self.account_combo.currentData() or "")
        prefs.set(PREF_ASPECT_KEY, aspect)
        prefs.set(PREF_ACCOUNT_KEY, account_id)
        self._pending_account_id = account_id
        self._save_settings()

    def current_settings(self) -> dict:
        folder = self.folder_edit.text().strip()
        return {
            "account_id": str(self.account_combo.currentData() or ""),
            "agent_count": int(self.agent_spin.value()),
            "queue_per_worker": bool(self.queue_check.isChecked()),
            "tabs": int(self.tabs_combo.currentData() or 1),
            "provider": str(self.provider_combo.currentData() or "flow"),
            "aspect": str(self.aspect_combo.currentData() or self.aspect_combo.currentText() or "16:9"),
            "save_dir": folder,
            "output_folder": folder,
        }

    def _save_settings(self) -> None:
        payload = self.current_settings()
        self._saving_settings = True

        def done(_res):
            if not self._alive():
                return
            self._saving_settings = False

        def fail(err):
            if not self._alive():
                return
            self._saving_settings = False
            self.toast(err, True)

        self.call(
            lambda: self.api.post("/api/batch-images/settings", payload),
            done=done,
            refresh=False,
            on_error=fail,
        )

    def _apply_settings(self, settings: dict) -> None:
        if not isinstance(settings, dict) or self._saving_settings:
            return
        self._syncing_settings = True
        try:
            folder = str(
                settings.get("save_dir")
                or settings.get("output_folder")
                or settings.get("folder")
                or settings.get("save_folder")
                or ""
            ).strip()
            if folder:
                self.folder_edit.setText(folder)
                self.folder_edit.setToolTip(folder)

            raw_agents = (
                settings.get("agent_count")
                if settings.get("agent_count") is not None
                else settings.get("agents")
                if settings.get("agents") is not None
                else settings.get("num_agents")
            )
            if raw_agents is not None and not self._settings_loaded:
                try:
                    n = max(1, min(50, int(raw_agents)))
                    self.agent_spin.blockSignals(True)
                    self.agent_spin.setValue(n)
                    self.agent_spin.blockSignals(False)
                    prefs.set(PREF_AGENTS_KEY, n)
                except (TypeError, ValueError):
                    pass

            aspect = str(settings.get("aspect") or settings.get("aspect_ratio") or "").strip()
            if aspect and not self._settings_loaded:
                idx = self.aspect_combo.findData(aspect)
                if idx >= 0:
                    self.aspect_combo.blockSignals(True)
                    self.aspect_combo.setCurrentIndex(idx)
                    self.aspect_combo.blockSignals(False)
                    prefs.set(PREF_ASPECT_KEY, aspect)

            acc_id = str(settings.get("account_id") or "").strip()
            if not self._settings_loaded:
                if acc_id:
                    self._pending_account_id = acc_id
                idx = self.account_combo.findData(acc_id)
                if idx >= 0:
                    self.account_combo.blockSignals(True)
                    self.account_combo.setCurrentIndex(idx)
                    self.account_combo.blockSignals(False)

            self._settings_loaded = True
        finally:
            self._syncing_settings = False

    # ==================================================================
    # Mục 1: Prompt & Ảnh tham chiếu
    # ==================================================================
    def _on_prompts_changed(self) -> None:
        text = self.prompts_edit.toPlainText()
        count = len(parse_prompts(text))
        self.prompt_count.setText(f"{count} prompt")
        prefs.set(PREF_DRAFT_KEY, text)

    def clear_prompts(self) -> None:
        self.prompts_edit.clear()

    def import_txt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Nhập prompt từ file TXT",
            "",
            "Văn bản (*.txt);;Tất cả (*)",
        )
        if not path:
            return
        try:
            if Path(path).stat().st_size > MAX_TXT_BYTES:
                return self.toast("File TXT vượt quá giới hạn 2 MB. Hãy chia nhỏ trước khi nhập.", True)
            with open(path, encoding="utf-8-sig") as f:
                raw_text = f.read()
        except (OSError, UnicodeDecodeError) as error:
            return self.toast(f"Không đọc được file TXT: {error}", True)

        lines = parse_prompts(raw_text)
        if not lines:
            return self.toast("File TXT không có dòng prompt nào.", True)

        current = self.prompts_edit.toPlainText().rstrip()
        joined = "\n".join(lines)
        self.prompts_edit.setPlainText((current + "\n" + joined) if current else joined)
        self.toast(f"Đã nhập {len(lines)} prompt từ {Path(path).name}.")

    def add_ref_images(self) -> None:
        remaining = MAX_REF_IMAGES - len(self.ref_tokens)
        if remaining <= 0:
            return self.toast(f"Tối đa {MAX_REF_IMAGES} ảnh tham chiếu.", True)

        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Chọn ảnh tham chiếu",
            "",
            "Ảnh (*.png *.jpg *.jpeg *.webp)",
        )
        if not paths:
            return
        if len(paths) > remaining:
            paths = paths[:remaining]
            self.toast(f"Chỉ lấy {remaining} ảnh đầu tiên (tối đa {MAX_REF_IMAGES} ảnh).")

        payloads: list[tuple[str, bytes]] = []
        for p in paths:
            try:
                with open(p, "rb") as f:
                    data = f.read(MAX_IMAGE_BYTES + 1)
            except OSError as error:
                self.toast(f"Không đọc được {Path(p).name}: {error}", True)
                continue
            if not data or len(data) > MAX_IMAGE_BYTES:
                self.toast(f"{Path(p).name}: dung lượng tối đa 10 MB.", True)
                continue
            payloads.append((Path(p).name, data))

        if not payloads:
            return

        self.add_ref_btn.setEnabled(False)

        def upload_all():
            uploaded = []
            for name, raw in payloads:
                res = self.api.post(
                    "/api/image-upload",
                    raw=raw,
                    headers={"Content-Type": "application/octet-stream"},
                )
                token = str((res or {}).get("token") or "")
                if token:
                    uploaded.append((token, name))
            return uploaded

        def done(uploaded):
            if not self._alive():
                return
            try:
                self.add_ref_btn.setEnabled(True)
                added = 0
                existing = {_extract_token(t) for t in self.ref_tokens}
                for token, name in uploaded or []:
                    if token and token not in existing and len(self.ref_tokens) < MAX_REF_IMAGES:
                        self.ref_tokens.append(token)
                        self._ref_names[token] = name
                        existing.add(token)
                        added += 1
                self._render_ref_chips()
                if added:
                    self.toast(f"Đã tải lên {added} ảnh tham chiếu.")
            except RuntimeError:
                return

        def fail(err):
            if not self._alive():
                return
            try:
                self.add_ref_btn.setEnabled(True)
                self.toast(err, True)
            except RuntimeError:
                return

        run_async(upload_all, done, fail)

    def clear_ref_images(self) -> None:
        self.ref_tokens.clear()
        self._ref_names.clear()
        self._render_ref_chips()

    def _remove_ref_token(self, token: str) -> None:
        self.ref_tokens = [t for t in self.ref_tokens if _extract_token(t) != token]
        self._ref_names.pop(token, None)
        self._render_ref_chips()

    def _render_ref_chips(self) -> None:
        while self.ref_chips_layout.count():
            item = self.ref_chips_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

        self.clear_ref_btn.setEnabled(bool(self.ref_tokens))
        if not self.ref_tokens:
            hint = label("Chưa chọn ảnh tham chiếu (tùy chọn).", "small")
            self.ref_chips_layout.addWidget(hint)
            return

        for idx, entry in enumerate(self.ref_tokens, 1):
            tok = _extract_token(entry)
            if isinstance(entry, dict) and entry.get("name"):
                fname = str(entry["name"])
            else:
                fname = self._ref_names.get(tok) or f"Ảnh tham chiếu {idx}"

            chip = QFrame(self.ref_chips_box)
            chip.setObjectName("tile")
            cl = QHBoxLayout(chip)
            cl.setContentsMargins(8, 5, 6, 5)
            cl.setSpacing(6)
            name_lbl = _ElidedLabel("small", chip)
            name_lbl.set_full(fname)
            rm = QToolButton(chip)
            rm.setObjectName("topIcon")
            rm.setToolTip("Bỏ ảnh này")
            rm.setCursor(Qt.PointingHandCursor)
            set_icon(rm, "x", "muted", size=12)
            rm.clicked.connect(lambda _=False, t=tok: self._remove_ref_token(t))
            cl.addWidget(name_lbl, 1)
            cl.addWidget(rm)
            self.ref_chips_layout.addWidget(chip)

    # ==================================================================
    # Gọi API Batch Images
    # ==================================================================
    def refresh_batch(self, quiet: bool = True) -> None:
        if self._loading_batch or not self._alive():
            return
        self._loading_batch = True
        self._last_fetch_ts = time.monotonic()

        def fetch():
            endpoints = (self._state_endpoint,) + tuple(
                ep for ep in ("/api/batch-images", "/api/batch-images/state") if ep != self._state_endpoint
            )
            last_err = None
            for ep in endpoints:
                try:
                    data = self.api.get(ep)
                    self._state_endpoint = ep
                    return data
                except ApiError as err:
                    last_err = err
                    if err.status == 404:
                        continue
                    raise
            if last_err is not None:
                raise last_err
            return {}

        def done(data):
            if not self._alive():
                return
            self._loading_batch = False
            try:
                if isinstance(data, dict):
                    self._apply_batch_state(data)
            except RuntimeError:
                return

        def fail(err):
            if not self._alive():
                return
            self._loading_batch = False
            if not quiet:
                try:
                    self.toast(err, True)
                except RuntimeError:
                    return

        run_async(fetch, done, fail)

    def _post_batch(self, path: str, body: dict | None = None, ok_message: str | None = None,
                    done=None, timeout: int | None = None) -> None:
        def finished(result):
            if not self._alive():
                return
            try:
                if ok_message:
                    self.toast(ok_message(result) if callable(ok_message) else ok_message)
                if callable(done):
                    done(result)
                if isinstance(result, dict) and ("jobs" in result or "items" in result):
                    self._apply_batch_state(result)
                else:
                    self.refresh_batch(quiet=True)
            except RuntimeError:
                return

        def failed(err):
            if not self._alive():
                return
            try:
                self.toast(err, True)
            except RuntimeError:
                return

        run_async(lambda: self.api.post(path, body or {}, timeout=timeout), finished, failed)

    def enqueue_prompts(self, start_now: bool = False, *, auto_run: bool | None = None) -> None:
        if self._submitting:
            return
        run_now = bool(start_now if auto_run is None else auto_run)
        prompts = parse_prompts(self.prompts_edit.toPlainText())
        if not prompts:
            if run_now and any(status_group(j.get("status", "")) == "waiting" for j in self._jobs_all):
                return self.start_queue()
            return self.toast("Hãy nhập ít nhất một prompt (mỗi dòng 1 ảnh).", True)

        cfg = self.current_settings()
        tokens = [_extract_token(t) for t in self.ref_tokens if _extract_token(t)]
        body = {
            "prompts": prompts,
            "ref_tokens": tokens,
            "ref_images": tokens,
            "reference_images": tokens,
            "aspect": cfg["aspect"],
            "account_id": cfg["account_id"],
            "agent_count": cfg["agent_count"],
            "save_dir": cfg["save_dir"],
            "output_folder": cfg["output_folder"],
            "start_now": run_now,
        }

        self._submitting = True
        self.add_and_run_btn.setEnabled(False)
        self.add_only_btn.setEnabled(False)

        def work():
            return self.api.post("/api/batch-images/enqueue", body)

        def done(res):
            if not self._alive():
                return
            try:
                self._submitting = False
                self.add_and_run_btn.setEnabled(True)
                self.add_only_btn.setEnabled(True)
                self.prompts_edit.clear()
                start_err = res.get("start_error") if isinstance(res, dict) else None
                if start_err:
                    self.toast(f"Đã thêm {len(prompts)} ảnh vào hàng đợi nhưng chưa chạy được: {start_err}", True)
                else:
                    self.toast(
                        f"Đã thêm {len(prompts)} ảnh vào hàng đợi"
                        + (" và bắt đầu chạy." if run_now else ".")
                    )
                self.refresh_batch(quiet=True)
            except RuntimeError:
                return

        def fail(err):
            if not self._alive():
                return
            try:
                self._submitting = False
                self.add_and_run_btn.setEnabled(True)
                self.add_only_btn.setEnabled(True)
                self.toast(err, True)
                self.refresh_batch(quiet=True)
            except RuntimeError:
                return

        run_async(work, done, fail)

    def start_queue(self) -> None:
        self._post_batch(
            "/api/batch-images/start",
            self.current_settings(),
            ok_message="Đã bật chạy tạo ảnh hàng loạt.",
        )

    def stop_queue(self) -> None:
        self._post_batch(
            "/api/batch-images/stop",
            {},
            ok_message="Đã gửi lệnh dừng tạo ảnh hàng loạt.",
        )

    def retry_failed(self) -> None:
        def fmt(res):
            if isinstance(res, dict):
                requeued = int(res.get("requeued_prompts") or 0)
                redl = len(res.get("redownload_ids") or [])
                skipped = int(res.get("skipped_uncertain") or 0)
                parts = []
                if requeued:
                    parts.append(f"{requeued} ảnh lỗi đưa lại hàng chờ")
                if redl:
                    parts.append(f"{redl} ảnh tải lại")
                if skipped:
                    parts.append(f"bỏ qua {skipped} ảnh chưa rõ trạng thái gửi")
                if parts:
                    return "Đã xử lý ảnh lỗi: " + ", ".join(parts) + "."
            return "Đã đưa các ảnh lỗi vào hàng chờ để chạy lại."

        self._post_batch(
            "/api/batch-images/retry-failed",
            {},
            ok_message=fmt,
        )

    def _selected_job_ids(self) -> list[str]:
        ids: list[str] = []
        seen: set[str] = set()
        for index in self.queue_table.selectionModel().selectedRows():
            item = self.queue_table.item(index.row(), 0)
            if item is None:
                continue
            job_id = str(item.data(Qt.UserRole) or "")
            if job_id and job_id not in seen:
                seen.add(job_id)
                ids.append(job_id)
        return ids

    def delete_selected(self) -> None:
        ids = self._selected_job_ids()
        if not ids:
            return self.toast("Chọn ít nhất một dòng trong hàng đợi để xóa.", True)
        if not confirm(
            self,
            f"Xóa {len(ids)} tác vụ đã chọn khỏi hàng đợi? Ảnh đã tải về máy vẫn được giữ nguyên.",
            title="Xác nhận xóa",
        ):
            return
        self._post_batch(
            "/api/batch-images/delete",
            {"ids": ids},
            ok_message=f"Đã xóa {len(ids)} tác vụ khỏi hàng đợi.",
        )

    def clear_done(self) -> None:
        done_ids = [str(j.get("id") or "") for j in self._jobs_all if status_group(j.get("status", "")) == "done" and j.get("id")]
        if not done_ids:
            return self.toast("Chưa có tác vụ đã xong để xóa khỏi danh sách.", True)
        if not confirm(
            self,
            f"Xóa {len(done_ids)} tác vụ đã xong khỏi danh sách? File ảnh trong thư mục lưu vẫn được giữ nguyên.",
            title="Xóa tác vụ đã xong",
        ):
            return
        self._post_batch(
            "/api/batch-images/delete",
            {"ids": done_ids},
            ok_message=f"Đã dọn {len(done_ids)} tác vụ đã xong khỏi hàng đợi.",
        )

    def redownload_job(self, job: dict) -> None:
        job_id = str(job.get("id") or "")
        if not job_id:
            return
        self._post_batch(
            "/api/batch-images/redownload",
            {"id": job_id},
            ok_message="Đang tải lại ảnh từ đoạn chat Muse (không gửi lại prompt).",
        )

    def regenerate_job(self, job: dict) -> None:
        job_id = str(job.get("id") or "")
        if not job_id:
            return
        send_state = str(job.get("send_state") or "").strip().lower()
        status = str(job.get("status") or "").strip().lower()
        is_uncertain = send_state == "uncertain" or status in ("needs_review", "uncertain")
        confirmed = False
        if is_uncertain:
            msg = (
                "Ảnh này có trạng thái gửi chưa chắc chắn (có thể đã gửi lên Muse Network). "
                "Kiểm tra trước khi tạo lại để tránh tạo trùng.\n\nBạn vẫn muốn tạo lại ảnh này?"
            )
            if not confirm(self, msg, title="Xác nhận tạo lại ảnh"):
                return
            confirmed = True
        self._post_batch(
            "/api/batch-images/regenerate",
            {"id": job_id, "confirmed": confirmed},
            ok_message="Đã đưa ảnh vào hàng chờ để tạo lại.",
        )

    def pick_folder(self) -> None:
        self.toast("Chọn thư mục lưu ảnh trong cửa sổ vừa mở.")

        def done(res):
            folder = str(
                (res or {}).get("save_dir")
                or (res or {}).get("output_folder")
                or (res or {}).get("folder")
                or (res or {}).get("path")
                or ""
            ).strip()
            if folder:
                self.folder_edit.setText(folder)
                self.folder_edit.setToolTip(folder)
                self.toast(f"Đã chọn thư mục lưu: {folder}")

        self._post_batch("/api/batch-images/pick-folder", {}, done=done, timeout=320)

    def open_image_folder(self) -> None:
        def done(res):
            if isinstance(res, dict):
                path = str(res.get("path") or "").strip()
                if path and res.get("opened") is False:
                    self.toast(f"Thư mục ảnh: {path}")

        self._post_batch("/api/batch-images/open-folder", {}, done=done)

    def open_folder(self) -> None:
        self.open_image_folder()

    # ==================================================================
    # Hiển thị hàng đợi, thống kê & lưới kết quả
    # ==================================================================
    def set_filter(self, key: str) -> None:
        self._filter = key or "all"
        self.filter_tabs.set_current(self._filter)
        self._render_queue_table(force=True)

    def _refresh_warn_note_style(self, palette: dict) -> None:
        mode = getattr(self, "_warn_note_mode", "default")
        if mode == "approval":
            self.warn_note.setStyleSheet(
                f"color: {palette['warn']}; font-size: 11px; font-weight: 600;"
            )
        elif mode == "live":
            self.warn_note.setStyleSheet(
                f"color: {palette['accent_fg']}; font-size: 11px; font-weight: 600;"
            )
        else:
            self.warn_note.setStyleSheet("")

    def _set_warn_note(self, text: str, mode: str = "default") -> None:
        self._warn_note_mode = mode
        self.warn_note.setText(text)
        self.warn_note.setToolTip(text if mode != "default" else "")
        self._refresh_warn_note_style(self._palette())

    def _live_phase(self, running_flag: bool) -> tuple[str, bool]:
        """Trích phase đang hoạt động (ưu tiên phase chờ phê duyệt file ở Đoạn chat chính)."""
        top_phase = str(self._batch_state.get("phase") or "").strip()
        if _is_approval_phase(top_phase):
            return top_phase, True

        active_ids = {str(jid) for jid in (self._batch_state.get("active_wave") or []) if jid}
        active_phases: list[str] = []
        for job in self._jobs_all:
            phase = str(job.get("phase") or "").strip()
            if not phase:
                continue
            grp = status_group(job.get("status", ""))
            in_wave = bool(active_ids and str(job.get("id") or "") in active_ids)
            if grp == "running" or in_wave:
                if _is_approval_phase(phase):
                    return phase, True
                active_phases.append(phase)

        if running_flag:
            for job in self._jobs_all:
                phase = str(job.get("phase") or "").strip()
                if _is_approval_phase(phase):
                    return phase, True
            if top_phase:
                return top_phase, False
            for phase in active_phases:
                if phase.lower() not in ("chờ", "chờ tạo ảnh"):
                    return phase, False
        return "", False

    def _apply_summary_hint(self, bi: dict) -> None:
        running = bool(bi.get("running") or bi.get("enabled") or bi.get("is_running"))
        live_phase = str(bi.get("phase") or "").strip()
        last_err = str(bi.get("last_error") or "").strip()
        if _is_approval_phase(live_phase):
            self.status_pill.set(f"● {short_prompt(live_phase, 40)}", "warn")
            self.status_pill.setToolTip("\n".join(p for p in (live_phase, last_err) if p))
            self._set_warn_note(live_phase, mode="approval")
        elif running:
            self.status_pill.set("● Đang chạy", "ok")
            self.status_pill.setToolTip("\n".join(p for p in (live_phase, last_err) if p))
            if live_phase:
                self._set_warn_note(live_phase, mode="live")
            else:
                self._set_warn_note(DEFAULT_WARN_NOTE, mode="default")
        else:
            self.status_pill.set("Tạm dừng" if last_err else "Sẵn sàng", "warn" if last_err else "muted")
            self.status_pill.setToolTip(last_err)
            if last_err:
                self._set_warn_note(last_err, mode="approval")
            else:
                self._set_warn_note(DEFAULT_WARN_NOTE, mode="default")

    def _apply_batch_state(self, data: dict) -> None:
        self._batch_state = dict(data)
        settings = data.get("settings")
        if isinstance(settings, dict):
            self._apply_settings(settings)

        raw_folder = str(data.get("save_dir") or data.get("output_folder") or "").strip()
        if raw_folder and not self.folder_edit.text().strip():
            self.folder_edit.setText(raw_folder)
            self.folder_edit.setToolTip(raw_folder)

        jobs = [j for j in (data.get("jobs") or data.get("items") or []) if isinstance(j, dict)]
        has_zero_ordinal = any(j.get("ordinal") == 0 for j in jobs)
        normalized: list[dict] = []
        for idx, j in enumerate(jobs, 1):
            copy = dict(j)
            raw_ord = j.get("ordinal")
            if raw_ord is not None:
                try:
                    ord_val = int(raw_ord)
                    copy["_ordinal"] = (ord_val + 1) if has_zero_ordinal else (ord_val if ord_val > 0 else idx)
                except (TypeError, ValueError):
                    copy["_ordinal"] = idx
            else:
                copy["_ordinal"] = idx
            normalized.append(copy)
        self._jobs_all = normalized

        self._render_status_and_counts()
        self._render_queue_table()
        self._render_results()
        self._update_controls()

    def _counts(self) -> dict[str, int]:
        counts = {"waiting": 0, "running": 0, "done": 0, "error": 0, "needs_review": 0}
        for j in self._jobs_all:
            grp = status_group(j.get("status", ""))
            counts[grp] = counts.get(grp, 0) + 1
        return counts

    def _render_status_and_counts(self) -> None:
        counts = self._counts()
        total = len(self._jobs_all)
        running_flag = bool(
            self._batch_state.get("running")
            or self._batch_state.get("enabled")
            or self._batch_state.get("is_running")
            or counts["running"] > 0
        )
        last_err = str(self._batch_state.get("last_error") or "").strip()
        live_phase, is_approval = self._live_phase(running_flag)
        if is_approval:
            self.status_pill.set(f"● {short_prompt(live_phase, 40)}", "warn")
            self._set_warn_note(live_phase, mode="approval")
        elif running_flag:
            active_n = counts["running"]
            pill_text = f"● Đang chạy ({active_n})" if active_n else "● Đang chạy"
            self.status_pill.set(pill_text, "ok")
            if live_phase:
                self._set_warn_note(live_phase, mode="live")
            else:
                self._set_warn_note(DEFAULT_WARN_NOTE, mode="default")
        elif counts["error"] > 0 or counts["needs_review"] > 0:
            self.status_pill.set("Cần kiểm tra" if counts["needs_review"] else "Có ảnh lỗi", "warn")
            self._set_warn_note(last_err or DEFAULT_WARN_NOTE, mode="approval" if last_err else "default")
        elif total > 0 and counts["done"] == total:
            self.status_pill.set("Hoàn tất", "ok")
            self._set_warn_note(DEFAULT_WARN_NOTE, mode="default")
        elif last_err:
            self.status_pill.set("Tạm dừng", "warn")
            self._set_warn_note(last_err, mode="approval")
        else:
            self.status_pill.set("Sẵn sàng", "muted")
            self._set_warn_note(DEFAULT_WARN_NOTE, mode="default")

        self.status_pill.setToolTip("\n".join(p for p in (live_phase, last_err) if p))

        self.stats_label.setText(
            f"Chờ: {counts['waiting']} · Đang chạy: {counts['running']} · "
            f"Xong: {counts['done']} · Lỗi: {counts['error']} · Cần kiểm tra: {counts['needs_review']}"
        )

        for key, base_label in FILTER_OPTIONS:
            n = total if key == "all" else counts.get(key, 0)
            self.filter_tabs.set_text(key, f"{base_label} ({n})" if n else base_label)

    def _update_controls(self) -> None:
        counts = self._counts()
        running = bool(
            self._batch_state.get("running")
            or self._batch_state.get("enabled")
            or self._batch_state.get("is_running")
        )
        for btn in (self.run_btn, self.queue_run_btn):
            btn.setEnabled(not running)
        for btn in (self.stop_btn, self.queue_stop_btn):
            btn.setEnabled(running or counts["running"] > 0)
        self.retry_failed_btn.setEnabled(counts["error"] > 0)
        self.clear_done_btn.setEnabled(counts["done"] > 0)
        self.delete_selected_btn.setEnabled(bool(self._selected_job_ids()))

    def _render_queue_table(self, force: bool = False) -> None:
        visible = [
            j for j in self._jobs_all
            if self._filter == "all" or status_group(j.get("status", "")) == self._filter
        ]
        self._jobs_visible = visible

        sig = tuple(
            (
                str(j.get("id") or ""),
                int(j.get("_ordinal") or 0),
                str(j.get("prompt") or ""),
                str(j.get("status") or ""),
                str(j.get("phase") or ""),
                str(j.get("error") or ""),
                str(j.get("send_state") or ""),
                str(j.get("worker_name") or j.get("worker") or j.get("agent_name") or ""),
            )
            for j in visible
        )
        if not force and sig == self._table_signature:
            return
        self._table_signature = sig

        selected_ids = set(self._selected_job_ids())
        tbl = self.queue_table
        tbl.setUpdatesEnabled(False)
        try:
            tbl.setRowCount(len(visible))
            for r, job in enumerate(visible):
                job_id = str(job.get("id") or "")
                ordinal = int(job.get("_ordinal") or (r + 1))
                prompt = str(job.get("prompt") or "")
                status = str(job.get("status") or "waiting").strip().lower()
                phase = str(job.get("phase") or "").strip()
                error = str(job.get("error") or "").strip()
                worker = str(job.get("worker_name") or job.get("worker") or job.get("agent_name") or "").strip() or "—"

                # Cột 0: #
                ord_item = QTableWidgetItem(f"{ordinal:03d}")
                ord_item.setTextAlignment(Qt.AlignCenter)
                ord_item.setData(Qt.UserRole, job_id)
                tbl.setItem(r, 0, ord_item)

                # Cột 1: Prompt
                p_item = QTableWidgetItem(short_prompt(prompt, 90))
                p_item.setToolTip(prompt[:4000])
                tbl.setItem(r, 1, p_item)

                # Cột 2: Trạng thái (Pill có màu + tooltip phase/error)
                st_pill = Pill(status_label(status), status_kind(status))
                tip_parts = [p for p in (phase, error) if p]
                if job.get("send_state"):
                    tip_parts.append(f"send_state: {job['send_state']}")
                tip_text = "\n".join(tip_parts)
                if tip_text:
                    st_pill.setToolTip(tip_text)
                st_holder = _mid(st_pill)
                if tip_text:
                    st_holder.setToolTip(tip_text)
                tbl.setItem(r, 2, None)
                tbl.setCellWidget(r, 2, st_holder)

                # Cột 3: Đệ làm
                w_item = QTableWidgetItem(worker)
                w_item.setTextAlignment(Qt.AlignCenter)
                tbl.setItem(r, 3, w_item)

                # Cột 4: Thao tác
                action_widget = self._make_row_action(job, status)
                if action_widget is not None:
                    tbl.setItem(r, 4, None)
                    tbl.setCellWidget(r, 4, action_widget)
                else:
                    if tbl.cellWidget(r, 4) is not None:
                        tbl.removeCellWidget(r, 4)
                    dash = QTableWidgetItem("—")
                    dash.setTextAlignment(Qt.AlignCenter)
                    tbl.setItem(r, 4, dash)

                tbl.setRowHeight(r, 42)
                if job_id and job_id in selected_ids:
                    tbl.selectRow(r)
        finally:
            tbl.setUpdatesEnabled(True)

    def _make_row_action(self, job: dict, status: str) -> QWidget | None:
        if status == "download_failed":
            btn = button("Tải lại", icon="download", slot=lambda _=False, j=dict(job): self.redownload_job(j))
            btn.setProperty("small", True)
            btn.setToolTip("Tải lại ảnh từ đoạn chat hiện có (không gửi lại prompt)")
            return _mid(btn)
        if status in ("error", "needs_review", "done", "failed", "completed", "uncertain"):
            btn = button("Tạo lại", icon="refresh", slot=lambda _=False, j=dict(job): self.regenerate_job(j))
            btn.setProperty("small", True)
            btn.setToolTip("Gửi tạo lại ảnh mới cho prompt này")
            return _mid(btn)
        return None

    def _load_thumb(self, file_path: str, width: int, height: int) -> QPixmap | None:
        try:
            mtime = os.path.getmtime(file_path)
        except OSError:
            return None
        key = (file_path, mtime, width, height)
        cached = self._thumb_cache.get(key)
        if cached is not None:
            return cached
        px = QPixmap(file_path)
        if px.isNull():
            return None
        scaled = px.scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if len(self._thumb_cache) >= MAX_THUMB_CACHE:
            self._thumb_cache.clear()
        self._thumb_cache[key] = scaled
        return scaled

    def _render_results(self) -> None:
        result_jobs = [
            j for j in self._jobs_all
            if status_group(j.get("status", "")) == "done"
            or str(j.get("status") or "").lower() == "download_failed"
            or bool(j.get("file_path") or j.get("output_path") or j.get("output"))
        ]
        done_count = sum(1 for j in self._jobs_all if status_group(j.get("status", "")) == "done")
        self.result_count.setText(f"{done_count} ảnh")

        sig = tuple(
            (
                str(j.get("id") or ""),
                int(j.get("_ordinal") or 0),
                str(j.get("status") or ""),
                str(j.get("file_path") or j.get("output_path") or j.get("output") or ""),
                os.path.isfile(str(j.get("file_path") or j.get("output_path") or j.get("output") or "")),
                str(j.get("worker_name") or j.get("worker") or j.get("agent_name") or ""),
            )
            for j in result_jobs
        )
        if sig == self._result_signature:
            return
        self._result_signature = sig

        while len(self._result_cards) < len(result_jobs):
            card_w = ResultImageCard(self, parent=self._result_host)
            card_w.hide()
            self._result_cards.append(card_w)

        for card_w in self._result_cards:
            self.result_grid.removeWidget(card_w)

        if not result_jobs:
            for card_w in self._result_cards:
                card_w.hide()
            self.result_empty.setVisible(True)
            return

        self.result_empty.setVisible(False)
        cols = 2
        for i, job in enumerate(result_jobs):
            card_w = self._result_cards[i]
            card_w.bind(job, int(job.get("_ordinal") or (i + 1)))
            self.result_grid.addWidget(card_w, i // cols, i % cols)
            card_w.show()
        for card_w in self._result_cards[len(result_jobs):]:
            card_w.job = {}
            card_w.hide()
