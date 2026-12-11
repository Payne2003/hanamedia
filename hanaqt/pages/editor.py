"""HanaMedia AI Video Editor — Rebuilt Interactive PySide6 Desktop Editor.

Layout & Workflow:
- Top Bar: Project selector, + Dự án mới, Draft Review Banner (Chờ bạn duyệt / Duyệt bản này / Bỏ bản nháp),
  Panel visibility toggles (AI Chat / Thư viện / Thuộc tính / Thanh công cụ — persisted), Xuất video.
- Left Panel (collapsible): AI Chat (Codex & Claude Code adapters), Timecode Notes, Live Progress.
- Resource Library (collapsible): Phương tiện, Âm thanh, Văn bản, Hiệu ứng, Trực tuyến (Wikimedia/GitHub)
  with + Nhập file, Chọn thư mục, paste folder path, search, preview-before-import, and drag-to-timeline.
- Center Preview Monitor: Aspect ratios 16:9 / 9:16 / 1:1, play/pause, scrub, timecode, volume,
  + Ghi chú at playhead, and interactive click-and-drag text positioning directly on the frame.
- Right Inspector (collapsible): Duration, position, volume, text styling, validated effect parameters.
- Bottom Multi-Track Timeline: Notes lane + V1/V2/A1/A2/T1/FX1 with thumbnails, real waveforms,
  click/multi-select, drag move/track-switch, edge trim, split, delete, copy/paste, duplicate,
  snap, zoom, lock/mute track, and undo/redo — ALL dispatching the exact same unified commands as AI.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..api import run_async
from ..base import Page
from ..settings_store import prefs
from ..widgets import button, label
from .editor_widgets import (
    DraggableAssetTile,
    PreviewCanvasWidget,
    TimelineCanvasWidget,
    format_short_time,
    format_timecode,
)

LAYOUT_PREF_KEY = "editor_v3_layout"


def _is_text_input_widget(w: QWidget | None) -> bool:
    """True when keyboard focus is inside a text/number input so timeline shortcuts never block typing."""
    cur = w
    while cur is not None:
        if isinstance(cur, (QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox)):
            return True
        if isinstance(cur, QComboBox) and cur.isEditable():
            return True
        cur = cur.parentWidget()
    return False


class _ShortcutFilter(QObject):
    """Intercepts timeline keyboard shortcuts only when EditorPage is visible and focus is not in text input."""

    def __init__(self, page: "EditorPage"):
        super().__init__(page)
        self.page = page

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress and self.page.isVisible():
            fw = QApplication.focusWidget()
            if _is_text_input_widget(fw):
                return False
            if self.page.handle_shortcut_key(event):
                return True
        return False


class EditorPage(Page):
    key = "editor"
    title = "AI Video Editor"

    def __init__(self, window):
        super().__init__(window)
        self.project_id: str = ""
        self.project: dict[str, Any] | None = None
        self.capabilities: dict[str, Any] = {}
        self.selected_clip_ids: list[str] = []
        self.clipboard_clips: list[dict[str, Any]] = []
        self.playhead: float = 0.0
        self.playing: bool = False
        self._last_tick: float = 0.0
        self._preview_busy: bool = False
        self._export_job_id: str = ""
        self._online_results: list[dict[str, Any]] = []
        self._inspector_guard: bool = False
        self._media_player = None
        self._audio_output = None
        self._init_audio_player()

        # Timers (cleanly stopped on hide)
        self.play_timer = QTimer(self, interval=60, timeout=self._on_play_tick)
        self.agent_poll_timer = QTimer(self, interval=1200, timeout=self._poll_agent_run)
        self.export_poll_timer = QTimer(self, interval=900, timeout=self._poll_export_job)

        self._build_ui()
        self._restore_layout_prefs()

        self._shortcut_filter = _ShortcutFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self._shortcut_filter)

    def _init_audio_player(self):
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self._audio_output = QAudioOutput(self)
            self._audio_output.setVolume(0.8)
            self._media_player = QMediaPlayer(self)
            self._media_player.setAudioOutput(self._audio_output)
        except Exception:
            self._media_player = None
            self._audio_output = None

    # ------------------------------------------------------------------ UI Construction
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(6)

        # 1. TOP BAR (Project + Draft Review Banner + Panel Toggles + Export)
        top_bar = QFrame()
        top_bar.setObjectName("editorTopBar")
        top_bar.setStyleSheet(
            "#editorTopBar { background: #121722; border: 1px solid #242D40; border-radius: 8px; }"
        )
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(10, 6, 10, 6)
        tb.setSpacing(8)

        self.proj_combo = QComboBox()
        self.proj_combo.setMinimumWidth(170)
        self.proj_combo.currentIndexChanged.connect(self._on_project_selected)
        tb.addWidget(self.proj_combo)

        self.new_proj_btn = button("+ Dự án mới", slot=self.create_new_project)
        self.new_proj_btn.setObjectName("small")
        tb.addWidget(self.new_proj_btn)

        # Draft status banner (matches OC Video Editor reference)
        self.draft_banner = QFrame()
        self.draft_banner.setStyleSheet("background: #1B2436; border: 1px solid #2E3B56; border-radius: 6px;")
        dbl = QHBoxLayout(self.draft_banner)
        dbl.setContentsMargins(8, 3, 8, 3)
        dbl.setSpacing(6)
        self.draft_status_lbl = QLabel("● Bản chính")
        self.draft_status_lbl.setStyleSheet("color: #E2E8F0; font-size: 11px; font-weight: 600; background: transparent;")
        dbl.addWidget(self.draft_status_lbl)

        self.draft_combo = QComboBox()
        self.draft_combo.setMinimumWidth(135)
        self.draft_combo.currentIndexChanged.connect(self._on_draft_switched)
        dbl.addWidget(self.draft_combo)

        self.approve_draft_btn = button("✓ Duyệt bản này", primary=True, slot=self.approve_active_draft)
        self.approve_draft_btn.setObjectName("small")
        self.approve_draft_btn.hide()
        dbl.addWidget(self.approve_draft_btn)

        self.discard_draft_btn = button("Bỏ nháp", slot=self.discard_active_draft)
        self.discard_draft_btn.setObjectName("small")
        self.discard_draft_btn.hide()
        dbl.addWidget(self.discard_draft_btn)
        tb.addWidget(self.draft_banner, 1)

        # Panel visibility toggle buttons (clear restore controls!)
        self.toggle_ai_btn = QPushButton("AI Chat")
        self.toggle_lib_btn = QPushButton("Thư viện")
        self.toggle_insp_btn = QPushButton("Thuộc tính")
        self.toggle_tb_btn = QPushButton("Thanh công cụ")
        for btn, key in (
            (self.toggle_ai_btn, "ai"),
            (self.toggle_lib_btn, "library"),
            (self.toggle_insp_btn, "inspector"),
            (self.toggle_tb_btn, "toolbar"),
        ):
            btn.setCheckable(True)
            btn.setChecked(True)
            btn.setObjectName("small")
            btn.toggled.connect(lambda checked, k=key: self.set_panel_visible(k, checked))
            tb.addWidget(btn)

        self.export_btn = button("Xuất video MP4", primary=True, icon="upload", slot=self.export_video_dialog)
        tb.addWidget(self.export_btn)
        root.addWidget(top_bar)

        # 2. MAIN VERTICAL SPLITTER (Top Workspace / Bottom Timeline)
        self.v_splitter = QSplitter(Qt.Vertical)
        self.h_splitter = QSplitter(Qt.Horizontal)

        # 2A. LEFT PANEL: AI Chat, Timecode Notes & Progress
        self.ai_panel = self._build_ai_panel()
        self.h_splitter.addWidget(self.ai_panel)

        # 2B. RESOURCE LIBRARY PANEL (CapCut-style)
        self.library_panel = self._build_library_panel()
        self.h_splitter.addWidget(self.library_panel)

        # 2C. CENTER PREVIEW MONITOR
        self.preview_panel = self._build_preview_panel()
        self.h_splitter.addWidget(self.preview_panel)

        # 2D. RIGHT PROPERTIES INSPECTOR
        self.inspector_panel = self._build_inspector_panel()
        self.h_splitter.addWidget(self.inspector_panel)

        self.h_splitter.setSizes([310, 310, 480, 240])
        self.v_splitter.addWidget(self.h_splitter)

        # 3. BOTTOM TIMELINE + TOOLBAR
        self.timeline_panel = self._build_timeline_panel()
        self.v_splitter.addWidget(self.timeline_panel)
        self.v_splitter.setSizes([430, 310])
        root.addWidget(self.v_splitter, 1)

        # Export progress bar (shown only while exporting)
        self.export_bar_wrap = QFrame()
        self.export_bar_wrap.setStyleSheet("background: #141B2A; border: 1px solid #26334D; border-radius: 6px;")
        ebl = QHBoxLayout(self.export_bar_wrap)
        ebl.setContentsMargins(10, 4, 10, 4)
        self.export_lbl = QLabel("Đang xuất MP4…")
        self.export_bar = QProgressBar()
        self.export_bar.setRange(0, 100)
        self.export_cancel_btn = button("Hủy xuất", slot=self.cancel_export)
        self.export_cancel_btn.setObjectName("small")
        ebl.addWidget(self.export_lbl, 1)
        ebl.addWidget(self.export_bar, 1)
        ebl.addWidget(self.export_cancel_btn)
        self.export_bar_wrap.hide()
        root.addWidget(self.export_bar_wrap)

    def _build_ai_panel(self) -> QFrame:
        panel = QFrame()
        panel.setMinimumWidth(250)
        panel.setStyleSheet("QFrame { background: #111520; border: 1px solid #222B3E; border-radius: 8px; }")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.addWidget(label("Trợ lý AI Dựng Video", "h3"))
        self.agent_combo = QComboBox()
        self.agent_combo.addItem("Claude Code", "claude")
        self.agent_combo.addItem("Codex CLI", "codex")
        self.agent_combo.currentIndexChanged.connect(self._update_agent_status_banner)
        head.addWidget(self.agent_combo)
        lay.addLayout(head)

        self.agent_status_lbl = QLabel("Đang kiểm tra trạng thái CLI…")
        self.agent_status_lbl.setWordWrap(True)
        self.agent_status_lbl.setStyleSheet("color: #94A3B8; font-size: 11px; padding: 4px 6px; background: #0C1018; border-radius: 5px;")
        lay.addWidget(self.agent_status_lbl)

        self.ai_tabs = QTabWidget()

        # Tab 1: Trò chuyện
        chat_tab = QWidget()
        cl = QVBoxLayout(chat_tab)
        cl.setContentsMargins(4, 4, 4, 4)
        cl.setSpacing(6)
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.NoFrame)
        self.chat_host = QWidget()
        self.chat_lay = QVBoxLayout(self.chat_host)
        self.chat_lay.setContentsMargins(2, 2, 2, 2)
        self.chat_lay.setSpacing(8)
        self.chat_lay.addStretch(1)
        self.chat_scroll.setWidget(self.chat_host)
        cl.addWidget(self.chat_scroll, 1)

        self.chat_input = QPlainTextEdit()
        self.chat_input.setPlaceholderText("Giao việc bằng tiếng Việt… VD: Dựng short 9:16, bỏ khoảng lặng đầu, thêm tiêu đề ở giây 1 và giảm nhạc nền dưới giọng.")
        self.chat_input.setFixedHeight(68)
        cl.addWidget(self.chat_input)

        chat_btns = QHBoxLayout()
        self.send_ai_btn = button("Gửi AI dựng nháp", primary=True, icon="sparkles", slot=self.send_ai_chat)
        self.stop_ai_btn = button("Dừng", slot=self.stop_ai_chat)
        self.stop_ai_btn.setEnabled(False)
        chat_btns.addWidget(self.send_ai_btn, 1)
        chat_btns.addWidget(self.stop_ai_btn)
        cl.addLayout(chat_btns)
        self.ai_tabs.addTab(chat_tab, "Trò chuyện")

        # Tab 2: Ghi chú (Timecode notes)
        notes_tab = QWidget()
        nl = QVBoxLayout(notes_tab)
        nl.setContentsMargins(4, 4, 4, 4)
        nl.setSpacing(6)
        add_note_row = QHBoxLayout()
        self.note_input = QLineEdit()
        self.note_input.setPlaceholderText("Ghi chú tại mốc playhead hiện tại…")
        self.note_input.returnPressed.connect(self.add_note_from_input)
        add_note_row.addWidget(self.note_input, 1)
        add_note_row.addWidget(button("+ Thêm", slot=self.add_note_from_input))
        nl.addLayout(add_note_row)

        self.notes_scroll = QScrollArea()
        self.notes_scroll.setWidgetResizable(True)
        self.notes_scroll.setFrameShape(QFrame.NoFrame)
        self.notes_host = QWidget()
        self.notes_lay = QVBoxLayout(self.notes_host)
        self.notes_lay.setSpacing(6)
        self.notes_lay.addStretch(1)
        self.notes_scroll.setWidget(self.notes_host)
        nl.addWidget(self.notes_scroll, 1)
        self.ai_tabs.addTab(notes_tab, "Ghi chú")

        # Tab 3: Tiến độ
        prog_tab = QWidget()
        pl = QVBoxLayout(prog_tab)
        pl.setContentsMargins(4, 4, 4, 4)
        self.ai_prog_bar = QProgressBar()
        self.ai_prog_bar.setRange(0, 100)
        pl.addWidget(self.ai_prog_bar)
        self.ai_steps_box = QPlainTextEdit()
        self.ai_steps_box.setReadOnly(True)
        self.ai_steps_box.setPlaceholderText("Tiến độ và danh sách lệnh AI đã thực thi sẽ hiện tại đây…")
        pl.addWidget(self.ai_steps_box, 1)
        self.ai_tabs.addTab(prog_tab, "Tiến độ")

        lay.addWidget(self.ai_tabs, 1)
        return panel

    def _build_library_panel(self) -> QFrame:
        panel = QFrame()
        panel.setMinimumWidth(260)
        panel.setStyleSheet("QFrame { background: #111520; border: 1px solid #222B3E; border-radius: 8px; }")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # CapCut-style top bar: + Nhập | Chọn thư mục | Dán đường dẫn thư mục
        r1 = QHBoxLayout()
        self.import_file_btn = button("+ Nhập file", primary=True, slot=self.import_files_dialog)
        self.import_file_btn.setObjectName("small")
        self.import_dir_btn = button("Chọn thư mục", slot=self.import_folder_dialog)
        self.import_dir_btn.setObjectName("small")
        r1.addWidget(self.import_file_btn)
        r1.addWidget(self.import_dir_btn)
        lay.addLayout(r1)

        r2 = QHBoxLayout()
        self.folder_paste = QLineEdit()
        self.folder_paste.setPlaceholderText("Dán đường dẫn thư mục rồi bấm Quét…")
        self.folder_paste.returnPressed.connect(self.import_pasted_folder)
        self.folder_scan_btn = button("Quét", slot=self.import_pasted_folder)
        self.folder_scan_btn.setObjectName("small")
        r2.addWidget(self.folder_paste, 1)
        r2.addWidget(self.folder_scan_btn)
        lay.addLayout(r2)

        self.lib_search = QLineEdit()
        self.lib_search.setPlaceholderText("🔍 Tìm kiếm tệp phương tiện, âm thanh, hiệu ứng…")
        self.lib_search.textChanged.connect(lambda _t: self._render_library())
        lay.addWidget(self.lib_search)

        self.lib_tabs = QTabWidget()
        self.media_grid_host, self.media_grid = self._make_grid_scroll()
        self.audio_grid_host, self.audio_grid = self._make_grid_scroll()
        self.text_grid_host, self.text_grid = self._make_grid_scroll()
        self.fx_grid_host, self.fx_grid = self._make_grid_scroll()

        self.lib_tabs.addTab(self.media_grid_host, "Phương tiện")
        self.lib_tabs.addTab(self.audio_grid_host, "Âm thanh")
        self.lib_tabs.addTab(self.text_grid_host, "Văn bản")
        self.lib_tabs.addTab(self.fx_grid_host, "Hiệu ứng")
        self.lib_tabs.addTab(self._build_online_tab(), "Trực tuyến")
        lay.addWidget(self.lib_tabs, 1)
        return panel

    def _make_grid_scroll(self) -> tuple[QScrollArea, QGridLayout]:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        grid = QGridLayout(host)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setSpacing(6)
        grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        sc.setWidget(host)
        return sc, grid

    def _build_online_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)

        row1 = QHBoxLayout()
        self.online_provider = QComboBox()
        self.online_provider.addItem("Wikimedia Commons", "wikimedia")
        self.online_provider.addItem("GitHub (có giấy phép)", "github")
        self.online_kind = QComboBox()
        self.online_kind.addItem("Tất cả", "all")
        self.online_kind.addItem("Video", "video")
        self.online_kind.addItem("Ảnh", "image")
        self.online_kind.addItem("Âm thanh", "audio")
        row1.addWidget(self.online_provider, 1)
        row1.addWidget(self.online_kind)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        self.online_query = QLineEdit()
        self.online_query.setPlaceholderText("Từ khóa hoặc URL https://github.com/owner/repo…")
        self.online_query.returnPressed.connect(self.search_online)
        row2.addWidget(self.online_query, 1)
        row2.addWidget(button("Tìm", primary=True, slot=self.search_online))
        lay.addLayout(row2)

        self.online_status = QLabel("Nguồn công khai có giấy phép rõ ràng. Xem thử rồi mới nhập (chỉ nhập định dạng hỗ trợ).")
        self.online_status.setWordWrap(True)
        self.online_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lay.addWidget(self.online_status)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        self.online_host = QWidget()
        self.online_lay = QVBoxLayout(self.online_host)
        self.online_lay.setSpacing(6)
        self.online_lay.addStretch(1)
        sc.setWidget(self.online_host)
        lay.addWidget(sc, 1)
        return w

    def _build_preview_panel(self) -> QFrame:
        panel = QFrame()
        panel.setStyleSheet("QFrame { background: #0B0E15; border: 1px solid #222B3E; border-radius: 8px; }")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self.preview_canvas = PreviewCanvasWidget()
        self.preview_canvas.clipSelected.connect(self._on_canvas_clip_selected)
        self.preview_canvas.textMoved.connect(self._on_preview_text_moved)
        lay.addWidget(self.preview_canvas, 1)

        # Transport & Ratio Bar
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.timecode_lbl = QLabel("00:00:00:00 / 00:00:00:00")
        self.timecode_lbl.setStyleSheet("color: #E2E8F0; font-family: Consolas, monospace; font-size: 11px;")
        bar.addWidget(self.timecode_lbl)
        bar.addStretch(1)

        for txt, slot in (
            ("⏮", lambda: self.seek(0.0)),
            ("⏪", lambda: self.seek(max(0.0, self.playhead - 0.5))),
        ):
            b = QPushButton(txt)
            b.setFixedSize(28, 28)
            b.clicked.connect(slot)
            bar.addWidget(b)

        self.play_btn = QPushButton("▶")
        self.play_btn.setFixedSize(36, 36)
        self.play_btn.setStyleSheet("background: #FFFFFF; color: #0B0E15; border-radius: 18px; font-weight: bold; font-size: 14px;")
        self.play_btn.clicked.connect(self.toggle_play)
        bar.addWidget(self.play_btn)

        for txt, slot in (
            ("⏩", lambda: self.seek(self.playhead + 0.5)),
            ("⏭", lambda: self.seek(self._current_duration())),
        ):
            b = QPushButton(txt)
            b.setFixedSize(28, 28)
            b.clicked.connect(slot)
            bar.addWidget(b)

        bar.addStretch(1)
        bar.addWidget(QLabel("🔊"))
        self.vol_slider = QSlider(Qt.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(80)
        self.vol_slider.setFixedWidth(74)
        self.vol_slider.valueChanged.connect(self._on_preview_volume_changed)
        bar.addWidget(self.vol_slider)

        self.aspect_combo = QComboBox()
        for ar in ("16:9", "9:16", "1:1"):
            self.aspect_combo.addItem(ar, ar)
        self.aspect_combo.currentIndexChanged.connect(self._on_aspect_changed)
        bar.addWidget(self.aspect_combo)

        self.quick_note_btn = button("📝 Ghi chú", slot=self.quick_add_note_dialog)
        self.quick_note_btn.setObjectName("small")
        bar.addWidget(self.quick_note_btn)
        lay.addLayout(bar)
        return panel

    def _build_inspector_panel(self) -> QFrame:
        panel = QFrame()
        panel.setMinimumWidth(220)
        panel.setStyleSheet("QFrame { background: #111520; border: 1px solid #222B3E; border-radius: 8px; }")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        lay.addWidget(label("Thuộc tính clip", "h3"))

        self.insp_title = QLabel("Chọn một clip trên timeline để chỉnh thuộc tính.")
        self.insp_title.setWordWrap(True)
        self.insp_title.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lay.addWidget(self.insp_title)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        form_host = QWidget()
        self.insp_form = QFormLayout(form_host)
        self.insp_form.setSpacing(6)

        self.sp_start = QDoubleSpinBox()
        self.sp_start.setRange(0.0, 36000.0)
        self.sp_start.setDecimals(2)
        self.sp_start.setSuffix(" s")
        self.sp_dur = QDoubleSpinBox()
        self.sp_dur.setRange(0.05, 3600.0)
        self.sp_dur.setDecimals(2)
        self.sp_dur.setSuffix(" s")
        self.sp_vol = QDoubleSpinBox()
        self.sp_vol.setRange(-60.0, 12.0)
        self.sp_vol.setDecimals(1)
        self.sp_vol.setSuffix(" dB")
        self.sp_x = QDoubleSpinBox()
        self.sp_x.setRange(0.0, 1.0)
        self.sp_x.setSingleStep(0.05)
        self.sp_y = QDoubleSpinBox()
        self.sp_y.setRange(0.0, 1.0)
        self.sp_y.setSingleStep(0.05)
        self.sp_scale = QDoubleSpinBox()
        self.sp_scale.setRange(0.1, 4.0)
        self.sp_scale.setSingleStep(0.1)

        self.ed_text = QLineEdit()
        self.sp_font = QSpinBox()
        self.sp_font.setRange(12, 160)
        self.ed_color = QLineEdit()
        self.ed_bg = QLineEdit()
        self.chk_bold = QCheckBox("In đậm")
        self.ed_fx_params = QLineEdit()
        self.ed_fx_params.setPlaceholderText('{"contrast": 1.1}')

        self.insp_form.addRow("Bắt đầu:", self.sp_start)
        self.insp_form.addRow("Thời lượng:", self.sp_dur)
        self.insp_form.addRow("Âm lượng:", self.sp_vol)
        self.insp_form.addRow("Vị trí X:", self.sp_x)
        self.insp_form.addRow("Vị trí Y:", self.sp_y)
        self.insp_form.addRow("Tỷ lệ:", self.sp_scale)
        self.insp_form.addRow("Nội dung chữ:", self.ed_text)
        self.insp_form.addRow("Cỡ chữ:", self.sp_font)
        self.insp_form.addRow("Màu chữ:", self.ed_color)
        self.insp_form.addRow("Màu nền:", self.ed_bg)
        self.insp_form.addRow("", self.chk_bold)
        self.insp_form.addRow("Hiệu ứng (JSON):", self.ed_fx_params)

        self.insp_apply_btn = button("Áp dụng thuộc tính", primary=True, slot=self.apply_inspector_changes)
        self.insp_form.addRow(self.insp_apply_btn)
        sc.setWidget(form_host)
        lay.addWidget(sc, 1)
        return panel

    def _build_timeline_panel(self) -> QFrame:
        panel = QFrame()
        panel.setStyleSheet("QFrame { background: #0E1118; border: 1px solid #222B3E; border-radius: 8px; }")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        # Collapsible Timeline Toolbar
        self.timeline_toolbar = QFrame()
        tb = QHBoxLayout(self.timeline_toolbar)
        tb.setContentsMargins(4, 2, 4, 2)
        tb.setSpacing(5)

        self.btn_undo = button("↩ Hoàn tác", slot=self.undo)
        self.btn_redo = button("↪ Làm lại", slot=self.redo)
        self.btn_split = button("✂ Tách (S)", slot=self.split_selected_at_playhead)
        self.btn_delete = button("🗑 Xóa", slot=self.delete_selected)
        self.btn_copy = button("Sao chép", slot=self.copy_selected)
        self.btn_paste = button("Dán", slot=self.paste_clipboard)
        self.btn_dup = button("Nhân bản", slot=self.duplicate_selected)
        for b in (self.btn_undo, self.btn_redo, self.btn_split, self.btn_delete, self.btn_copy, self.btn_paste, self.btn_dup):
            b.setObjectName("small")
            tb.addWidget(b)

        self.chk_snap = QCheckBox("Snap")
        self.chk_snap.setChecked(True)
        self.chk_snap.toggled.connect(lambda v: setattr(self.timeline_canvas, "snap_enabled", bool(v)))
        tb.addWidget(self.chk_snap)
        tb.addStretch(1)

        tb.addWidget(QLabel("Zoom:"))
        self.zoom_slider = QSlider(Qt.Horizontal)
        self.zoom_slider.setRange(20, 240)
        self.zoom_slider.setValue(72)
        self.zoom_slider.setFixedWidth(105)
        self.zoom_slider.valueChanged.connect(lambda v: self.timeline_canvas.set_zoom(float(v)))
        tb.addWidget(self.zoom_slider)

        fit_btn = button("Vừa khung", slot=lambda: self.timeline_canvas.fit_to_width(self.timeline_scroll.viewport().width()))
        fit_btn.setObjectName("small")
        tb.addWidget(fit_btn)
        lay.addWidget(self.timeline_toolbar)

        # Painted multi-track timeline inside scroll area
        self.timeline_scroll = QScrollArea()
        self.timeline_scroll.setWidgetResizable(True)
        self.timeline_scroll.setFrameShape(QFrame.NoFrame)
        self.timeline_canvas = TimelineCanvasWidget()
        self.timeline_canvas.playheadChanged.connect(self.seek)
        self.timeline_canvas.selectionChanged.connect(self._on_selection_changed)
        self.timeline_canvas.clipMoved.connect(self._on_clip_moved)
        self.timeline_canvas.clipTrimmed.connect(self._on_clip_trimmed)
        self.timeline_canvas.trackToggleLock.connect(self._on_track_lock)
        self.timeline_canvas.trackToggleMute.connect(self._on_track_mute)
        self.timeline_canvas.itemDropped.connect(self._on_library_item_dropped)
        self.timeline_canvas.noteClicked.connect(self._on_note_clicked)
        self.timeline_scroll.setWidget(self.timeline_canvas)
        lay.addWidget(self.timeline_scroll, 1)
        return panel

    # ------------------------------------------------------------------ Panel Layout Persistence
    def set_panel_visible(self, key: str, visible: bool):
        mapping = {
            "ai": (self.ai_panel, self.toggle_ai_btn),
            "library": (self.library_panel, self.toggle_lib_btn),
            "inspector": (self.inspector_panel, self.toggle_insp_btn),
            "toolbar": (self.timeline_toolbar, self.toggle_tb_btn),
        }
        if key not in mapping:
            return
        widget, btn = mapping[key]
        widget.setVisible(bool(visible))
        if btn.isChecked() != bool(visible):
            btn.blockSignals(True)
            btn.setChecked(bool(visible))
            btn.blockSignals(False)
        self._save_layout_prefs()

    def _save_layout_prefs(self):
        prefs.set_json(LAYOUT_PREF_KEY, {
            "ai": self.toggle_ai_btn.isChecked(),
            "library": self.toggle_lib_btn.isChecked(),
            "inspector": self.toggle_insp_btn.isChecked(),
            "toolbar": self.toggle_tb_btn.isChecked(),
        })

    def _restore_layout_prefs(self):
        saved = prefs.get_json(LAYOUT_PREF_KEY, {}) or {}
        if not isinstance(saved, dict):
            return
        for k in ("ai", "library", "inspector", "toolbar"):
            if k in saved:
                self.set_panel_visible(k, bool(saved[k]))

    # ------------------------------------------------------------------ Page Lifecycle
    def on_show(self):
        super().on_show()
        self.refresh_projects()

    def on_hide(self):
        super().on_hide()
        self.stop_play()
        self.agent_poll_timer.stop()
        self.export_poll_timer.stop()

    # ------------------------------------------------------------------ Keyboard Shortcuts (Focus-Safe)
    def handle_shortcut_key(self, event) -> bool:
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.ControlModifier)
        shift = bool(mods & Qt.ShiftModifier)

        if key == Qt.Key_Space and not ctrl:
            self.toggle_play()
            return True
        if key == Qt.Key_Left and not ctrl:
            self.seek(max(0.0, self.playhead - (1.0 if shift else 0.1)))
            return True
        if key == Qt.Key_Right and not ctrl:
            self.seek(self.playhead + (1.0 if shift else 0.1))
            return True
        if key in (Qt.Key_Delete, Qt.Key_Backspace) and not ctrl:
            if self.selected_clip_ids:
                self.delete_selected()
                return True
            return False
        if ctrl and key == Qt.Key_Z and not shift:
            self.undo()
            return True
        if ctrl and ((key == Qt.Key_Z and shift) or key == Qt.Key_Y):
            self.redo()
            return True
        if ctrl and key == Qt.Key_C:
            self.copy_selected()
            return True
        if ctrl and key == Qt.Key_V:
            self.paste_clipboard()
            return True
        if ctrl and key == Qt.Key_D:
            self.duplicate_selected()
            return True
        if (key == Qt.Key_S and not ctrl) or (ctrl and key == Qt.Key_B):
            self.split_selected_at_playhead()
            return True
        return False

    # ------------------------------------------------------------------ Project Loading & State Sync
    def _active_timeline(self) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
        proj = self.project or {}
        did = str(proj.get("active_draft_id") or "")
        if did:
            d = next((x for x in (proj.get("drafts") or []) if x.get("draft_id") == did), None)
            if d:
                return d["timeline"], str(d.get("aspect_ratio") or proj.get("aspect_ratio") or "16:9"), d
        return proj.get("timeline") or {"tracks": []}, str(proj.get("aspect_ratio") or "16:9"), None

    def _current_duration(self) -> float:
        tl, _ar, _d = self._active_timeline()
        m = 0.0
        for t in tl.get("tracks") or []:
            for c in t.get("clips") or []:
                m = max(m, float(c.get("start") or 0.0) + float(c.get("duration") or 0.0))
        return round(m, 3)

    def refresh_projects(self):
        def ok(r):
            self.capabilities = r.get("capabilities") or {}
            self._update_agent_status_banner()
            projs = r.get("projects") or []
            self.proj_combo.blockSignals(True)
            self.proj_combo.clear()
            for p in projs:
                self.proj_combo.addItem(f"{p.get('name')} ({p.get('aspect_ratio', '16:9')})", p["project_id"])
            if projs:
                idx = self.proj_combo.findData(self.project_id)
                self.proj_combo.setCurrentIndex(max(0, idx))
                self.proj_combo.blockSignals(False)
                self.load_project(self.proj_combo.currentData())
            else:
                self.proj_combo.blockSignals(False)
                run_async(
                    lambda: self.api.post("/api/editor/create", {"name": "Dự án đầu tiên", "aspect_ratio": "16:9"}),
                    lambda created: self._on_project_created(created),
                    lambda e: self.toast(str(e), True),
                )

        run_async(lambda: self.api.get("/api/editor/projects"), ok, lambda e: self.toast(str(e), True))

    def _on_project_created(self, proj: dict[str, Any]):
        self.project_id = proj["project_id"]
        self._apply_project(proj)
        self.refresh_projects()

    def create_new_project(self):
        name, ok = QInputDialog.getText(self, "Dự án dựng video mới", "Tên dự án:", text="Short 9:16 mới")
        if not ok or not name.strip():
            return
        run_async(
            lambda: self.api.post("/api/editor/create", {"name": name.strip(), "aspect_ratio": self.aspect_combo.currentData() or "16:9"}),
            self._on_project_created,
            lambda e: self.toast(str(e), True),
        )

    def _on_project_selected(self, _idx: int):
        pid = self.proj_combo.currentData()
        if pid and pid != self.project_id:
            self.load_project(pid)

    def load_project(self, project_id: str):
        self.project_id = project_id
        run_async(lambda: self.api.get(f"/api/editor/project/{project_id}"), self._apply_project, lambda e: self.toast(str(e), True))

    def _apply_project(self, proj: dict[str, Any]):
        if not isinstance(proj, dict) or not proj.get("project_id"):
            return
        self.project = proj
        self.project_id = proj["project_id"]
        tl, ar, draft = self._active_timeline()

        # Draft banner & selector
        self.draft_combo.blockSignals(True)
        self.draft_combo.clear()
        self.draft_combo.addItem(f"Bản chính (v{proj.get('version', 1)})", "")
        for d in reversed(proj.get("drafts") or []):
            st_tag = {"pending": "Chờ duyệt", "approved": "Đã duyệt", "discarded": "Đã bỏ", "conflict": "Xung đột"}.get(d.get("status"), "")
            self.draft_combo.addItem(f"Bản nháp v{d.get('version_num')} · {st_tag}", d["draft_id"])
        idx = self.draft_combo.findData(proj.get("active_draft_id") or "")
        self.draft_combo.setCurrentIndex(max(0, idx))
        self.draft_combo.blockSignals(False)

        if draft and draft.get("status") in ("pending", "conflict"):
            self.draft_status_lbl.setText(f"● Chờ bạn duyệt · Bản nháp v{draft.get('version_num')} ({draft.get('agent', 'AI')})")
            self.draft_status_lbl.setStyleSheet("color: #FD780F; font-size: 11px; font-weight: 700; background: transparent;")
            self.approve_draft_btn.show()
            self.discard_draft_btn.show()
            self.preview_canvas.set_draft_badge(f"Bản nháp v{draft.get('version_num')}")
        else:
            self.draft_status_lbl.setText(f"● Bản chính v{proj.get('version', 1)}")
            self.draft_status_lbl.setStyleSheet("color: #34D399; font-size: 11px; font-weight: 600; background: transparent;")
            self.approve_draft_btn.hide()
            self.discard_draft_btn.hide()
            self.preview_canvas.set_draft_badge("")

        # Aspect ratio sync
        self.aspect_combo.blockSignals(True)
        ai = self.aspect_combo.findData(ar)
        self.aspect_combo.setCurrentIndex(max(0, ai))
        self.aspect_combo.blockSignals(False)
        self.preview_canvas.set_aspect_ratio(ar)

        # Undo/Redo enablement
        self.btn_undo.setEnabled(bool(proj.get("can_undo")))
        self.btn_redo.setEnabled(bool(proj.get("can_redo")))

        # Timeline, Library, Chat, Notes, Inspector, Preview
        highlights = draft.get("highlights") if draft else []
        self.timeline_canvas.set_data(
            tl.get("tracks") or [],
            (proj.get("library") or {}).get("assets") or [],
            proj.get("notes") or [],
            highlights,
        )
        self._render_library()
        self._render_chat()
        self._render_notes()
        self._render_inspector()
        self._update_timecode_label()
        self._refresh_preview_frame()

        # Check active AI run
        run = proj.get("agent_run") or {}
        if run.get("status") == "running":
            self.send_ai_btn.setEnabled(False)
            self.stop_ai_btn.setEnabled(True)
            if not self.agent_poll_timer.isActive():
                self.agent_poll_timer.start()

    # ------------------------------------------------------------------ Shared Command Dispatcher (UI -> Unified Backend)
    def _dispatch_command(self, cmd_type: str, params: dict[str, Any], *, toast_ok: str = ""):
        if not self.project_id:
            return
        did = str((self.project or {}).get("active_draft_id") or "")
        body = {"project_id": self.project_id, "type": cmd_type, "params": params, "draft_id": did}

        def ok(r):
            if r.get("project"):
                self._apply_project(r["project"])
            if toast_ok:
                self.toast(toast_ok)

        run_async(lambda: self.api.post("/api/editor/command", body), ok, lambda e: self.toast(str(e), True))

    def undo(self):
        if not self.project_id:
            return
        did = str((self.project or {}).get("active_draft_id") or "")
        run_async(
            lambda: self.api.post("/api/editor/undo", {"project_id": self.project_id, "draft_id": did}),
            lambda r: self._apply_project(r.get("project") or {}),
            lambda e: self.toast(str(e), True),
        )

    def redo(self):
        if not self.project_id:
            return
        did = str((self.project or {}).get("active_draft_id") or "")
        run_async(
            lambda: self.api.post("/api/editor/redo", {"project_id": self.project_id, "draft_id": did}),
            lambda r: self._apply_project(r.get("project") or {}),
            lambda e: self.toast(str(e), True),
        )

    # ------------------------------------------------------------------ Timeline & Preview Actions
    def _on_selection_changed(self, ids: list[str]):
        self.selected_clip_ids = list(ids)
        self._render_inspector()
        self._sync_preview_text_overlays()

    def _on_canvas_clip_selected(self, clip_id: str):
        self.selected_clip_ids = [clip_id]
        self.timeline_canvas.selected_ids = [clip_id]
        self.timeline_canvas.update()
        self._render_inspector()

    def _on_preview_text_moved(self, clip_id: str, nx: float, ny: float):
        self._dispatch_command("update_clip", {"clip_id": clip_id, "fields": {"x": nx, "y": ny}})

    def _on_clip_moved(self, clip_id: str, new_start: float, target_track_id: str):
        self._dispatch_command("move_clip", {"clip_id": clip_id, "start": new_start, "target_track_id": target_track_id})

    def _on_clip_trimmed(self, clip_id: str, new_start: float, new_duration: float):
        self._dispatch_command("trim_clip", {"clip_id": clip_id, "start": new_start, "duration": new_duration})

    def _on_track_lock(self, track_id: str, locked: bool):
        self._dispatch_command("set_track_state", {"track_id": track_id, "locked": locked})

    def _on_track_mute(self, track_id: str, muted: bool):
        self._dispatch_command("set_track_state", {"track_id": track_id, "muted": muted})

    def _on_aspect_changed(self, _idx: int):
        ar = self.aspect_combo.currentData()
        if ar and self.project:
            _tl, cur_ar, _d = self._active_timeline()
            if ar != cur_ar:
                self._dispatch_command("set_aspect_ratio", {"aspect_ratio": ar})

    def split_selected_at_playhead(self):
        if not self.project:
            return
        tl, _ar, _d = self._active_timeline()
        target_id = ""
        if self.selected_clip_ids:
            target_id = self.selected_clip_ids[0]
        else:
            # Find first unlocked clip intersecting playhead
            for tr in tl.get("tracks") or []:
                if tr.get("locked"):
                    continue
                for c in tr.get("clips") or []:
                    st = float(c.get("start") or 0.0)
                    if st + 0.05 < self.playhead < st + float(c.get("duration") or 0.0) - 0.05:
                        target_id = c["clip_id"]
                        break
                if target_id:
                    break
        if not target_id:
            return self.toast("Đặt playhead bên trong một clip (hoặc chọn clip) để tách.", True)
        self._dispatch_command("split_clip", {"clip_id": target_id, "at_time": round(self.playhead, 3)}, toast_ok="Đã tách clip tại playhead.")

    def delete_selected(self):
        if not self.selected_clip_ids:
            return self.toast("Chọn ít nhất một clip để xóa.", True)
        self._dispatch_command("delete_clips", {"clip_ids": list(self.selected_clip_ids)})
        self.selected_clip_ids = []

    def copy_selected(self):
        if not self.selected_clip_ids or not self.project:
            return
        tl, _ar, _d = self._active_timeline()
        sel = set(self.selected_clip_ids)
        self.clipboard_clips = [
            dict(c) for tr in (tl.get("tracks") or []) for c in (tr.get("clips") or []) if c.get("clip_id") in sel
        ]
        if self.clipboard_clips:
            self.toast(f"Đã sao chép {len(self.clipboard_clips)} clip.")

    def paste_clipboard(self):
        if not self.clipboard_clips:
            return self.toast("Chưa có clip nào trong bộ nhớ tạm (Ctrl+C trước).", True)
        self._dispatch_command("paste_clips", {"clips": self.clipboard_clips, "at_time": round(self.playhead, 3)})

    def duplicate_selected(self):
        if not self.selected_clip_ids:
            return self.toast("Chọn clip cần nhân bản.", True)
        self._dispatch_command("duplicate_clips", {"clip_ids": list(self.selected_clip_ids)})

    def _on_library_item_dropped(self, payload: dict[str, Any], track_id: str, drop_time: float):
        dkind = str(payload.get("drag_kind") or payload.get("kind") or "")
        if dkind == "text":
            self._dispatch_command("add_text", {
                "track_id": track_id if track_id.startswith("T") else "T1",
                "text": payload.get("text") or "Tiêu đề mới",
                "start": round(drop_time, 3),
                "duration": 3.0,
                "font_size": payload.get("font_size", 44),
                "color": payload.get("color", "#FFFFFF"),
                "bg_color": payload.get("bg_color", "#00000099"),
                "x": payload.get("x", 0.5),
                "y": payload.get("y", 0.8),
                "bold": payload.get("bold", True),
                "align": payload.get("align", "center"),
            }, toast_ok="Đã thêm văn bản lên timeline.")
        elif dkind == "effect":
            self._dispatch_command("add_effect", {
                "track_id": track_id if track_id.startswith("FX") else "FX1",
                "preset_id": payload.get("preset_id"),
                "start": round(drop_time, 3),
                "duration": 3.0,
                "params": payload.get("defaults") or {},
            }, toast_ok=f"Đã thêm hiệu ứng {payload.get('name', '')}.")
        elif payload.get("asset_id"):
            self._dispatch_command("add_clip", {
                "asset_id": payload["asset_id"],
                "track_id": track_id,
                "start": round(drop_time, 3),
            })

    # ------------------------------------------------------------------ Playback & Preview Rendering
    def seek(self, sec: float):
        self.playhead = round(max(0.0, float(sec or 0.0)), 3)
        self.timeline_canvas.set_playhead(self.playhead)
        self._update_timecode_label()
        self._sync_preview_text_overlays()
        self._refresh_preview_frame()

    def toggle_play(self):
        if self.playing:
            self.stop_play()
        else:
            dur = self._current_duration()
            if dur <= 0.05:
                return
            if self.playhead >= dur - 0.05:
                self.playhead = 0.0
            self.playing = True
            self._last_tick = time.monotonic()
            self.play_btn.setText("⏸")
            self._sync_media_player_audio(start=True)
            self.play_timer.start()

    def stop_play(self):
        self.playing = False
        self.play_timer.stop()
        self.play_btn.setText("▶")
        if self._media_player is not None:
            try:
                self._media_player.pause()
            except Exception:
                pass

    def _on_play_tick(self):
        now = time.monotonic()
        dt = max(0.01, min(0.25, now - self._last_tick))
        self._last_tick = now
        dur = self._current_duration()
        nxt = self.playhead + dt
        if nxt >= dur:
            self.seek(dur)
            self.stop_play()
            return
        self.playhead = round(nxt, 3)
        self.timeline_canvas.set_playhead(self.playhead)
        self._update_timecode_label()
        self._sync_preview_text_overlays()
        self._refresh_preview_frame()

    def _sync_media_player_audio(self, start: bool = False):
        if self._media_player is None or not self.project:
            return
        tl, _ar, _d = self._active_timeline()
        # Pick primary active audio or video clip with audio at playhead for live sound
        src_path, offset_ms = "", 0
        for kind in ("audio", "video"):
            for tr in tl.get("tracks") or []:
                if tr.get("kind") != kind or tr.get("muted"):
                    continue
                for c in tr.get("clips") or []:
                    st = float(c.get("start") or 0.0)
                    if not c.get("muted") and st <= self.playhead < st + float(c.get("duration") or 0.0):
                        sp = str(c.get("source_path") or "")
                        if sp and Path(sp).is_file():
                            src_path = sp
                            offset_ms = int(round((float(c.get("source_in") or 0.0) + (self.playhead - st)) * 1000))
                            break
                if src_path:
                    break
            if src_path:
                break
        if src_path and start:
            try:
                self._media_player.setSource(QUrl.fromLocalFile(src_path))
                self._media_player.setPosition(max(0, offset_ms))
                self._media_player.play()
            except Exception:
                pass

    def _on_preview_volume_changed(self, val: int):
        if self._audio_output is not None:
            try:
                self._audio_output.setVolume(max(0.0, min(1.0, val / 100.0)))
            except Exception:
                pass

    def _update_timecode_label(self):
        fps = float((self.project or {}).get("fps") or 30.0)
        self.timecode_lbl.setText(f"{format_timecode(self.playhead, fps)} / {format_timecode(self._current_duration(), fps)}")

    def _sync_preview_text_overlays(self):
        tl, _ar, _d = self._active_timeline()
        active_texts = []
        for tr in tl.get("tracks") or []:
            if tr.get("kind") != "text" or tr.get("muted"):
                continue
            for c in tr.get("clips") or []:
                st = float(c.get("start") or 0.0)
                if not c.get("muted") and st <= self.playhead < st + float(c.get("duration") or 0.0):
                    active_texts.append(c)
        sel = self.selected_clip_ids[0] if self.selected_clip_ids else ""
        self.preview_canvas.set_text_overlays(active_texts, selected_id=sel)

    def _refresh_preview_frame(self):
        if not self.project_id or self._preview_busy or not getattr(self.api, "ready", True):
            return
        self._preview_busy = True
        pid = self.project_id
        did = str((self.project or {}).get("active_draft_id") or "")
        tc = round(self.playhead, 2)

        def fetch():
            if hasattr(self.api, "get_bytes"):
                return self.api.get_bytes(f"/api/editor/preview/{pid}?t={tc}&draft={did}&text=0")
            return b""

        def ok(raw: bytes):
            self._preview_busy = False
            if raw:
                pm = QPixmap()
                if pm.loadFromData(raw):
                    self.preview_canvas.set_frame_pixmap(pm)

        def fail(_e):
            self._preview_busy = False

        run_async(fetch, ok, fail)

    # ------------------------------------------------------------------ Library Rendering & Import
    def _clear_grid(self, grid: QGridLayout):
        while grid.count():
            item = grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _render_library(self):
        q = self.lib_search.text().strip().lower()
        assets = ((self.project or {}).get("library") or {}).get("assets") or []

        # 1. Phương tiện (Video + Image)
        self._clear_grid(self.media_grid)
        media_items = [a for a in assets if a.get("kind") in ("video", "image") and (not q or q in str(a.get("name", "")).lower())]
        for idx, a in enumerate(media_items):
            dur_s = format_short_time(float(a.get("duration") or 0.0)) if a.get("kind") == "video" else "Ảnh"
            payload = dict(a, drag_kind=a["kind"])
            tile = DraggableAssetTile(payload, thumb_path=str(a.get("thumbnail_path") or ""), badge=dur_s, subtitle=a.get("license", ""))
            tile.doubleClicked.connect(lambda p: self._on_library_item_dropped(p, "V1", self.playhead))
            self.media_grid.addWidget(tile, idx // 2, idx % 2)
        if not media_items:
            self.media_grid.addWidget(label("Chưa có video/ảnh. Bấm '+ Nhập file' hoặc chọn thư mục.", "muted"), 0, 0, 1, 2)

        # 2. Âm thanh
        self._clear_grid(self.audio_grid)
        audio_items = [a for a in assets if a.get("kind") == "audio" and (not q or q in str(a.get("name", "")).lower())]
        for idx, a in enumerate(audio_items):
            dur_s = format_short_time(float(a.get("duration") or 0.0))
            payload = dict(a, drag_kind="audio")
            tile = DraggableAssetTile(payload, badge=dur_s, subtitle=a.get("license", ""))
            tile.doubleClicked.connect(lambda p: self._on_library_item_dropped(p, "A1", self.playhead))
            self.audio_grid.addWidget(tile, idx // 2, idx % 2)
        if not audio_items:
            self.audio_grid.addWidget(label("Chưa có tệp âm thanh/nhạc nền trong thư viện.", "muted"), 0, 0, 1, 2)

        # 3. Văn bản
        self._clear_grid(self.text_grid)
        templates = (self.project or {}).get("text_templates") or self.capabilities.get("text_templates") or []
        for idx, tpl in enumerate(templates):
            if q and q not in str(tpl.get("name", "")).lower():
                continue
            payload = dict(tpl, drag_kind="text")
            tile = DraggableAssetTile(payload, badge="Text", subtitle=str(tpl.get("text") or "")[:18])
            tile.doubleClicked.connect(lambda p: self._on_library_item_dropped(p, "T1", self.playhead))
            self.text_grid.addWidget(tile, idx // 2, idx % 2)

        # 4. Hiệu ứng (Validated presets)
        self._clear_grid(self.fx_grid)
        presets = (self.project or {}).get("effect_presets") or self.capabilities.get("effect_presets") or []
        for idx, fx in enumerate(presets):
            if q and q not in str(fx.get("name", "")).lower() and q not in str(fx.get("preset_id", "")).lower():
                continue
            payload = dict(fx, drag_kind="effect")
            tile = DraggableAssetTile(payload, badge=str(fx.get("category") or "FX"), subtitle=str(fx.get("description") or "")[:20])
            tile.doubleClicked.connect(lambda p: self._on_library_item_dropped(p, "FX1", self.playhead))
            self.fx_grid.addWidget(tile, idx // 2, idx % 2)

    def import_files_dialog(self):
        if not self.project_id:
            return
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Nhập tệp phương tiện / âm thanh",
            "",
            "Media (*.mp4 *.mov *.mkv *.webm *.png *.jpg *.jpeg *.webp *.mp3 *.wav *.m4a *.aac *.flac *.ogg);;Tất cả (*.*)",
        )
        if not files:
            return
        run_async(
            lambda: self.api.post("/api/editor/import-files", {"project_id": self.project_id, "paths": files}),
            lambda r: (self._apply_project(r.get("project") or {}), self.toast(f"Đã nhập {len(r.get('added') or [])} tệp vào thư viện.")),
            lambda e: self.toast(str(e), True),
        )

    def import_folder_dialog(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa video / ảnh / âm thanh")
        if folder:
            self.folder_paste.setText(folder)
            self.import_pasted_folder()

    def import_pasted_folder(self):
        folder = self.folder_paste.text().strip().strip('"')
        if not folder or not self.project_id:
            return self.toast("Nhập hoặc dán đường dẫn thư mục trước khi quét.", True)
        run_async(
            lambda: self.api.post("/api/editor/import-folder", {"project_id": self.project_id, "folder": folder}),
            lambda r: (self._apply_project(r.get("project") or {}), self.toast(f"Đã quét {r.get('scanned', 0)} tệp (thêm mới {len(r.get('added') or [])}).")),
            lambda e: self.toast(str(e), True),
        )

    # ------------------------------------------------------------------ Online Library Search & Preview-Before-Import
    def search_online(self):
        q = self.online_query.text().strip()
        if not q:
            return self.toast("Nhập từ khóa tìm kiếm hoặc URL kho GitHub.", True)
        self.online_status.setText("Đang tìm kiếm nguồn công khai…")
        body = {
            "query": q,
            "provider": self.online_provider.currentData() or "wikimedia",
            "kind": self.online_kind.currentData() or "all",
            "limit": 12,
        }

        def ok(r):
            self._online_results = r.get("items") or []
            if not r.get("ok"):
                self.online_status.setText(str(r.get("error") or "Không tìm được tài nguyên."))
            else:
                self.online_status.setText(f"Tìm thấy {len(self._online_results)} tài nguyên có giấy phép từ {r.get('provider')}.")
            self._render_online_results()

        run_async(lambda: self.api.post("/api/editor/search-online", body), ok, lambda e: self.online_status.setText(str(e)))

    def _render_online_results(self):
        while self.online_lay.count() > 1:
            item = self.online_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for it in self._online_results:
            card = QFrame()
            card.setStyleSheet("QFrame { background: #161B27; border: 1px solid #263044; border-radius: 6px; }")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(8, 6, 8, 6)
            cl.setSpacing(3)
            t = QLabel(f"[{it.get('kind', '')}] {it.get('title', '')[:48]}")
            t.setStyleSheet("color: #F1F5F9; font-weight: 600; font-size: 11px; border: none;")
            cl.addWidget(t)
            meta = QLabel(f"Tác giả: {it.get('author', '—')} · Nguồn: {it.get('source', '—')} · Giấy phép: {it.get('license', '—')}")
            meta.setWordWrap(True)
            meta.setStyleSheet("color: #94A3B8; font-size: 10px; border: none;")
            cl.addWidget(meta)

            btns = QHBoxLayout()
            if it.get("kind") == "github_repo":
                open_b = button("Mở xem tệp kho này", slot=lambda _=False, u=it.get("source_url", ""): (self.online_query.setText(u), self.search_online()))
                open_b.setObjectName("small")
                btns.addWidget(open_b)
            else:
                prev_b = button("Xem thử", slot=lambda _=False, item=it: self._preview_online_item(item))
                imp_b = button("Nhập", primary=True, slot=lambda _=False, item=it: self._import_online_item(item))
                prev_b.setObjectName("small")
                imp_b.setObjectName("small")
                btns.addWidget(prev_b)
                btns.addWidget(imp_b)
            btns.addStretch(1)
            cl.addLayout(btns)
            self.online_lay.insertWidget(self.online_lay.count() - 1, card)

    def _preview_online_item(self, item: dict[str, Any]):
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Xem thử tài nguyên — {item.get('title', '')}")
        dlg.resize(440, 320)
        lay = QVBoxLayout(dlg)
        info = QLabel(
            f"<b>Tên:</b> {item.get('title', '')}<br>"
            f"<b>Loại:</b> {item.get('kind', '')}<br>"
            f"<b>Tác giả:</b> {item.get('author', '')}<br>"
            f"<b>Nguồn:</b> {item.get('source', '')}<br>"
            f"<b>Giấy phép:</b> {item.get('license', '')}<br>"
            f"<b>URL nguồn:</b> {item.get('source_url', '')}"
        )
        info.setWordWrap(True)
        lay.addWidget(info)
        btns = QHBoxLayout()
        btns.addStretch(1)
        btns.addWidget(button("Nhập vào thư viện", primary=True, slot=lambda: (dlg.accept(), self._import_online_item(item))))
        btns.addWidget(button("Đóng", slot=dlg.reject))
        lay.addLayout(btns)
        dlg.exec()

    def _import_online_item(self, item: dict[str, Any]):
        if not self.project_id:
            return

        def ok(r):
            if r.get("project"):
                self._apply_project(r["project"])
            imp = r.get("imported") or {}
            if imp.get("kind") == "effect_preset":
                self._dispatch_command("add_effect", {"preset_id": imp["preset_id"], "start": self.playhead, "duration": 3.0, "params": imp.get("params") or {}})
                self.toast(f"Đã nhập và gắn preset hiệu ứng {imp.get('name', '')}.")
            else:
                self.toast(f"Đã nhập '{imp.get('name', '')}' ({imp.get('license', '')}) vào thư viện cục bộ.")

        run_async(
            lambda: self.api.post("/api/editor/import-online", {"project_id": self.project_id, "item": item}),
            ok,
            lambda e: self.toast(str(e), True),
        )

    # ------------------------------------------------------------------ Inspector Properties
    def _render_inspector(self):
        self._inspector_guard = True
        try:
            tl, _ar, _d = self._active_timeline()
            clip = None
            if self.selected_clip_ids:
                cid = self.selected_clip_ids[0]
                for tr in tl.get("tracks") or []:
                    for c in tr.get("clips") or []:
                        if c.get("clip_id") == cid:
                            clip = c
                            break
                    if clip:
                        break
            has = clip is not None
            for w in (self.sp_start, self.sp_dur, self.sp_vol, self.sp_x, self.sp_y, self.sp_scale,
                      self.ed_text, self.sp_font, self.ed_color, self.ed_bg, self.chk_bold, self.ed_fx_params, self.insp_apply_btn):
                w.setEnabled(has)
            if not clip:
                self.insp_title.setText("Chọn một clip trên timeline để chỉnh thuộc tính.")
                return
            self.insp_title.setText(f"[{clip.get('track_id')}] {clip.get('name')} ({clip.get('kind')})")
            self.sp_start.setValue(float(clip.get("start") or 0.0))
            self.sp_dur.setValue(float(clip.get("duration") or 1.0))
            self.sp_vol.setValue(float(clip.get("volume_db") or 0.0))
            self.sp_x.setValue(float(clip.get("x") if clip.get("x") is not None else 0.5))
            self.sp_y.setValue(float(clip.get("y") if clip.get("y") is not None else 0.5))
            self.sp_scale.setValue(float(clip.get("scale") if clip.get("scale") is not None else 1.0))
            is_txt = clip.get("kind") == "text"
            is_fx = clip.get("kind") == "effect"
            self.ed_text.setEnabled(is_txt)
            self.sp_font.setEnabled(is_txt)
            self.ed_color.setEnabled(is_txt)
            self.ed_bg.setEnabled(is_txt)
            self.chk_bold.setEnabled(is_txt)
            self.ed_fx_params.setEnabled(is_fx)
            self.ed_text.setText(str(clip.get("text") or ""))
            self.sp_font.setValue(int(clip.get("font_size") or 44))
            self.ed_color.setText(str(clip.get("color") or "#FFFFFF"))
            self.ed_bg.setText(str(clip.get("bg_color") or "#00000099"))
            self.chk_bold.setChecked(bool(clip.get("bold", True)))
            self.ed_fx_params.setText(json.dumps(clip.get("params") or {}, ensure_ascii=False) if is_fx else "")
        finally:
            self._inspector_guard = False

    def apply_inspector_changes(self):
        if not self.selected_clip_ids or not self.project:
            return
        cid = self.selected_clip_ids[0]
        fields: dict[str, Any] = {
            "duration": round(self.sp_dur.value(), 3),
            "volume_db": round(self.sp_vol.value(), 1),
            "x": round(self.sp_x.value(), 3),
            "y": round(self.sp_y.value(), 3),
            "scale": round(self.sp_scale.value(), 2),
        }
        if self.ed_text.isEnabled():
            fields["text"] = self.ed_text.text().strip()
            fields["font_size"] = self.sp_font.value()
            fields["color"] = self.ed_color.text().strip()
            fields["bg_color"] = self.ed_bg.text().strip()
            fields["bold"] = self.chk_bold.isChecked()
        if self.ed_fx_params.isEnabled() and self.ed_fx_params.text().strip():
            try:
                fields["params"] = json.loads(self.ed_fx_params.text().strip())
            except ValueError:
                return self.toast("Tham số hiệu ứng JSON không hợp lệ.", True)

        # Also update start time if changed
        tl, _ar, _d = self._active_timeline()
        cur_clip = next((c for tr in (tl.get("tracks") or []) for c in (tr.get("clips") or []) if c["clip_id"] == cid), None)
        if cur_clip and abs(self.sp_start.value() - float(cur_clip.get("start") or 0.0)) > 0.01:
            self._dispatch_command("move_clip", {"clip_id": cid, "start": round(self.sp_start.value(), 3)})
        self._dispatch_command("update_clip", {"clip_id": cid, "fields": fields}, toast_ok="Đã cập nhật thuộc tính clip.")

    # ------------------------------------------------------------------ AI Chat, Timecode Notes & Draft Review
    def _update_agent_status_banner(self):
        agents = self.capabilities.get("agents") or {}
        aid = self.agent_combo.currentData() or "claude"
        info = agents.get(aid) or {}
        if not info:
            return
        if info.get("ready"):
            self.agent_status_lbl.setText(f"● {info.get('name')} đã sẵn sàng ({info.get('binary', '')})")
            self.agent_status_lbl.setStyleSheet("color: #34D399; font-size: 11px; padding: 4px 6px; background: #0C1A16; border-radius: 5px;")
        else:
            self.agent_status_lbl.setText(f"⚠ {info.get('guide') or 'CLI chưa sẵn sàng.'}")
            self.agent_status_lbl.setStyleSheet("color: #FBBF24; font-size: 11px; padding: 4px 6px; background: #1E190C; border-radius: 5px;")

    def send_ai_chat(self):
        if not self.project_id:
            return
        txt = self.chat_input.toPlainText().strip()
        if not txt:
            return self.toast("Nhập yêu cầu dựng video cho AI trước khi gửi.", True)
        aid = self.agent_combo.currentData() or "claude"
        self.chat_input.clear()
        self.send_ai_btn.setEnabled(False)
        self.stop_ai_btn.setEnabled(True)

        def ok(r):
            if r.get("project"):
                self._apply_project(r["project"])
            self._render_agent_run(r.get("run") or {})
            if not self.agent_poll_timer.isActive():
                self.agent_poll_timer.start()

        def fail(e):
            self.send_ai_btn.setEnabled(True)
            self.stop_ai_btn.setEnabled(False)
            self.toast(str(e), True)

        run_async(
            lambda: self.api.post("/api/editor/agent-chat", {"project_id": self.project_id, "agent": aid, "message": txt}),
            ok,
            fail,
        )

    def stop_ai_chat(self):
        if not self.project_id:
            return
        run_async(lambda: self.api.post("/api/editor/agent-stop", {"project_id": self.project_id}), lambda r: self._render_agent_run(r or {}), lambda e: self.toast(str(e), True))

    def _poll_agent_run(self):
        if not self.project_id:
            self.agent_poll_timer.stop()
            return

        def ok(r):
            run = r.get("run") or {}
            if r.get("agents"):
                self.capabilities["agents"] = r["agents"]
                self._update_agent_status_banner()
            self._render_agent_run(run)
            if run.get("status") != "running":
                self.agent_poll_timer.stop()
                self.send_ai_btn.setEnabled(True)
                self.stop_ai_btn.setEnabled(False)
                self.load_project(self.project_id)

        run_async(lambda: self.api.get(f"/api/editor/agent/{self.project_id}"), ok, lambda _e: self.agent_poll_timer.stop())

    def _render_agent_run(self, run: dict[str, Any]):
        self.ai_prog_bar.setValue(int(run.get("progress") or 0))
        steps = run.get("steps") or []
        if steps:
            self.ai_steps_box.setPlainText("\n".join(f"• {s}" for s in steps))

    def _render_chat(self):
        while self.chat_lay.count() > 1:
            it = self.chat_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        msgs = (self.project or {}).get("chat") or []
        for m in msgs:
            role = m.get("role", "assistant")
            bubble = QFrame()
            bg = "#1D283A" if role == "user" else ("#161B26" if role == "assistant" else "#1E1A10")
            bd = "#2E4366" if role == "user" else ("#293246" if role == "assistant" else "#6B5516")
            bubble.setStyleSheet(f"QFrame {{ background: {bg}; border: 1px solid {bd}; border-radius: 8px; }}")
            bl = QVBoxLayout(bubble)
            bl.setContentsMargins(8, 6, 8, 6)
            bl.setSpacing(4)

            txt = QLabel(str(m.get("text") or ""))
            txt.setWordWrap(True)
            txt.setStyleSheet("color: #F1F5F9; font-size: 12px; border: none; background: transparent;")
            bl.addWidget(txt)

            # Clickable timestamp highlight chips (like OC Video Editor image.png!)
            hls = m.get("highlights") or []
            if hls:
                for h in hls:
                    tc = float(h.get("timecode") or 0.0)
                    h_row = QHBoxLayout()
                    pill = QPushButton(format_short_time(tc))
                    pill.setStyleSheet("background: #1E3A8A; color: #93C5FD; border-radius: 4px; padding: 2px 6px; font-family: Consolas; font-size: 11px;")
                    pill.clicked.connect(lambda _=False, t=tc: self.seek(t))
                    lbl = QLabel(str(h.get("label") or ""))
                    lbl.setWordWrap(True)
                    lbl.setStyleSheet("color: #CBD5E1; font-size: 11px; border: none; background: transparent;")
                    h_row.addWidget(pill)
                    h_row.addWidget(lbl, 1)
                    bl.addLayout(h_row)

            # Inline Approve / Discard buttons on assistant draft messages
            did = str(m.get("draft_id") or "")
            if role == "assistant" and did:
                draft = next((d for d in ((self.project or {}).get("drafts") or []) if d.get("draft_id") == did), None)
                if draft and draft.get("status") in ("pending", "conflict"):
                    act_row = QHBoxLayout()
                    act_row.addWidget(button("✓ Duyệt bản này", primary=True, slot=lambda _=False, d_id=did: self.approve_draft(d_id)))
                    act_row.addWidget(button("Xem nháp", slot=lambda _=False, d_id=did: self.select_draft(d_id)))
                    act_row.addWidget(button("Bỏ nháp", slot=lambda _=False, d_id=did: self.discard_draft(d_id)))
                    bl.addLayout(act_row)

            self.chat_lay.insertWidget(self.chat_lay.count() - 1, bubble)

    def _on_draft_switched(self, _idx: int):
        did = self.draft_combo.currentData() or ""
        if self.project and did != (self.project.get("active_draft_id") or ""):
            self.select_draft(did)

    def select_draft(self, draft_id: str):
        if not self.project_id:
            return
        run_async(
            lambda: self.api.post("/api/editor/draft-select", {"project_id": self.project_id, "draft_id": draft_id}),
            lambda r: self._apply_project(r.get("project") or {}),
            lambda e: self.toast(str(e), True),
        )

    def approve_active_draft(self):
        did = str((self.project or {}).get("active_draft_id") or "")
        if did:
            self.approve_draft(did)

    def approve_draft(self, draft_id: str, force: bool = False):
        if not self.project_id:
            return

        def ok(r):
            if r.get("conflict"):
                ans = QMessageBox.warning(
                    self,
                    "Xung đột phiên bản bản nháp",
                    str(r.get("error") or "Timeline chính đã thay đổi từ lúc AI bắt đầu dựng.") + "\n\nBạn có muốn VẪN ÁP DỤNG bản nháp (ghi đè thay đổi trên timeline chính)?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if ans == QMessageBox.Yes:
                    self.approve_draft(draft_id, force=True)
                elif r.get("project"):
                    self._apply_project(r["project"])
                return
            if r.get("project"):
                self._apply_project(r["project"])
            self.toast("Đã duyệt và áp dụng bản nháp vào timeline chính!")

        run_async(
            lambda: self.api.post("/api/editor/draft-approve", {"project_id": self.project_id, "draft_id": draft_id, "force": force}),
            ok,
            lambda e: self.toast(str(e), True),
        )

    def discard_active_draft(self):
        did = str((self.project or {}).get("active_draft_id") or "")
        if did:
            self.discard_draft(did)

    def discard_draft(self, draft_id: str):
        if not self.project_id:
            return
        run_async(
            lambda: self.api.post("/api/editor/draft-discard", {"project_id": self.project_id, "draft_id": draft_id}),
            lambda r: (self._apply_project(r.get("project") or {}), self.toast("Đã bỏ bản nháp, quay lại timeline chính.")),
            lambda e: self.toast(str(e), True),
        )

    # ------------------------------------------------------------------ Timecode Notes
    def quick_add_note_dialog(self):
        tc_txt = format_short_time(self.playhead)
        txt, ok = QInputDialog.getText(self, f"Ghi chú tại {tc_txt}", f"Nội dung ghi chú tại mốc {tc_txt}:")
        if ok and txt.strip():
            self._submit_note(self.playhead, txt.strip())

    def add_note_from_input(self):
        txt = self.note_input.text().strip()
        if not txt:
            return
        self.note_input.clear()
        self._submit_note(self.playhead, txt)

    def _submit_note(self, tc: float, text: str):
        if not self.project_id:
            return
        did = str((self.project or {}).get("active_draft_id") or "")
        run_async(
            lambda: self.api.post("/api/editor/note-add", {"project_id": self.project_id, "timecode": round(tc, 3), "text": text, "draft_id": did}),
            lambda r: (self._apply_project(r.get("project") or {}), self.toast(f"Đã thêm ghi chú tại {format_short_time(tc)}.")),
            lambda e: self.toast(str(e), True),
        )

    def _on_note_clicked(self, note: dict[str, Any]):
        self.ai_tabs.setCurrentIndex(1)
        self.toast(f"Ghi chú · {format_short_time(float(note.get('timecode') or 0.0))}: {note.get('text', '')}")

    def _render_notes(self):
        while self.notes_lay.count() > 1:
            it = self.notes_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        notes = sorted((self.project or {}).get("notes") or [], key=lambda n: float(n.get("timecode") or 0.0))
        for n in notes:
            card = QFrame()
            card.setStyleSheet("QFrame { background: #1E1A0F; border: 1px solid #6B5516; border-radius: 6px; }")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(8, 6, 8, 6)
            cl.setSpacing(4)
            top = QHBoxLayout()
            tc = float(n.get("timecode") or 0.0)
            jump = QPushButton(f"📝 {format_short_time(tc)}")
            jump.setStyleSheet("background: #854D0E; color: #FEF08A; border-radius: 4px; padding: 2px 6px; font-size: 11px;")
            jump.clicked.connect(lambda _=False, t=tc: self.seek(t))
            top.addWidget(jump)
            top.addStretch(1)
            chk = QCheckBox("Xong")
            chk.setChecked(bool(n.get("resolved")))
            chk.toggled.connect(lambda v, nid=n["note_id"]: run_async(
                lambda: self.api.post("/api/editor/note-toggle", {"project_id": self.project_id, "note_id": nid, "resolved": v}),
                lambda r: self._apply_project(r.get("project") or {}),
                lambda e: self.toast(str(e), True),
            ))
            top.addWidget(chk)
            del_b = QPushButton("✕")
            del_b.setFixedSize(22, 22)
            del_b.clicked.connect(lambda _=False, nid=n["note_id"]: run_async(
                lambda: self.api.post("/api/editor/note-delete", {"project_id": self.project_id, "note_id": nid}),
                lambda r: self._apply_project(r.get("project") or {}),
                lambda e: self.toast(str(e), True),
            ))
            top.addWidget(del_b)
            cl.addLayout(top)
            lbl = QLabel(str(n.get("text") or ""))
            lbl.setWordWrap(True)
            lbl.setStyleSheet("color: #FEF3C7; font-size: 11px; border: none; background: transparent;")
            cl.addWidget(lbl)
            self.notes_lay.insertWidget(self.notes_lay.count() - 1, card)

    # ------------------------------------------------------------------ MP4 Export
    def export_video_dialog(self):
        if not self.project_id or not self.project:
            return
        default_name = f"{(self.project.get('name') or 'video').replace(' ', '_')}.mp4"
        out_path, _ = QFileDialog.getSaveFileName(self, "Xuất video MP4", default_name, "MP4 Video (*.mp4)")
        if not out_path:
            return
        did = str(self.project.get("active_draft_id") or "")
        self.export_bar_wrap.show()
        self.export_bar.setValue(0)
        self.export_lbl.setText("Đang khởi tạo FFmpeg…")
        self.export_btn.setEnabled(False)

        def started(job):
            self._export_job_id = str(job.get("job_id") or "")
            if not self.export_poll_timer.isActive():
                self.export_poll_timer.start()

        def fail(e):
            self.export_btn.setEnabled(True)
            self.export_bar_wrap.hide()
            self.toast(str(e), True)

        run_async(
            lambda: self.api.post("/api/editor/export", {
                "project_id": self.project_id,
                "output_path": out_path,
                "draft_id": did,
                "resolution": "720p",
            }),
            started,
            fail,
        )

    def cancel_export(self):
        if self._export_job_id:
            run_async(lambda: self.api.post("/api/editor/export-cancel", {"job_id": self._export_job_id}), lambda _r: None, lambda _e: None)

    def _poll_export_job(self):
        if not self._export_job_id:
            self.export_poll_timer.stop()
            return

        def ok(job):
            self.export_bar.setValue(int(job.get("progress") or 0))
            self.export_lbl.setText(str(job.get("message") or ""))
            st = job.get("status")
            if st != "running":
                self.export_poll_timer.stop()
                self.export_btn.setEnabled(True)
                if st == "completed":
                    res = job.get("result") or {}
                    ver = res.get("verification") or {}
                    self.toast(
                        f"Xuất MP4 thành công ({res.get('width')}x{res.get('height')}, {res.get('duration', 0):.2f}s, "
                        f"kiểm chứng: {'ĐẠT' if ver.get('passed') else 'Cảnh báo'}) → {res.get('path')}"
                    )
                else:
                    self.toast(f"Xuất video thất bại: {job.get('error') or st}", True)

        run_async(lambda: self.api.get(f"/api/editor/export/{self._export_job_id}"), ok, lambda _e: self.export_poll_timer.stop())
