"""HanaMedia AI Video Studio V3.0 — Native PySide6 + Qt Quick/QML Professional Video Editor.

Architecture:
- Design System: Centralized `STUDIO_TOKENS`, High-DPI `studio_icons` (Lucide SVG, zero emojis),
  and 17 shared `Studio*` components with 120–200 ms micro-interactions.
- Docking & 5 Workspace Presets: Embedded `StudioDockHost` (`QMainWindow` + `StudioDockWidget`)
  managed by `WorkspaceManager` (`Preset A..E` + custom Save/Restore/Reset/Rename/Import/Export).
- Timeline Engine: `StudioTimelineView` (`QQuickWidget` + `StudioTimeline.qml` + `TimelineController`
  `QAbstractListModel`, with viewport culling, async thumbnails, real waveforms, trim, split,
  ripple delete, track lock/mute/visibility, keyframe diamonds, and `QPainter` fallback).
- Video Preview: Native in-process `QMediaPlayer` + `QAudioOutput` + `QVideoSink` + `StudioPreviewCanvas`
  with Stop, Prev/Next Frame, Speed, Fit/Zoom, Safe Area guides, Preview Quality, and Fullscreen.
- Conversational AI Agent: Unified command engine shared with UI, supporting Claude Code, Codex,
  and Gemini CLI, dedicated Video/Voiceover/Music folder pickers, Editing Plan & Task Execution view,
  Retry/Cancel, and Conflict-checked Draft Review.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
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
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..api import run_async
from ..base import Page
from ..settings_store import prefs
from ..studio.components import (
    StudioButton,
    StudioCheckbox,
    StudioComboBox,
    StudioContextMenu,
    StudioDialog,
    StudioIconButton,
    StudioInput,
    StudioProgressBar,
    StudioSlider,
    StudioSwitch,
    StudioTabs,
    StudioToast,
    attach_studio_tooltip,
)
from ..studio.icon_manager import studio_icons
from ..studio.tokens import STUDIO_TOKENS, build_studio_qss
from ..studio.workspace_manager import BUILTIN_PRESETS, PresetSpec, StudioDockHost, WorkspaceManager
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

    def eventFilter(self, obj, event) -> bool:
        try:
            if event.type() == QEvent.Type.KeyPress and self.page.isVisible():
                fw = QApplication.focusWidget()
                target_w = obj if isinstance(obj, QWidget) else None
                if _is_text_input_widget(fw) or _is_text_input_widget(target_w):
                    return False
                if self.page.handle_shortcut_key(event):
                    return True
        except RuntimeError:
            return False
        return False


class _ChatComposerEdit(QPlainTextEdit):
    """Chat input that sends on Enter and inserts newline on Shift+Enter."""

    sendRequested = Signal()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.sendRequested.emit()
            return
        super().keyPressEvent(event)


class EditorPage(Page):
    key = "editor"
    title = "AI Video Studio"

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("editorRoot")
        down_arrow, up_arrow = studio_icons.qss_arrow_files()
        self.setStyleSheet(build_studio_qss(STUDIO_TOKENS, down_arrow_path=down_arrow, up_arrow_path=up_arrow))

        self.project_id: str = ""
        self.project: dict[str, Any] | None = None
        self.capabilities: dict[str, Any] = {}
        self.selected_clip_ids: list[str] = []
        self.clipboard_clips: list[dict[str, Any]] = []
        self.chat_attachments: list[str] = []
        self._last_chat_request: dict[str, Any] | None = None

        self.playhead: float = 0.0
        self.playback_rate: float = 1.0
        self.playing: bool = False
        self.preview_max_height: int = 420
        self._last_tick: float = 0.0
        self._preview_busy: bool = False
        self._active_media_clip_id: str = ""
        self._active_media_src: str = ""
        self._export_job_id: str = ""
        self._online_results: list[dict[str, Any]] = []
        self._inspector_guard: bool = False
        self._syncing_visibility: bool = False
        self._fullscreen_dialog: StudioDialog | None = None
        self._fullscreen_canvas: PreviewCanvasWidget | None = None

        self._media_player = None
        self._audio_output = None
        self._video_sink = None
        self._init_audio_player()

        # Timers (cleanly stopped on hide)
        self.play_timer = QTimer(self, interval=33, timeout=self._on_play_tick)
        self.agent_poll_timer = QTimer(self, interval=1200, timeout=self._poll_agent_run)
        self.export_poll_timer = QTimer(self, interval=900, timeout=self._poll_export_job)
        self._resize_debounce = QTimer(self, singleShot=True, interval=130, timeout=self._on_debounced_resize)
        self._last_compact_mode: bool | None = None

        self._build_ui()
        self.studio_toast = StudioToast(self)

        # Initialize Workspace Preset (supports env override `HANAMEDIA_STUDIO_PRESET` for testing/screenshots)
        env_preset = os.environ.get("HANAMEDIA_STUDIO_PRESET", "").strip()
        init_ws = env_preset if env_preset in BUILTIN_PRESETS else self.workspace_manager.active_id
        self.workspace_manager.select_workspace(init_ws)
        self._refresh_workspace_combo()
        self._restore_layout_prefs()

        self._shortcut_filter = _ShortcutFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self._shortcut_filter)

    # ------------------------------------------------------------------ Native Multimedia Pipeline
    def _init_audio_player(self) -> None:
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink

            self._audio_output = QAudioOutput(self)
            self._audio_output.setVolume(0.8)
            self._media_player = QMediaPlayer(self)
            self._media_player.setAudioOutput(self._audio_output)
            self._video_sink = QVideoSink(self)
            self._media_player.setVideoSink(self._video_sink)
            self._video_sink.videoFrameChanged.connect(self._on_video_frame)
        except Exception:
            self._media_player = None
            self._audio_output = None
            self._video_sink = None

    def _on_video_frame(self, frame) -> None:
        try:
            if frame is not None and frame.isValid():
                img: QImage = frame.toImage()
                if not img.isNull():
                    self.preview_canvas.set_frame_image(img)
                    if self._fullscreen_canvas is not None and self._fullscreen_canvas.isVisible():
                        self._fullscreen_canvas.set_frame_image(img)
        except Exception:
            pass

    def _notify(self, msg: str, error: bool = False) -> None:
        self.toast(msg, error)
        if hasattr(self, "studio_toast") and self.isVisible():
            self.studio_toast.notify(msg, kind="error" if error else "success")

    def _set_save_status(self, state: str) -> None:
        if state == "saving":
            self.save_status_lbl.setText("Đang lưu…")
            self.save_status_lbl.setStyleSheet(
                f"color: {STUDIO_TOKENS.warning}; background: {STUDIO_TOKENS.warning_soft}; "
                f"border: 1px solid {STUDIO_TOKENS.warning}; border-radius: 10px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
            )
        elif state == "error":
            self.save_status_lbl.setText("Lỗi lưu")
            self.save_status_lbl.setStyleSheet(
                f"color: {STUDIO_TOKENS.error}; background: {STUDIO_TOKENS.error_soft}; "
                f"border: 1px solid {STUDIO_TOKENS.error}; border-radius: 10px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
            )
        else:
            self.save_status_lbl.setText("Đã lưu")
            self.save_status_lbl.setStyleSheet(
                f"color: {STUDIO_TOKENS.success}; background: {STUDIO_TOKENS.success_soft}; "
                f"border: 1px solid {STUDIO_TOKENS.success}; border-radius: 10px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
            )

    # ------------------------------------------------------------------ UI Construction
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 6)
        root.setSpacing(6)

        # Optional HanaMedia Signature Triad Bar (shown on Preset E — HanaMedia Signature)
        self.signature_bar = QFrame()
        self.signature_bar.setObjectName("studioSignatureBar")
        self.signature_bar.hide()
        root.addWidget(self.signature_bar)

        # 1. STUDIO HEADER BAR (Section 6 Mandatory Specification)
        header = QFrame()
        header.setObjectName("studioHeaderBar")
        tb = QHBoxLayout(header)
        tb.setContentsMargins(10, 5, 10, 5)
        tb.setSpacing(6)

        brand_ic = QLabel()
        brand_ic.setPixmap(studio_icons.pixmap("film", STUDIO_TOKENS.primary, 18))
        tb.addWidget(brand_ic)

        self.studio_title_lbl = QLabel("HanaMedia AI Video Studio")
        self.studio_title_lbl.setStyleSheet(
            f"color: {STUDIO_TOKENS.text_primary}; font-size: {STUDIO_TOKENS.fs_md}px; font-weight: 700;"
        )
        tb.addWidget(self.studio_title_lbl)

        self.proj_combo = StudioComboBox(tooltip="Chọn dự án dựng video")
        self.proj_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.proj_combo.setMinimumContentsLength(10)
        self.proj_combo.setMinimumWidth(145)
        self.proj_combo.setMaximumWidth(220)
        self.proj_combo.currentIndexChanged.connect(self._on_project_selected)
        tb.addWidget(self.proj_combo)

        self.new_proj_btn = StudioButton("Dự án mới", icon_name="plus", compact=True, tooltip="Tạo dự án dựng video mới", slot=self.create_new_project)
        tb.addWidget(self.new_proj_btn)

        self.save_status_lbl = QLabel("Đã lưu")
        tb.addWidget(self.save_status_lbl)
        self._set_save_status("saved")

        self.header_undo_btn = StudioIconButton("undo-2", tooltip="Hoàn tác (Ctrl+Z)", size=28, slot=self.undo)
        self.header_redo_btn = StudioIconButton("redo-2", tooltip="Làm lại (Ctrl+Shift+Z)", size=28, slot=self.redo)
        tb.addWidget(self.header_undo_btn)
        tb.addWidget(self.header_redo_btn)

        # Compact Draft Review Banner
        self.draft_banner = QFrame()
        self.draft_banner.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.draft_banner.setStyleSheet(
            f"QFrame {{ background: {STUDIO_TOKENS.bg}; border: 1px solid {STUDIO_TOKENS.border}; border-radius: {STUDIO_TOKENS.r_sm}px; }}"
        )
        dbl = QHBoxLayout(self.draft_banner)
        dbl.setContentsMargins(8, 2, 6, 2)
        dbl.setSpacing(6)

        self.draft_status_lbl = QLabel("Bản chính")
        self.draft_status_lbl.setStyleSheet(f"color: {STUDIO_TOKENS.success}; font-size: 11px; font-weight: 700; border: none;")
        dbl.addWidget(self.draft_status_lbl)

        self.draft_hint_lbl = QLabel("")
        self.draft_hint_lbl.hide()

        self.draft_combo = StudioComboBox(tooltip="Chuyển giữa Bản chính và các Bản nháp AI")
        self.draft_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.draft_combo.setMinimumContentsLength(10)
        self.draft_combo.setMinimumWidth(120)
        self.draft_combo.setMaximumWidth(210)
        self.draft_combo.currentIndexChanged.connect(self._on_draft_switched)
        dbl.addWidget(self.draft_combo)

        self.approve_draft_btn = StudioButton("Phê duyệt", icon_name="check", variant="success", compact=True, tooltip="Phê duyệt và áp dụng bản nháp AI vào timeline chính", slot=self.approve_active_draft)
        self.approve_draft_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.approve_draft_btn.setObjectName("edApprove")
        self.approve_draft_btn.hide()
        dbl.addWidget(self.approve_draft_btn)

        self.discard_draft_btn = StudioIconButton("x", tooltip="Bỏ bản nháp hiện tại", size=24, icon_size=13, slot=self.discard_active_draft)
        self.discard_draft_btn.hide()
        dbl.addWidget(self.discard_draft_btn)
        tb.addWidget(self.draft_banner, 0)
        tb.addStretch(1)

        # WORKSPACE SELECTOR & WORKSPACE MANAGER MENU (Section 5 Mandatory)
        ws_lbl = QLabel()
        ws_lbl.setPixmap(studio_icons.pixmap("layout-template", STUDIO_TOKENS.primary_hover, 15))
        tb.addWidget(ws_lbl)

        self.workspace_combo = StudioComboBox(tooltip="Chọn Workspace Preset (A–E) hoặc bố cục đã lưu")
        self.workspace_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.workspace_combo.setMinimumContentsLength(12)
        self.workspace_combo.setMinimumWidth(175)
        self.workspace_combo.setMaximumWidth(250)
        self.workspace_combo.currentIndexChanged.connect(self._on_workspace_selected)
        tb.addWidget(self.workspace_combo)

        self.workspace_menu_btn = StudioIconButton(
            "sliders-horizontal",
            tooltip="Quản lý Workspace (Lưu, Khôi phục, Reset, Đổi tên, Nhập/Xuất JSON)",
            size=28,
            slot=self._open_workspace_menu,
        )
        tb.addWidget(self.workspace_menu_btn)

        # Panel Visibility Toggles (persisted + backward compatible)
        self.toggle_ai_btn = StudioIconButton("bot", tooltip="Ẩn / Hiện bảng AI Agent", size=28, checkable=True)
        self.toggle_lib_btn = StudioIconButton("folder-open", tooltip="Ẩn / Hiện Thư viện Media", size=28, checkable=True)
        self.toggle_insp_btn = StudioIconButton("sliders-horizontal", tooltip="Ẩn / Hiện Inspector thuộc tính", size=28, checkable=True)
        self.toggle_tb_btn = StudioIconButton("panel-bottom", tooltip="Ẩn / Hiện Thanh công cụ Timeline", size=28, checkable=True)
        for btn, key in (
            (self.toggle_ai_btn, "ai"),
            (self.toggle_lib_btn, "library"),
            (self.toggle_insp_btn, "inspector"),
            (self.toggle_tb_btn, "toolbar"),
        ):
            btn.setChecked(True)
            btn.toggled.connect(lambda checked, k=key: self.set_panel_visible(k, checked))
            tb.addWidget(btn)

        self.export_btn = StudioButton("Xuất video", icon_name="download", variant="primary", compact=True, tooltip="Kết xuất timeline ra tệp MP4 bằng FFmpeg", slot=self.export_video_dialog)
        self.export_btn.setObjectName("edPrimary")
        tb.addWidget(self.export_btn)
        root.addWidget(header)

        # 2. MAIN WORKSPACE AREA: Left Activity Sidebar + Embedded Docking Host
        workspace_row = QHBoxLayout()
        workspace_row.setContentsMargins(0, 0, 0, 0)
        workspace_row.setSpacing(6)

        self.activity_rail = self._build_activity_rail()
        workspace_row.addWidget(self.activity_rail)

        # Build Core Functional Panels (Single shared instances across all 5 presets!)
        self.preview_panel = self._build_preview_panel()
        self.ai_panel = self._build_ai_panel()
        self.library_panel = self._build_library_panel()
        self.inspector_panel = self._build_inspector_panel()
        self.notes_panel = self._build_notes_and_settings_panel()
        self.timeline_panel = self._build_timeline_panel()

        # Register panels as dockable StudioDockWidgets inside StudioDockHost
        self.dock_host = StudioDockHost(self.preview_panel, self)
        self.ai_dock = self.dock_host.register_dock("ai", "AI Agent Studio", self.ai_panel, icon_name="bot")
        self.media_dock = self.dock_host.register_dock("media", "Thư viện Media", self.library_panel, icon_name="folder-open")
        self.inspector_dock = self.dock_host.register_dock("inspector", "Inspector & Keyframes", self.inspector_panel, icon_name="sliders-horizontal")
        self.notes_dock = self.dock_host.register_dock("notes", "Ghi chú & Cài đặt", self.notes_panel, icon_name="bookmark")
        self.timeline_dock = self.dock_host.register_dock("timeline", "Multi-track Timeline", self.timeline_panel, icon_name="layers", closable=False)

        for dk, key in (("ai", "ai"), ("media", "library"), ("inspector", "inspector")):
            self.dock_host.docks[dk].visibilityToggled.connect(
                lambda _dk, vis, k=key: self._on_dock_visibility_changed(k, vis)
            )

        self.workspace_manager = WorkspaceManager(
            self.dock_host,
            prefs_store=prefs,
            on_preset_applied=self._on_preset_applied,
        )

        workspace_row.addWidget(self.dock_host, 1)
        root.addLayout(workspace_row, 1)

        # 3. CINEMATIC STUDIO PAGE BAR (Shown in Preset C — DaVinci Resolve-inspired)
        self.resolve_bar = self._build_resolve_page_bar()
        self.resolve_bar.hide()
        root.addWidget(self.resolve_bar)

        # 4. EXPORT PROGRESS FOOTER
        self.export_bar_wrap = QFrame()
        self.export_bar_wrap.setStyleSheet(
            f"QFrame {{ background: {STUDIO_TOKENS.panel}; border: 1px solid {STUDIO_TOKENS.primary_border}; border-radius: {STUDIO_TOKENS.r_sm}px; }}"
        )
        ebl = QHBoxLayout(self.export_bar_wrap)
        ebl.setContentsMargins(10, 4, 10, 4)
        ebl.setSpacing(8)
        self.export_lbl = QLabel("Đang xuất MP4…")
        self.export_bar = StudioProgressBar(variant="primary")
        self.export_cancel_btn = StudioButton("Hủy xuất", icon_name="x", variant="danger", compact=True, slot=self.cancel_export)
        ebl.addWidget(self.export_lbl, 1)
        ebl.addWidget(self.export_bar, 1)
        ebl.addWidget(self.export_cancel_btn)
        self.export_bar_wrap.hide()
        root.addWidget(self.export_bar_wrap)

    def _build_activity_rail(self) -> QFrame:
        rail = QFrame()
        rail.setObjectName("studioActivityRail")
        rail.setFixedWidth(40)
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(4, 8, 4, 8)
        lay.setSpacing(6)

        self._rail_btns: dict[str, StudioIconButton] = {}
        items = [
            ("ai", "bot", "Mở / Đưa lên trước bảng AI Agent", lambda: self._focus_dock("ai", rail_key="ai")),
            ("media", "folder-open", "Mở / Đưa lên trước Thư viện Media", lambda: self._focus_dock("media", rail_key="media")),
            ("notes", "bookmark", "Mở Ghi chú theo Timecode", lambda: (self._focus_dock("notes", rail_key="notes"), self.notes_tabs.setCurrentIndex(0))),
            ("settings", "settings", "Mở Cài đặt dự án (Tỷ lệ, FPS, Chất lượng xem trước)", lambda: (self._focus_dock("notes", rail_key="settings"), self.notes_tabs.setCurrentIndex(1))),
            ("inspector", "sliders-horizontal", "Mở Inspector & Keyframe", lambda: self._focus_dock("inspector", rail_key="inspector")),
        ]
        for r_key, ic_name, tip, slot in items:
            b = StudioIconButton(ic_name, tooltip=tip, size=30, icon_size=16, checkable=True, slot=slot)
            if r_key == "media":
                b.setChecked(True)
            self._rail_btns[r_key] = b
            lay.addWidget(b)

        lay.addStretch(1)
        lay.addWidget(
            StudioIconButton(
                "rotate-ccw",
                tooltip="Reset Workspace hiện tại về bố cục chuẩn (Preset E — HanaMedia Signature)",
                size=30,
                icon_size=15,
                slot=self._reset_current_workspace,
            )
        )
        return rail

    def _build_resolve_page_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("studioResolveBar")
        bar.setFixedHeight(34)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(12, 3, 12, 3)
        lay.setSpacing(8)
        lay.addStretch(1)

        self._resolve_btns: dict[str, StudioButton] = {}
        pages = [
            ("media", "Media", "folder-open"),
            ("cut", "Cut", "scissors"),
            ("edit", "Edit", "layers"),
            ("color", "Color & FX", "palette"),
            ("audio", "Audio", "audio-waveform"),
            ("ai", "AI Agent", "bot"),
            ("deliver", "Deliver", "download"),
        ]
        for key, title, ic in pages:
            b = StudioButton(title, icon_name=ic, variant="ghost", compact=True, checkable=True, slot=lambda _=False, k=key: self._switch_resolve_mode(k))
            if key == "edit":
                b.setChecked(True)
            self._resolve_btns[key] = b
            lay.addWidget(b)
        lay.addStretch(1)
        return bar

    def _switch_resolve_mode(self, mode: str) -> None:
        for k, b in self._resolve_btns.items():
            b.blockSignals(True)
            b.setChecked(k == mode)
            b.blockSignals(False)
        if mode == "media":
            self._focus_dock("media")
            self.lib_tabs.setCurrentIndex(0)
        elif mode == "cut":
            self.timeline_canvas.set_track_height(36)
            self.timeline_canvas.fit_to_width()
        elif mode == "edit":
            self.timeline_canvas.set_track_height(44)
            self._focus_dock("inspector")
        elif mode == "color":
            self._focus_dock("media")
            self.lib_tabs.setCurrentIndex(3)
            self._focus_dock("inspector")
        elif mode == "audio":
            self._focus_dock("media")
            self.lib_tabs.setCurrentIndex(1)
        elif mode == "ai":
            self._focus_dock("ai")
        elif mode == "deliver":
            self.export_video_dialog()

    # ------------------------------------------------------------------ 1. Conversational AI Agent Panel (Section 9)
    def _build_ai_panel(self) -> QFrame:
        panel = QFrame()
        panel.setMinimumWidth(260)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # CLI Readiness Status + Live Project/Media Context Strip
        self.agent_status_lbl = QLabel("Đang kiểm tra trạng thái AI CLI…")
        self.agent_status_lbl.setWordWrap(True)
        self.agent_status_lbl.setStyleSheet(
            f"color: {STUDIO_TOKENS.text_secondary}; font-size: 11px; padding: 5px 8px; "
            f"background: {STUDIO_TOKENS.surface}; border: 1px solid {STUDIO_TOKENS.border}; border-radius: {STUDIO_TOKENS.r_sm}px;"
        )
        lay.addWidget(self.agent_status_lbl)

        self.ai_context_lbl = QLabel("Ngữ cảnh: 16:9 · 0 clip · 0 tài nguyên · 00:00.0")
        self.ai_context_lbl.setStyleSheet(f"color: {STUDIO_TOKENS.text_secondary}; font-size: 11px;")
        lay.addWidget(self.ai_context_lbl)

        # Dedicated Video / Voiceover / Music Folder Pickers (Section 9 Mandatory)
        folder_bar = QHBoxLayout()
        folder_bar.setSpacing(4)
        self.pick_vid_dir_btn = StudioButton("Video", icon_name="video", compact=True, tooltip="Chọn thư mục chứa video/ảnh nguồn có sẵn", slot=lambda: self.import_role_folder_dialog("video"))
        self.pick_voice_dir_btn = StudioButton("Thoại", icon_name="mic", compact=True, tooltip="Chọn thư mục chứa file lời thoại có sẵn (không bắt buộc TTS)", slot=lambda: self.import_role_folder_dialog("voiceover"))
        self.pick_music_dir_btn = StudioButton("Nhạc", icon_name="music", compact=True, tooltip="Chọn thư mục chứa nhạc nền có sẵn", slot=lambda: self.import_role_folder_dialog("music"))
        folder_bar.addWidget(self.pick_vid_dir_btn)
        folder_bar.addWidget(self.pick_voice_dir_btn)
        folder_bar.addWidget(self.pick_music_dir_btn)
        lay.addLayout(folder_bar)

        # Tabs: Trò chuyện | Kế hoạch & Tác vụ
        self.ai_tabs = StudioTabs()

        # Tab 1: Conversational Chat
        chat_tab = QWidget()
        cl = QVBoxLayout(chat_tab)
        cl.setContentsMargins(0, 6, 0, 0)
        cl.setSpacing(6)

        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_host = QWidget()
        self.chat_lay = QVBoxLayout(self.chat_host)
        self.chat_lay.setContentsMargins(2, 2, 4, 2)
        self.chat_lay.setSpacing(8)
        self.chat_lay.addStretch(1)
        self.chat_scroll.setWidget(self.chat_host)
        cl.addWidget(self.chat_scroll, 1)

        # Composer Card
        composer = QFrame()
        composer.setStyleSheet(
            f"QFrame {{ background: {STUDIO_TOKENS.surface}; border: 1px solid {STUDIO_TOKENS.border_strong}; border-radius: {STUDIO_TOKENS.r_lg}px; }}"
        )
        cpl = QVBoxLayout(composer)
        cpl.setContentsMargins(8, 6, 8, 6)
        cpl.setSpacing(5)

        self.attach_strip = QWidget()
        self.attach_lay = QHBoxLayout(self.attach_strip)
        self.attach_lay.setContentsMargins(0, 0, 0, 0)
        self.attach_lay.setSpacing(4)
        self.attach_lay.addStretch(1)
        self.attach_strip.hide()
        cpl.addWidget(self.attach_strip)

        self.chat_input = _ChatComposerEdit()
        self.chat_input.setPlaceholderText("Giao việc cho AI dựng bản nháp… (Enter để gửi, Shift+Enter xuống dòng)")
        self.chat_input.setFixedHeight(56)
        self.chat_input.setStyleSheet(
            f"QPlainTextEdit {{ background: transparent; border: none; color: {STUDIO_TOKENS.text_primary}; font-size: 12px; padding: 2px; }}"
        )
        self.chat_input.sendRequested.connect(self.send_ai_chat)
        cpl.addWidget(self.chat_input)

        c_row = QHBoxLayout()
        c_row.setSpacing(4)

        self.attach_btn = StudioIconButton(
            "paperclip",
            tooltip="Đính kèm tệp (video, ảnh, âm thanh, kịch bản .txt/.md/.srt/.json)",
            size=26,
            icon_size=14,
            slot=self.pick_chat_attachments,
        )
        c_row.addWidget(self.attach_btn)

        self.insert_tc_btn = StudioIconButton(
            "clock",
            tooltip="Chèn mốc thời gian playhead hiện tại vào tin nhắn",
            size=26,
            icon_size=14,
            slot=self.insert_playhead_into_chat,
        )
        c_row.addWidget(self.insert_tc_btn)

        self.agent_combo = StudioComboBox(tooltip="Chọn AI CLI Agent")
        self.agent_combo.addItem("Claude Code", "claude")
        self.agent_combo.addItem("Codex", "codex")
        self.agent_combo.addItem("Gemini CLI", "gemini")
        self.agent_combo.setMinimumWidth(88)
        self.agent_combo.currentIndexChanged.connect(self._on_agent_changed)
        c_row.addWidget(self.agent_combo)

        self.model_combo = StudioComboBox(tooltip="Chọn hoặc nhập model AI dùng cho lượt chat này")
        self.model_combo.setEditable(True)
        self.model_combo.setMinimumWidth(88)
        self.model_combo.addItem("Mặc định", "")
        c_row.addWidget(self.model_combo, 1)

        self.retry_ai_btn = StudioIconButton(
            "refresh-cw",
            tooltip="Thử chạy lại yêu cầu AI gần nhất",
            size=26,
            icon_size=13,
            slot=self.retry_last_ai_chat,
        )
        self.retry_ai_btn.setEnabled(False)
        c_row.addWidget(self.retry_ai_btn)

        self.stop_ai_btn = StudioIconButton(
            "square",
            tooltip="Dừng lượt AI đang chạy",
            size=26,
            icon_size=13,
            color=STUDIO_TOKENS.error,
            slot=self.stop_ai_chat,
        )
        self.stop_ai_btn.hide()
        c_row.addWidget(self.stop_ai_btn)

        self.send_ai_btn = StudioIconButton(
            "send",
            tooltip="Gửi yêu cầu dựng bản nháp cho AI",
            size=28,
            icon_size=14,
            color="#FFFFFF",
            slot=self.send_ai_chat,
        )
        self.send_ai_btn.setObjectName("edSendRound")
        c_row.addWidget(self.send_ai_btn)

        cpl.addLayout(c_row)
        cl.addWidget(composer)
        self.ai_tabs.add_studio_tab(chat_tab, "Trò chuyện", "message-square")

        # Tab 2: Editing Plan, Task List & Live Tool Execution
        plan_tab = QWidget()
        pl = QVBoxLayout(plan_tab)
        pl.setContentsMargins(0, 6, 0, 0)
        pl.setSpacing(6)

        self.ai_prog_bar = StudioProgressBar(variant="primary")
        pl.addWidget(self.ai_prog_bar)

        plan_actions = QHBoxLayout()
        plan_actions.setSpacing(4)
        self.plan_apply_btn = StudioButton("Áp dụng nháp", icon_name="check", variant="success", compact=True, slot=self.approve_active_draft)
        self.plan_undo_btn = StudioButton("Hoàn tác AI", icon_name="undo-2", compact=True, slot=self.undo)
        self.plan_cancel_btn = StudioButton("Hủy tác vụ", icon_name="x", variant="danger", compact=True, slot=self.stop_ai_chat)
        plan_actions.addWidget(self.plan_apply_btn)
        plan_actions.addWidget(self.plan_undo_btn)
        plan_actions.addWidget(self.plan_cancel_btn)
        pl.addLayout(plan_actions)

        self.ai_steps_box = QPlainTextEdit()
        self.ai_steps_box.setReadOnly(True)
        self.ai_steps_box.setPlaceholderText("Kế hoạch dựng, danh sách tác vụ và trạng thái thực thi công cụ của AI sẽ hiển thị trực tiếp tại đây…")
        pl.addWidget(self.ai_steps_box, 1)
        self.ai_tabs.add_studio_tab(plan_tab, "Kế hoạch & Tác vụ", "list-checks")

        lay.addWidget(self.ai_tabs, 1)
        return panel

    # ------------------------------------------------------------------ 2. Media Library Panel
    def _build_library_panel(self) -> QFrame:
        panel = QFrame()
        panel.setMinimumWidth(230)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        r1 = QHBoxLayout()
        r1.setSpacing(6)
        self.import_file_btn = StudioButton("Nhập tệp", icon_name="plus", variant="primary", compact=True, tooltip="Nhập tệp video, ảnh, âm thanh vào thư viện", slot=self.import_files_dialog)
        self.import_dir_btn = StudioButton("Thư mục", icon_name="folder-open", compact=True, tooltip="Chọn thư mục chứa tài nguyên", slot=self.import_folder_dialog)
        r1.addWidget(self.import_file_btn)
        r1.addWidget(self.import_dir_btn)
        lay.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(4)
        self.folder_paste = StudioInput("Dán đường dẫn thư mục…", icon_name="folder")
        self.folder_paste.returnPressed.connect(self.import_pasted_folder)
        self.folder_scan_btn = StudioButton("Quét", compact=True, slot=self.import_pasted_folder)
        r2.addWidget(self.folder_paste, 1)
        r2.addWidget(self.folder_scan_btn)
        lay.addLayout(r2)

        self.lib_search = StudioInput("Tìm phương tiện, âm thanh, chữ, hiệu ứng…", icon_name="search", clearable=True)
        self.lib_search.textChanged.connect(lambda _t: self._render_library())
        lay.addWidget(self.lib_search)

        self.lib_tabs = StudioTabs()
        self.media_grid_host, self.media_grid = self._make_grid_scroll()
        self.audio_grid_host, self.audio_grid = self._make_grid_scroll()
        self.text_grid_host, self.text_grid = self._make_grid_scroll()
        self.fx_grid_host, self.fx_grid = self._make_grid_scroll()

        self.lib_tabs.add_studio_tab(self.media_grid_host, "Phương tiện", "video")
        self.lib_tabs.add_studio_tab(self.audio_grid_host, "Âm thanh", "music")
        self.lib_tabs.add_studio_tab(self.text_grid_host, "Văn bản", "type")
        self.lib_tabs.add_studio_tab(self.fx_grid_host, "Hiệu ứng", "sparkles")
        self.lib_tabs.add_studio_tab(self._build_online_tab(), "Trực tuyến", "globe")
        lay.addWidget(self.lib_tabs, 1)
        return panel

    def _make_grid_scroll(self) -> tuple[QScrollArea, QGridLayout]:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        grid = QGridLayout(host)
        grid.setContentsMargins(2, 4, 2, 4)
        grid.setSpacing(6)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        sc.setWidget(host)
        return sc, grid

    def _build_online_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(2, 4, 2, 2)
        lay.setSpacing(6)

        row1 = QHBoxLayout()
        self.online_provider = StudioComboBox()
        self.online_provider.addItem("Wikimedia Commons", "wikimedia")
        self.online_provider.addItem("GitHub (có giấy phép)", "github")
        self.online_kind = StudioComboBox()
        self.online_kind.addItem("Tất cả", "all")
        self.online_kind.addItem("Video", "video")
        self.online_kind.addItem("Ảnh", "image")
        self.online_kind.addItem("Âm thanh", "audio")
        row1.addWidget(self.online_provider, 1)
        row1.addWidget(self.online_kind)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        self.online_query = StudioInput("Từ khóa hoặc URL kho GitHub…", icon_name="search")
        self.online_query.returnPressed.connect(self.search_online)
        row2.addWidget(self.online_query, 1)
        row2.addWidget(StudioButton("Tìm", variant="primary", compact=True, slot=self.search_online))
        lay.addLayout(row2)

        self.online_status = QLabel("Nguồn công khai có giấy phép rõ ràng. Xem thử trước khi nhập.")
        self.online_status.setWordWrap(True)
        self.online_status.setProperty("role", "caption")
        lay.addWidget(self.online_status)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        self.online_host = QWidget()
        self.online_lay = QVBoxLayout(self.online_host)
        self.online_lay.setSpacing(6)
        self.online_lay.addStretch(1)
        sc.setWidget(self.online_host)
        lay.addWidget(sc, 1)
        return w

    # ------------------------------------------------------------------ 3. Upgraded Video Preview Panel (Section 8)
    def _build_preview_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("studioPanel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)

        # Top Monitor HUD bar: Fit/Zoom, Safe Area, Quality, Aspect Ratio, Fullscreen
        hud = QHBoxLayout()
        hud.setSpacing(6)

        self.timecode_lbl = QLabel("00:00:00:00 / 00:00:00:00")
        self.timecode_lbl.setObjectName("studioTimecode")
        hud.addWidget(self.timecode_lbl)

        hud.addStretch(1)

        self.preview_zoom_combo = StudioComboBox(tooltip="Chế độ thu phóng màn hình xem trước")
        for label_txt, val in (("Vừa khung", "fit"), ("50%", "50%"), ("100%", "100%"), ("150%", "150%")):
            self.preview_zoom_combo.addItem(label_txt, val)
        self.preview_zoom_combo.currentIndexChanged.connect(
            lambda _i: self.preview_canvas.set_zoom_mode(str(self.preview_zoom_combo.currentData() or "fit"))
        )
        hud.addWidget(self.preview_zoom_combo)

        self.safe_area_btn = StudioIconButton(
            "scan",
            tooltip="Bật / Tắt khung an toàn phát sóng (Safe Area 90% / 80%)",
            size=26,
            icon_size=14,
            checkable=True,
            slot=lambda: self.preview_canvas.set_safe_area_visible(self.safe_area_btn.isChecked()),
        )
        hud.addWidget(self.safe_area_btn)

        self.preview_quality_combo = StudioComboBox(tooltip="Chất lượng khung xem trước tĩnh")
        self.preview_quality_combo.addItem("Nháp 360p", 270)
        self.preview_quality_combo.addItem("Chuẩn 720p", 420)
        self.preview_quality_combo.addItem("Cao 1080p", 720)
        self.preview_quality_combo.setCurrentIndex(1)
        self.preview_quality_combo.currentIndexChanged.connect(self._on_preview_quality_changed)
        hud.addWidget(self.preview_quality_combo)

        self.aspect_combo = StudioComboBox(tooltip="Tỷ lệ khung hình dự án")
        for ar in ("16:9", "9:16", "1:1"):
            self.aspect_combo.addItem(ar, ar)
        self.aspect_combo.currentIndexChanged.connect(self._on_aspect_changed)
        hud.addWidget(self.aspect_combo)

        self.fullscreen_btn = StudioIconButton(
            "maximize-2",
            tooltip="Xem trước toàn màn hình (F11)",
            size=26,
            icon_size=14,
            slot=self.open_fullscreen_preview,
        )
        hud.addWidget(self.fullscreen_btn)
        lay.addLayout(hud)

        # Video Stage
        self.preview_canvas = PreviewCanvasWidget()
        self.preview_canvas.clipSelected.connect(self._on_canvas_clip_selected)
        self.preview_canvas.textMoved.connect(self._on_preview_text_moved)
        self.preview_canvas.playToggled.connect(self.toggle_play)
        lay.addWidget(self.preview_canvas, 1)

        # Transport Control Bar: Speed | Start / -1f / Play-Pause / Stop / +1f / End | Volume | + Note
        bar = QHBoxLayout()
        bar.setSpacing(5)

        self.speed_btn = StudioButton("1×", variant="ghost", compact=True, tooltip="Đổi tốc độ phát (0.5× / 1× / 1.5× / 2×)", slot=self.cycle_playback_rate)
        bar.addWidget(self.speed_btn)

        bar.addStretch(1)

        bar.addWidget(StudioIconButton("skip-back", tooltip="Về đầu timeline (Home)", size=28, slot=lambda: self.seek(0.0)))
        bar.addWidget(StudioIconButton("step-back", tooltip="Lùi 1 frame (,)", size=28, slot=lambda: self.step_frames(-1)))

        self.play_btn = StudioIconButton("play", tooltip="Phát / Tạm dừng (Space)", size=34, icon_size=16, color="#FFFFFF", slot=self.toggle_play)
        self.play_btn.setObjectName("edPlayCircle")
        bar.addWidget(self.play_btn)

        self.stop_btn = StudioIconButton("square", tooltip="Dừng và đưa về đầu timeline", size=28, icon_size=13, slot=self.stop_and_rewind)
        bar.addWidget(self.stop_btn)

        bar.addWidget(StudioIconButton("step-forward", tooltip="Tiến 1 frame (.)", size=28, slot=lambda: self.step_frames(1)))
        bar.addWidget(StudioIconButton("skip-forward", tooltip="Tới cuối timeline (End)", size=28, slot=lambda: self.seek(self._current_duration())))

        bar.addStretch(1)

        vol_ic = QLabel()
        vol_ic.setPixmap(studio_icons.pixmap("volume-2", STUDIO_TOKENS.text_secondary, 14))
        bar.addWidget(vol_ic)

        self.vol_slider = StudioSlider(Qt.Orientation.Horizontal, tooltip="Âm lượng giám sát")
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(80)
        self.vol_slider.setFixedWidth(72)
        self.vol_slider.valueChanged.connect(self._on_preview_volume_changed)
        bar.addWidget(self.vol_slider)

        self.quick_note_btn = StudioButton("Ghi chú", icon_name="bookmark", variant="warning", compact=True, tooltip="Đặt ghi chú tại mốc playhead hiện tại", slot=self.quick_add_note_dialog)
        self.quick_note_btn.setObjectName("edNoteBtn")
        bar.addWidget(self.quick_note_btn)

        lay.addLayout(bar)
        return panel

    # ------------------------------------------------------------------ 4. Inspector & Keyframe Panel
    def _build_inspector_panel(self) -> QFrame:
        panel = QFrame()
        panel.setMinimumWidth(210)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self.insp_title = QLabel("Chọn một clip trên timeline để chỉnh thuộc tính & keyframe.")
        self.insp_title.setWordWrap(True)
        self.insp_title.setProperty("role", "secondary")
        lay.addWidget(self.insp_title)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        form_host = QWidget()
        self.insp_form = QFormLayout(form_host)
        self.insp_form.setContentsMargins(2, 2, 4, 2)
        self.insp_form.setSpacing(6)

        self.sp_start = QDoubleSpinBox()
        self.sp_start.setRange(0.0, 36000.0)
        self.sp_start.setDecimals(2)
        self.sp_start.setSuffix(" s")

        self.sp_dur = QDoubleSpinBox()
        self.sp_dur.setRange(0.05, 3600.0)
        self.sp_dur.setDecimals(2)
        self.sp_dur.setSuffix(" s")

        self.sp_speed = QDoubleSpinBox()
        self.sp_speed.setRange(0.25, 4.0)
        self.sp_speed.setSingleStep(0.25)
        self.sp_speed.setValue(1.0)
        self.sp_speed.setSuffix(" ×")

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

        self.sp_opacity = QDoubleSpinBox()
        self.sp_opacity.setRange(0.0, 1.0)
        self.sp_opacity.setSingleStep(0.05)
        self.sp_opacity.setValue(1.0)

        self.ed_text = StudioInput("Nội dung văn bản…")
        self.sp_font = QSpinBox()
        self.sp_font.setRange(12, 160)
        self.ed_color = StudioInput("#FFFFFF")
        self.ed_bg = StudioInput("#00000099")
        self.chk_bold = StudioCheckbox("Chữ in đậm", checked=True)
        self.ed_fx_params = StudioInput('{"contrast": 1.1}')

        self.insp_form.addRow("Bắt đầu:", self.sp_start)
        self.insp_form.addRow("Thời lượng:", self.sp_dur)
        self.insp_form.addRow("Tốc độ:", self.sp_speed)
        self.insp_form.addRow("Âm lượng:", self.sp_vol)
        self.insp_form.addRow("Vị trí X:", self.sp_x)
        self.insp_form.addRow("Vị trí Y:", self.sp_y)
        self.insp_form.addRow("Tỷ lệ:", self.sp_scale)
        self.insp_form.addRow("Độ mờ:", self.sp_opacity)
        self.insp_form.addRow("Văn bản:", self.ed_text)
        self.insp_form.addRow("Cỡ chữ:", self.sp_font)
        self.insp_form.addRow("Màu chữ:", self.ed_color)
        self.insp_form.addRow("Màu nền:", self.ed_bg)
        self.insp_form.addRow("", self.chk_bold)
        self.insp_form.addRow("Tham số FX:", self.ed_fx_params)

        self.insp_apply_btn = StudioButton("Áp dụng thuộc tính", icon_name="check", variant="primary", compact=True, slot=self.apply_inspector_changes)
        self.insp_form.addRow(self.insp_apply_btn)

        # Keyframe Controls Section
        kf_row = QHBoxLayout()
        kf_row.setSpacing(4)
        self.kf_prop_combo = StudioComboBox(tooltip="Thuộc tính cần đặt Keyframe tại Playhead")
        for lbl_k, prop_k in (("Độ mờ", "opacity"), ("Tỷ lệ", "scale"), ("Vị trí X", "x"), ("Vị trí Y", "y"), ("Âm lượng", "volume_db")):
            self.kf_prop_combo.addItem(lbl_k, prop_k)
        self.add_kf_btn = StudioIconButton("diamond", tooltip="Đặt Keyframe tại mốc Playhead hiện tại (K)", size=28, slot=self.add_keyframe_at_playhead)
        self.clear_kf_btn = StudioIconButton("trash-2", tooltip="Xóa Keyframe của thuộc tính đã chọn", size=28, slot=self.clear_selected_keyframes)
        kf_row.addWidget(self.kf_prop_combo, 1)
        kf_row.addWidget(self.add_kf_btn)
        kf_row.addWidget(self.clear_kf_btn)
        self.insp_form.addRow("Keyframe:", kf_row)

        sc.setWidget(form_host)
        lay.addWidget(sc, 1)
        return panel

    # ------------------------------------------------------------------ 5. Notes, Project Settings & Audit Log Dock
    def _build_notes_and_settings_panel(self) -> QFrame:
        panel = QFrame()
        panel.setMinimumWidth(210)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self.notes_tabs = StudioTabs()

        # Tab 1: Timecode Notes
        notes_tab = QWidget()
        nl = QVBoxLayout(notes_tab)
        nl.setContentsMargins(0, 6, 0, 0)
        nl.setSpacing(6)
        add_note_row = QHBoxLayout()
        self.note_input = StudioInput("Ghi chú tại playhead…", icon_name="bookmark")
        self.note_input.returnPressed.connect(self.add_note_from_input)
        add_note_row.addWidget(self.note_input, 1)
        add_note_row.addWidget(StudioButton("Thêm", icon_name="plus", compact=True, slot=self.add_note_from_input))
        nl.addLayout(add_note_row)

        self.notes_scroll = QScrollArea()
        self.notes_scroll.setWidgetResizable(True)
        self.notes_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.notes_host = QWidget()
        self.notes_lay = QVBoxLayout(self.notes_host)
        self.notes_lay.setSpacing(6)
        self.notes_lay.addStretch(1)
        self.notes_scroll.setWidget(self.notes_host)
        nl.addWidget(self.notes_scroll, 1)
        self.notes_tabs.add_studio_tab(notes_tab, "Ghi chú", "bookmark")

        # Tab 2: Project Settings
        settings_tab = QWidget()
        sl = QFormLayout(settings_tab)
        sl.setContentsMargins(4, 10, 4, 4)
        sl.setSpacing(8)
        self.proj_meta_lbl = QLabel("—")
        self.proj_meta_lbl.setWordWrap(True)
        self.proj_meta_lbl.setProperty("role", "secondary")
        sl.addRow("Thông tin:", self.proj_meta_lbl)

        self.export_res_combo = StudioComboBox(tooltip="Độ phân giải xuất MP4 mặc định")
        self.export_res_combo.addItem("HD 720p (Nhanh)", "720p")
        self.export_res_combo.addItem("Full HD 1080p (Cao)", "1080p")
        sl.addRow("Độ phân giải xuất:", self.export_res_combo)
        self.notes_tabs.add_studio_tab(settings_tab, "Cài đặt", "settings")

        # Tab 3: Command & Draft Audit Log
        log_tab = QWidget()
        ll = QVBoxLayout(log_tab)
        ll.setContentsMargins(0, 6, 0, 0)
        self.draft_log_box = QPlainTextEdit()
        self.draft_log_box.setReadOnly(True)
        self.draft_log_box.setPlaceholderText("Nhật ký phiên bản bản nháp và các lệnh chỉnh sửa hợp lệ…")
        ll.addWidget(self.draft_log_box, 1)
        self.notes_tabs.add_studio_tab(log_tab, "Bản ghi", "terminal")

        lay.addWidget(self.notes_tabs, 1)
        return panel

    # ------------------------------------------------------------------ 6. QML Multi-Track Timeline Panel (Section 7)
    def _build_timeline_panel(self) -> QFrame:
        panel = QFrame()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(4)

        self.timeline_toolbar = QFrame()
        tb = QHBoxLayout(self.timeline_toolbar)
        tb.setContentsMargins(2, 2, 2, 2)
        tb.setSpacing(4)

        self.btn_undo = StudioButton("Hoàn tác", icon_name="undo-2", compact=True, tooltip="Hoàn tác (Ctrl+Z)", slot=self.undo)
        self.btn_redo = StudioButton("Làm lại", icon_name="redo-2", compact=True, tooltip="Làm lại (Ctrl+Shift+Z)", slot=self.redo)
        self.btn_split = StudioButton("Tách", icon_name="scissors", compact=True, tooltip="Tách clip tại Playhead (S)", slot=self.split_selected_at_playhead)
        self.btn_delete = StudioButton("Xóa", icon_name="trash-2", compact=True, tooltip="Xóa clip đã chọn (Delete)", slot=self.delete_selected)
        self.btn_ripple = StudioButton("Xóa dồn", icon_name="arrow-left-to-line", compact=True, tooltip="Xóa clip và dồn khoảng trống (Shift+Delete)", slot=self.ripple_delete_selected)
        self.btn_copy = StudioIconButton("copy", tooltip="Sao chép clip (Ctrl+C)", size=28, slot=self.copy_selected)
        self.btn_paste = StudioIconButton("clipboard-paste", tooltip="Dán clip tại Playhead (Ctrl+V)", size=28, slot=self.paste_clipboard)
        self.btn_dup = StudioIconButton("files", tooltip="Nhân bản clip (Ctrl+D)", size=28, slot=self.duplicate_selected)
        self.btn_kf = StudioIconButton("diamond", tooltip="Đặt Keyframe tại Playhead (K)", size=28, slot=self.add_keyframe_at_playhead)
        self.btn_add_track = StudioIconButton("plus", tooltip="Thêm Track mới (Video / Âm thanh / Văn bản / Hiệu ứng)", size=28, slot=self._open_add_track_menu)

        for w in (
            self.btn_undo,
            self.btn_redo,
            self.btn_split,
            self.btn_delete,
            self.btn_ripple,
            self.btn_copy,
            self.btn_paste,
            self.btn_dup,
            self.btn_kf,
            self.btn_add_track,
        ):
            tb.addWidget(w)

        self.chk_snap = StudioSwitch("Snap", checked=True, tooltip="Bật / Tắt bắt dính từ tính trên Timeline")
        self.chk_snap.toggled.connect(lambda v: setattr(self.timeline_canvas, "snap_enabled", bool(v)))
        tb.addWidget(self.chk_snap)

        tb.addStretch(1)

        tb.addWidget(StudioIconButton("zoom-out", tooltip="Thu nhỏ Timeline", size=26, icon_size=13, slot=lambda: self.zoom_slider.setValue(self.zoom_slider.value() - 16)))
        self.zoom_slider = StudioSlider(Qt.Orientation.Horizontal, tooltip="Thu phóng tỷ lệ thời gian ngang")
        self.zoom_slider.setRange(20, 260)
        self.zoom_slider.setValue(76)
        self.zoom_slider.setFixedWidth(96)
        self.zoom_slider.valueChanged.connect(lambda v: self.timeline_canvas.set_zoom(float(v)))
        tb.addWidget(self.zoom_slider)
        tb.addWidget(StudioIconButton("zoom-in", tooltip="Phóng to Timeline", size=26, icon_size=13, slot=lambda: self.zoom_slider.setValue(self.zoom_slider.value() + 16)))

        fit_btn = StudioButton("Vừa khung", compact=True, tooltip="Co giãn toàn bộ timeline vừa chiều ngang", slot=lambda: self.timeline_canvas.fit_to_width())
        tb.addWidget(fit_btn)
        lay.addWidget(self.timeline_toolbar)

        # Qt Quick / QML Timeline View
        self.timeline_canvas = TimelineCanvasWidget()
        self.timeline_canvas.playheadChanged.connect(self.seek)
        self.timeline_canvas.selectionChanged.connect(self._on_selection_changed)
        self.timeline_canvas.clipMoved.connect(self._on_clip_moved)
        self.timeline_canvas.clipTrimmed.connect(self._on_clip_trimmed)
        self.timeline_canvas.trackToggleLock.connect(self._on_track_lock)
        self.timeline_canvas.trackToggleMute.connect(self._on_track_mute)
        self.timeline_canvas.trackToggleVisible.connect(self._on_track_visible)
        self.timeline_canvas.itemDropped.connect(self._on_library_item_dropped)
        self.timeline_canvas.noteClicked.connect(self._on_note_clicked)
        self.timeline_canvas.contextMenuRequested.connect(self._open_timeline_context_menu)
        lay.addWidget(self.timeline_canvas, 1)
        return panel

    # ------------------------------------------------------------------ Workspace Presets & Responsive Docking
    def _focus_dock(self, dock_key: str, *, rail_key: str = "") -> None:
        dock = self.dock_host.docks.get(dock_key)
        if dock is not None:
            dock.ensure_expanded()
            dock.show()
            dock.raise_()
        target_rk = rail_key or dock_key
        for rk, rbtn in getattr(self, "_rail_btns", {}).items():
            rbtn.blockSignals(True)
            rbtn.setChecked(rk == target_rk)
            rbtn.blockSignals(False)

    def _refresh_workspace_combo(self) -> None:
        self.workspace_combo.blockSignals(True)
        self.workspace_combo.clear()
        for item in self.workspace_manager.list_workspaces():
            self.workspace_combo.addItem(item["name"], item["id"])
        idx = self.workspace_combo.findData(self.workspace_manager.active_id)
        self.workspace_combo.setCurrentIndex(max(0, idx))
        self.workspace_combo.blockSignals(False)

    def _on_workspace_selected(self, _idx: int) -> None:
        ws_id = str(self.workspace_combo.currentData() or "")
        if ws_id and ws_id != self.workspace_manager.active_id:
            self.workspace_manager.select_workspace(ws_id, compact_viewport=(self.width() < 1160))

    def _on_preset_applied(self, spec: PresetSpec, _meta: dict[str, Any]) -> None:
        self.signature_bar.setVisible(spec.show_signature_bar)
        self.resolve_bar.setVisible(spec.show_resolve_bar)
        self.activity_rail.setVisible(spec.show_activity_rail)
        self.timeline_canvas.set_track_height(spec.track_height)
        self.safe_area_btn.setChecked(spec.safe_area)
        self.preview_canvas.set_safe_area_visible(spec.safe_area)

        # Sync toggle buttons with dock visibilities without mutating saved user prefs
        self._syncing_visibility = True
        try:
            for btn, dock in (
                (self.toggle_ai_btn, self.ai_dock),
                (self.toggle_lib_btn, self.media_dock),
                (self.toggle_insp_btn, self.inspector_dock),
            ):
                btn.blockSignals(True)
                btn.setChecked(not dock.isHidden())
                btn.blockSignals(False)
        finally:
            self._syncing_visibility = False

    def closeEvent(self, event) -> None:
        if hasattr(self.timeline_canvas, "_unload_qml"):
            self.timeline_canvas._unload_qml()
        super().closeEvent(event)

    def _open_workspace_menu(self) -> None:
        menu = StudioContextMenu(self)
        is_custom = self.workspace_manager.active_id.startswith("custom_")
        menu.add_action("Lưu Workspace hiện tại", self._save_current_workspace, icon_name="save")
        menu.add_action("Lưu thành Workspace mới…", self._save_workspace_as_new, icon_name="plus")
        menu.add_action("Khôi phục Workspace đã chọn", lambda: self.workspace_manager.restore_workspace(), icon_name="refresh-cw")
        menu.add_action("Reset Workspace về mặc định", self._reset_current_workspace, icon_name="rotate-ccw")
        menu.addSeparator()
        menu.add_action("Đổi tên Workspace tùy chỉnh…", self._rename_current_workspace, icon_name="edit-3", enabled=is_custom)
        menu.add_action("Xóa Workspace tùy chỉnh", self._delete_current_workspace, icon_name="trash-2", enabled=is_custom, danger=True)
        menu.addSeparator()
        menu.add_action("Xuất cấu hình Workspace (.json)…", self._export_workspace_dialog, icon_name="download")
        menu.add_action("Nhập cấu hình Workspace (.json)…", self._import_workspace_dialog, icon_name="upload")
        menu.exec(self.workspace_menu_btn.mapToGlobal(QPoint(0, self.workspace_menu_btn.height() + 4)))

    def _save_current_workspace(self) -> None:
        saved = self.workspace_manager.save_workspace(as_new=not self.workspace_manager.active_id.startswith("custom_"))
        self._refresh_workspace_combo()
        self._notify(f"Đã lưu bố cục '{saved['name']}'.")

    def _save_workspace_as_new(self) -> None:
        name, ok = QInputDialog.getText(self, "Lưu Workspace mới", "Tên Workspace tùy chỉnh:", text="Workspace dựng phim của tôi")
        if ok and name.strip():
            saved = self.workspace_manager.save_workspace(name.strip(), as_new=True)
            self._refresh_workspace_combo()
            self._notify(f"Đã tạo Workspace '{saved['name']}'.")

    def _reset_current_workspace(self) -> None:
        spec = self.workspace_manager.reset_workspace()
        self._refresh_workspace_combo()
        self._notify(f"Đã khôi phục bố cục chuẩn: {spec.name}.")

    def _rename_current_workspace(self) -> None:
        if not self.workspace_manager.active_id.startswith("custom_"):
            return
        name, ok = QInputDialog.getText(self, "Đổi tên Workspace", "Tên mới:")
        if ok and name.strip():
            updated = self.workspace_manager.rename_custom_workspace(self.workspace_manager.active_id, name.strip())
            self._refresh_workspace_combo()
            self._notify(f"Đã đổi tên thành '{updated['name']}'.")

    def _delete_current_workspace(self) -> None:
        if self.workspace_manager.active_id.startswith("custom_"):
            self.workspace_manager.delete_custom_workspace(self.workspace_manager.active_id)
            self._refresh_workspace_combo()
            self._notify("Đã xóa Workspace tùy chỉnh.")

    def _export_workspace_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Xuất cấu hình Workspace", "hanamedia_workspace.json", "JSON (*.json)")
        if path:
            out = self.workspace_manager.export_workspace_config(path)
            self._notify(f"Đã xuất cấu hình Workspace → {out}")

    def _import_workspace_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập cấu hình Workspace", "", "JSON (*.json)")
        if path:
            try:
                entry = self.workspace_manager.import_workspace_config(path)
                self._refresh_workspace_combo()
                self._notify(f"Đã nhập và áp dụng Workspace '{entry['name']}'.")
            except Exception as exc:
                self._notify(str(exc), True)

    def _apply_responsive_chrome(self) -> None:
        w = max(640, self.width())
        is_narrow = w < 1420
        is_xs = w < 1260
        self.studio_title_lbl.setText("Studio" if is_xs else ("AI Video Studio" if is_narrow else "HanaMedia AI Video Studio"))
        self.new_proj_btn.setText("" if is_narrow else "Dự án mới")
        self.draft_status_lbl.setVisible(not (is_narrow and self.approve_draft_btn.isVisible()))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_responsive_chrome()
        self._resize_debounce.start()

    def _on_debounced_resize(self) -> None:
        if not self.isVisible():
            return
        self._apply_responsive_chrome()
        compact = self.width() < 1350
        if self._last_compact_mode is not None and compact != self._last_compact_mode:
            if self.workspace_manager.active_id in BUILTIN_PRESETS:
                self.workspace_manager.select_workspace(self.workspace_manager.active_id, compact_viewport=compact)
        self._last_compact_mode = compact

    # ------------------------------------------------------------------ Panel Visibility Persistence
    def _on_dock_visibility_changed(self, key: str, visible: bool) -> None:
        if self._syncing_visibility:
            return
        btn_map = {"ai": self.toggle_ai_btn, "library": self.toggle_lib_btn, "inspector": self.toggle_insp_btn}
        btn = btn_map.get(key)
        if btn is not None and btn.isChecked() != visible:
            btn.blockSignals(True)
            btn.setChecked(visible)
            btn.blockSignals(False)

    def set_panel_visible(self, key: str, visible: bool, *, persist: bool = True) -> None:
        mapping = {
            "ai": (self.ai_panel, self.ai_dock, self.toggle_ai_btn),
            "library": (self.library_panel, self.media_dock, self.toggle_lib_btn),
            "inspector": (self.inspector_panel, self.inspector_dock, self.toggle_insp_btn),
            "toolbar": (self.timeline_toolbar, None, self.toggle_tb_btn),
        }
        if key not in mapping:
            return
        widget, dock, btn = mapping[key]
        vis = bool(visible)
        self._syncing_visibility = True
        try:
            if dock is not None:
                dock.setVisible(vis)
            widget.setVisible(vis)
            if btn.isChecked() != vis:
                btn.blockSignals(True)
                btn.setChecked(vis)
                btn.blockSignals(False)
        finally:
            self._syncing_visibility = False
        if persist:
            self._save_layout_prefs()

    def _save_layout_prefs(self) -> None:
        if hasattr(prefs, "set_json"):
            prefs.set_json(
                LAYOUT_PREF_KEY,
                {
                    "ai": self.toggle_ai_btn.isChecked(),
                    "library": self.toggle_lib_btn.isChecked(),
                    "inspector": self.toggle_insp_btn.isChecked(),
                    "toolbar": self.toggle_tb_btn.isChecked(),
                },
            )

    def _restore_layout_prefs(self) -> None:
        saved = prefs.get_json(LAYOUT_PREF_KEY, {}) if hasattr(prefs, "get_json") else {}
        if not isinstance(saved, dict) or not saved:
            return
        def _apply_saved() -> None:
            for k in ("ai", "library", "inspector", "toolbar"):
                if k in saved:
                    self.set_panel_visible(k, bool(saved[k]), persist=False)
        _apply_saved()
        QTimer.singleShot(0, _apply_saved)

    # ------------------------------------------------------------------ Page Lifecycle
    def on_show(self) -> None:
        super().on_show()
        self.refresh_projects()

    def on_hide(self) -> None:
        super().on_hide()
        self.stop_play()
        self.agent_poll_timer.stop()
        self.export_poll_timer.stop()

    # ------------------------------------------------------------------ Focus-Safe Keyboard Shortcuts
    def handle_shortcut_key(self, event) -> bool:
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if key == Qt.Key.Key_Space and not ctrl:
            self.toggle_play()
            return True
        if key == Qt.Key.Key_Left and not ctrl:
            self.seek(max(0.0, self.playhead - (1.0 if shift else 0.1)))
            return True
        if key == Qt.Key.Key_Right and not ctrl:
            self.seek(self.playhead + (1.0 if shift else 0.1))
            return True
        if key == Qt.Key.Key_Comma and not ctrl:
            self.step_frames(-1)
            return True
        if key == Qt.Key.Key_Period and not ctrl:
            self.step_frames(1)
            return True
        if key == Qt.Key.Key_Home and not ctrl:
            self.seek(0.0)
            return True
        if key == Qt.Key.Key_End and not ctrl:
            self.seek(self._current_duration())
            return True
        if key == Qt.Key.Key_F11:
            self.open_fullscreen_preview()
            return True
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and not ctrl:
            if self.selected_clip_ids:
                if shift:
                    self.ripple_delete_selected()
                else:
                    self.delete_selected()
                return True
            return False
        if ctrl and key == Qt.Key.Key_Z and not shift:
            self.undo()
            return True
        if ctrl and ((key == Qt.Key.Key_Z and shift) or key == Qt.Key.Key_Y):
            self.redo()
            return True
        if ctrl and key == Qt.Key.Key_C:
            self.copy_selected()
            return True
        if ctrl and key == Qt.Key.Key_V:
            self.paste_clipboard()
            return True
        if ctrl and key == Qt.Key.Key_D:
            self.duplicate_selected()
            return True
        if key == Qt.Key.Key_K and not ctrl:
            if self.selected_clip_ids:
                self.add_keyframe_at_playhead()
                return True
        if (key == Qt.Key.Key_S and not ctrl) or (ctrl and key == Qt.Key.Key_B):
            self.split_selected_at_playhead()
            return True
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        if alt and not ctrl and not shift:
            preset_hotkeys = {
                Qt.Key.Key_1: "preset_e",
                Qt.Key.Key_2: "preset_a",
                Qt.Key.Key_3: "preset_b",
                Qt.Key.Key_4: "preset_c",
                Qt.Key.Key_5: "preset_d",
            }
            if key in preset_hotkeys:
                self.workspace_manager.select_workspace(preset_hotkeys[key], compact_viewport=(self.width() < 1350))
                self._refresh_workspace_combo()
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

    def refresh_projects(self) -> None:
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
                    lambda: self.api.post("/api/editor/create", {"name": "Dự án Studio V3", "aspect_ratio": "16:9"}),
                    lambda created: self._on_project_created(created),
                    lambda e: self._notify(str(e), True),
                )

        run_async(lambda: self.api.get("/api/editor/projects"), ok, lambda e: self._notify(str(e), True))

    def _on_project_created(self, proj: dict[str, Any]) -> None:
        self.project_id = proj["project_id"]
        self._apply_project(proj)
        self.refresh_projects()

    def create_new_project(self) -> None:
        name, ok = QInputDialog.getText(self, "Dự án dựng video mới", "Tên dự án:", text="Dự án HanaMedia mới")
        if not ok or not name.strip():
            return
        run_async(
            lambda: self.api.post(
                "/api/editor/create",
                {"name": name.strip(), "aspect_ratio": self.aspect_combo.currentData() or "16:9"},
            ),
            self._on_project_created,
            lambda e: self._notify(str(e), True),
        )

    def _on_project_selected(self, _idx: int) -> None:
        pid = self.proj_combo.currentData()
        if pid and pid != self.project_id:
            self.load_project(pid)

    def load_project(self, project_id: str) -> None:
        self.project_id = project_id
        run_async(
            lambda: self.api.get(f"/api/editor/project/{project_id}"),
            self._apply_project,
            lambda e: self._notify(str(e), True),
        )

    def _apply_project(self, proj: dict[str, Any]) -> None:
        if not isinstance(proj, dict) or not proj.get("project_id"):
            return
        self.project = proj
        self.project_id = proj["project_id"]
        self._set_save_status("saved")
        tl, ar, draft = self._active_timeline()
        fps = float(proj.get("fps") or 30.0)

        # Draft selector & status
        self.draft_combo.blockSignals(True)
        self.draft_combo.clear()
        self.draft_combo.addItem(f"Bản chính (v{proj.get('version', 1)})", "")
        for d in reversed(proj.get("drafts") or []):
            st_tag = {"pending": "Chờ duyệt", "approved": "Đã duyệt", "discarded": "Đã bỏ", "conflict": "Xung đột"}.get(
                d.get("status"), ""
            )
            self.draft_combo.addItem(f"Nháp v{d.get('version_num')} · {st_tag}", d["draft_id"])
        idx = self.draft_combo.findData(proj.get("active_draft_id") or "")
        self.draft_combo.setCurrentIndex(max(0, idx))
        self.draft_combo.blockSignals(False)

        if draft and draft.get("status") in ("pending", "conflict"):
            self.draft_status_lbl.setText(f"Chờ duyệt · Nháp v{draft.get('version_num')}")
            self.draft_status_lbl.setStyleSheet(f"color: {STUDIO_TOKENS.warning}; font-size: 11px; font-weight: 700; border: none;")
            self.approve_draft_btn.show()
            self.discard_draft_btn.show()
            self.plan_apply_btn.setEnabled(True)
            self.preview_canvas.set_draft_badge(f"Bản nháp v{draft.get('version_num')}")
        else:
            self.draft_status_lbl.setText(f"Bản chính v{proj.get('version', 1)}")
            self.draft_status_lbl.setStyleSheet(f"color: {STUDIO_TOKENS.success}; font-size: 11px; font-weight: 700; border: none;")
            self.approve_draft_btn.hide()
            self.discard_draft_btn.hide()
            self.plan_apply_btn.setEnabled(False)
            self.preview_canvas.set_draft_badge("")
        self._apply_responsive_chrome()

        # Aspect ratio sync
        self.aspect_combo.blockSignals(True)
        ai = self.aspect_combo.findData(ar)
        self.aspect_combo.setCurrentIndex(max(0, ai))
        self.aspect_combo.blockSignals(False)
        self.preview_canvas.set_aspect_ratio(ar)

        # Undo/Redo enablement
        can_u = bool(proj.get("can_undo"))
        can_r = bool(proj.get("can_redo"))
        self.btn_undo.setEnabled(can_u)
        self.btn_redo.setEnabled(can_r)
        self.header_undo_btn.setEnabled(can_u)
        self.header_redo_btn.setEnabled(can_r)
        self.plan_undo_btn.setEnabled(can_u)

        # Project & AI Context summary
        assets = (proj.get("library") or {}).get("assets") or []
        clip_cnt = sum(len(t.get("clips") or []) for t in (tl.get("tracks") or []))
        dur_val = self._current_duration()
        role_dirs = (proj.get("library") or {}).get("role_folders") or {}
        role_tags = [k for k in ("video", "voiceover", "music") if role_dirs.get(k)]
        role_suffix = f" · Thư mục: {', '.join(role_tags)}" if role_tags else ""
        self.ai_context_lbl.setText(
            f"Ngữ cảnh: {ar} · {clip_cnt} clip · {len(assets)} tài nguyên · {format_short_time(dur_val)}{role_suffix}"
        )
        self.proj_meta_lbl.setText(
            f"ID: {proj.get('project_id')}\nSchema: {proj.get('schema')}\nFPS: {fps:g} · Tỷ lệ: {ar}\n"
            f"Engine Timeline: {'Qt Quick / QML 6' if self.timeline_canvas.is_qml_active else 'QPainter Culled'}"
        )

        # Audit log & Editing Plan
        log_lines: list[str] = []
        plan_lines: list[str] = []
        for d in reversed(proj.get("drafts") or []):
            m_tag = f" / {d.get('model')}" if d.get("model") else ""
            log_lines.append(f"=== Bản nháp v{d.get('version_num')} [{d.get('status')}] · {d.get('agent', 'AI')}{m_tag} ===")
            log_lines.append(f"Yêu cầu: {d.get('prompt', '')}")
            log_lines.append(f"Tóm tắt: {d.get('summary', '')}")
            for c in d.get("commands_applied") or []:
                log_lines.append(f"  [OK] {c.get('type')} {json.dumps(c.get('params') or {}, ensure_ascii=False)}")
            for rej in d.get("commands_rejected") or []:
                log_lines.append(f"  [REJECTED] {rej.get('type')}: {rej.get('error')}")
            log_lines.append("")
        if draft:
            plan_lines.append(f"Kế hoạch bản nháp v{draft.get('version_num')} ({draft.get('status')}):")
            plan_lines.append(str(draft.get("summary") or ""))
            plan_lines.append("\nDanh sách công cụ đã thực thi:")
            for idx_c, c in enumerate(draft.get("commands_applied") or [], 1):
                plan_lines.append(f"  {idx_c}. {c.get('type')} — {json.dumps(c.get('params') or {}, ensure_ascii=False)}")
        self.draft_log_box.setPlainText("\n".join(log_lines) if log_lines else "Chưa có bản nháp AI nào trong dự án này.")
        if plan_lines and (proj.get("agent_run") or {}).get("status") != "running":
            self.ai_steps_box.setPlainText("\n".join(plan_lines))

        highlights = draft.get("highlights") if draft else []
        self.timeline_canvas.set_data(tl.get("tracks") or [], assets, proj.get("notes") or [], highlights, fps=fps)
        self._render_library()
        self._render_chat()
        self._render_notes()
        self._render_inspector()
        self._update_timecode_label()
        self._sync_preview_text_overlays()
        self._refresh_preview_frame()

        run = proj.get("agent_run") or {}
        if run.get("status") == "running":
            self.send_ai_btn.hide()
            self.stop_ai_btn.show()
            self.plan_cancel_btn.setEnabled(True)
            if not self.agent_poll_timer.isActive():
                self.agent_poll_timer.start()
        else:
            self.stop_ai_btn.hide()
            self.send_ai_btn.show()
            self.send_ai_btn.setEnabled(True)
            self.plan_cancel_btn.setEnabled(False)

    # ------------------------------------------------------------------ Shared Command Dispatcher
    def _dispatch_command(self, cmd_type: str, params: dict[str, Any], *, toast_ok: str = "") -> None:
        if not self.project_id:
            return
        self._set_save_status("saving")
        did = str((self.project or {}).get("active_draft_id") or "")
        body = {"project_id": self.project_id, "type": cmd_type, "params": params, "draft_id": did}

        def ok(r):
            if r.get("project"):
                self._apply_project(r["project"])
            if toast_ok:
                self._notify(toast_ok)

        def fail(e):
            self._set_save_status("error")
            self._notify(str(e), True)

        run_async(lambda: self.api.post("/api/editor/command", body), ok, fail)

    def undo(self) -> None:
        if not self.project_id:
            return
        did = str((self.project or {}).get("active_draft_id") or "")
        run_async(
            lambda: self.api.post("/api/editor/undo", {"project_id": self.project_id, "draft_id": did}),
            lambda r: self._apply_project(r.get("project") or {}),
            lambda e: self._notify(str(e), True),
        )

    def redo(self) -> None:
        if not self.project_id:
            return
        did = str((self.project or {}).get("active_draft_id") or "")
        run_async(
            lambda: self.api.post("/api/editor/redo", {"project_id": self.project_id, "draft_id": did}),
            lambda r: self._apply_project(r.get("project") or {}),
            lambda e: self._notify(str(e), True),
        )

    # ------------------------------------------------------------------ Timeline & Context Menu Actions
    def _on_selection_changed(self, ids: list[str]) -> None:
        self.selected_clip_ids = list(ids)
        self._render_inspector()
        self._sync_preview_text_overlays()

    def _on_canvas_clip_selected(self, clip_id: str) -> None:
        self.selected_clip_ids = [clip_id]
        self.timeline_canvas.selected_ids = [clip_id]
        self._render_inspector()

    def _on_preview_text_moved(self, clip_id: str, nx: float, ny: float) -> None:
        self._dispatch_command("update_clip", {"clip_id": clip_id, "fields": {"x": nx, "y": ny}})

    def _on_clip_moved(self, clip_id: str, new_start: float, target_track_id: str) -> None:
        self._dispatch_command("move_clip", {"clip_id": clip_id, "start": new_start, "target_track_id": target_track_id})

    def _on_clip_trimmed(self, clip_id: str, new_start: float, new_duration: float) -> None:
        self._dispatch_command("trim_clip", {"clip_id": clip_id, "start": new_start, "duration": new_duration})

    def _on_track_lock(self, track_id: str, locked: bool) -> None:
        self._dispatch_command("set_track_state", {"track_id": track_id, "locked": locked})

    def _on_track_mute(self, track_id: str, muted: bool) -> None:
        self._dispatch_command("set_track_state", {"track_id": track_id, "muted": muted})

    def _on_track_visible(self, track_id: str, visible: bool) -> None:
        self._dispatch_command("set_track_state", {"track_id": track_id, "visible": visible})

    def _on_aspect_changed(self, _idx: int) -> None:
        ar = self.aspect_combo.currentData()
        if ar and self.project:
            _tl, cur_ar, _d = self._active_timeline()
            if ar != cur_ar:
                self._dispatch_command("set_aspect_ratio", {"aspect_ratio": ar})

    def _open_add_track_menu(self) -> None:
        menu = StudioContextMenu(self)
        for kind, title, ic in (
            ("video", "Thêm Track Video", "film"),
            ("audio", "Thêm Track Âm thanh", "audio-waveform"),
            ("text", "Thêm Track Phụ đề / Chữ", "subtitles"),
            ("effect", "Thêm Track Hiệu ứng", "sparkles"),
        ):
            menu.add_action(title, lambda k=kind, t=title: self._dispatch_command("add_track", {"kind": k, "name": t.replace("Thêm ", "")}), icon_name=ic)
        menu.exec(self.btn_add_track.mapToGlobal(QPoint(0, self.btn_add_track.height() + 4)))

    def _open_timeline_context_menu(self, clip_id: str, track_id: str, time_sec: float, gx: int, gy: int) -> None:
        menu = StudioContextMenu(self)
        has_sel = bool(clip_id or self.selected_clip_ids)
        menu.add_action("Tách clip tại Playhead", self.split_selected_at_playhead, icon_name="scissors", shortcut="S", enabled=True)
        menu.add_action("Đặt Keyframe tại Playhead", self.add_keyframe_at_playhead, icon_name="diamond", shortcut="K", enabled=has_sel)
        menu.addSeparator()
        menu.add_action("Sao chép clip", self.copy_selected, icon_name="copy", shortcut="Ctrl+C", enabled=has_sel)
        menu.add_action("Dán tại đây", lambda: (self.seek(time_sec), self.paste_clipboard()), icon_name="clipboard-paste", shortcut="Ctrl+V", enabled=bool(self.clipboard_clips))
        menu.add_action("Nhân bản clip", self.duplicate_selected, icon_name="files", shortcut="Ctrl+D", enabled=has_sel)
        menu.addSeparator()
        menu.add_action("Xóa clip", self.delete_selected, icon_name="trash-2", shortcut="Del", enabled=has_sel, danger=True)
        menu.add_action("Xóa dồn (Ripple Delete)", self.ripple_delete_selected, icon_name="arrow-left-to-line", shortcut="Shift+Del", enabled=has_sel, danger=True)
        menu.addSeparator()
        menu.add_action(f"Thêm ghi chú tại {format_short_time(time_sec)}", lambda: (self.seek(time_sec), self.quick_add_note_dialog()), icon_name="bookmark")
        _ = track_id
        menu.exec(QPoint(gx, gy))

    def split_selected_at_playhead(self) -> None:
        if not self.project:
            return
        tl, _ar, _d = self._active_timeline()
        target_id = ""
        if self.selected_clip_ids:
            target_id = self.selected_clip_ids[0]
        else:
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
            return self._notify("Đặt playhead bên trong một clip (hoặc chọn clip) để tách.", True)
        self._dispatch_command("split_clip", {"clip_id": target_id, "at_time": round(self.playhead, 3)}, toast_ok="Đã tách clip tại playhead.")

    def delete_selected(self) -> None:
        if not self.selected_clip_ids:
            return self._notify("Chọn ít nhất một clip để xóa.", True)
        self._dispatch_command("delete_clips", {"clip_ids": list(self.selected_clip_ids)})
        self.selected_clip_ids = []

    def ripple_delete_selected(self) -> None:
        if not self.selected_clip_ids:
            return self._notify("Chọn ít nhất một clip để xóa dồn (Ripple Delete).", True)
        self._dispatch_command("ripple_delete", {"clip_ids": list(self.selected_clip_ids)}, toast_ok="Đã xóa dồn khoảng trống trên track.")
        self.selected_clip_ids = []

    def copy_selected(self) -> None:
        if not self.selected_clip_ids or not self.project:
            return
        tl, _ar, _d = self._active_timeline()
        sel = set(self.selected_clip_ids)
        self.clipboard_clips = [
            dict(c) for tr in (tl.get("tracks") or []) for c in (tr.get("clips") or []) if c.get("clip_id") in sel
        ]
        if self.clipboard_clips:
            self._notify(f"Đã sao chép {len(self.clipboard_clips)} clip.")

    def paste_clipboard(self) -> None:
        if not self.clipboard_clips:
            return self._notify("Chưa có clip nào trong bộ nhớ tạm (Ctrl+C trước).", True)
        self._dispatch_command("paste_clips", {"clips": self.clipboard_clips, "at_time": round(self.playhead, 3)})

    def duplicate_selected(self) -> None:
        if not self.selected_clip_ids:
            return self._notify("Chọn clip cần nhân bản.", True)
        self._dispatch_command("duplicate_clips", {"clip_ids": list(self.selected_clip_ids)})

    def add_keyframe_at_playhead(self) -> None:
        if not self.selected_clip_ids or not self.project:
            return self._notify("Chọn một clip trên timeline trước khi đặt Keyframe.", True)
        cid = self.selected_clip_ids[0]
        tl, _ar, _d = self._active_timeline()
        clip = next((c for tr in (tl.get("tracks") or []) for c in (tr.get("clips") or []) if c.get("clip_id") == cid), None)
        if not clip:
            return
        prop = str(self.kf_prop_combo.currentData() or "opacity")
        val_map = {
            "opacity": self.sp_opacity.value(),
            "scale": self.sp_scale.value(),
            "x": self.sp_x.value(),
            "y": self.sp_y.value(),
            "volume_db": self.sp_vol.value(),
        }
        offset = max(0.0, min(float(clip.get("duration") or 1.0), self.playhead - float(clip.get("start") or 0.0)))
        self._dispatch_command(
            "set_keyframe",
            {"clip_id": cid, "prop": prop, "offset": round(offset, 3), "value": round(float(val_map.get(prop, 1.0)), 3)},
            toast_ok=f"Đã đặt Keyframe '{prop}' tại +{offset:.2f}s.",
        )

    def clear_selected_keyframes(self) -> None:
        if not self.selected_clip_ids:
            return
        cid = self.selected_clip_ids[0]
        prop = str(self.kf_prop_combo.currentData() or "")
        self._dispatch_command("remove_keyframe", {"clip_id": cid, "prop": prop}, toast_ok="Đã xóa Keyframe.")

    def _on_library_item_dropped(self, payload: dict[str, Any], track_id: str, drop_time: float) -> None:
        dkind = str(payload.get("drag_kind") or payload.get("kind") or "")
        if dkind == "text":
            self._dispatch_command(
                "add_text",
                {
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
                },
                toast_ok="Đã thêm văn bản lên timeline.",
            )
        elif dkind == "effect":
            self._dispatch_command(
                "add_effect",
                {
                    "track_id": track_id if track_id.startswith("FX") else "FX1",
                    "preset_id": payload.get("preset_id"),
                    "start": round(drop_time, 3),
                    "duration": 3.0,
                    "params": payload.get("defaults") or {},
                },
                toast_ok=f"Đã thêm hiệu ứng {payload.get('name', '')}.",
            )
        elif payload.get("asset_id"):
            self._dispatch_command(
                "add_clip",
                {"asset_id": payload["asset_id"], "track_id": track_id, "start": round(drop_time, 3)},
            )

    # ------------------------------------------------------------------ Playback & Preview Controls
    def _find_active_playable_clip(self, sec: float) -> tuple[dict[str, Any] | None, str]:
        tl, _ar, _d = self._active_timeline()
        for track_kind in ("video", "audio"):
            for tr in tl.get("tracks") or []:
                if tr.get("kind") != track_kind or tr.get("muted"):
                    continue
                if track_kind == "video" and tr.get("visible", True) is False:
                    continue
                for c in tr.get("clips") or []:
                    st = float(c.get("start") or 0.0)
                    dur = float(c.get("duration") or 0.0)
                    if not c.get("muted") and st <= sec < st + dur:
                        sp = str(c.get("source_path") or "")
                        if sp and Path(sp).is_file():
                            return c, str(c.get("kind") or track_kind)
        return None, ""

    def _on_preview_quality_changed(self, _idx: int) -> None:
        self.preview_max_height = int(self.preview_quality_combo.currentData() or 420)
        if not self.playing:
            self._refresh_preview_frame()

    def step_frames(self, delta_frames: int) -> None:
        self.stop_play()
        fps = max(15.0, float((self.project or {}).get("fps") or 30.0))
        self.seek(max(0.0, self.playhead + float(delta_frames) / fps))

    def stop_and_rewind(self) -> None:
        self.stop_play()
        self.seek(0.0)

    def open_fullscreen_preview(self) -> None:
        if self._fullscreen_dialog is not None and self._fullscreen_dialog.isVisible():
            self._fullscreen_dialog.close()
            return
        dlg = StudioDialog("Màn hình xem trước toàn khung (Esc để đóng)", icon_name="film", width=1120, height=680, parent=self)
        canvas = PreviewCanvasWidget(dlg)
        canvas.set_aspect_ratio(str(self.aspect_combo.currentData() or "16:9"))
        canvas.set_safe_area_visible(self.safe_area_btn.isChecked())
        canvas.set_frame_pixmap(self.preview_canvas._frame_pixmap)
        canvas.set_playing(self.playing)
        canvas.playToggled.connect(self.toggle_play)
        dlg.body_layout.addWidget(canvas, 1)
        dlg.footer_layout.addWidget(StudioButton("Phát / Dừng", icon_name="play", variant="primary", compact=True, slot=self.toggle_play))
        dlg.footer_layout.addWidget(StudioButton("Đóng", compact=True, slot=dlg.accept))
        self._fullscreen_dialog = dlg
        self._fullscreen_canvas = canvas
        dlg.showMaximized()

    def cycle_playback_rate(self) -> None:
        rates = (0.5, 1.0, 1.5, 2.0)
        try:
            idx = rates.index(self.playback_rate)
            self.playback_rate = rates[(idx + 1) % len(rates)]
        except ValueError:
            self.playback_rate = 1.0
        self.speed_btn.setText(f"{self.playback_rate:g}×")
        if self._media_player is not None:
            try:
                self._media_player.setPlaybackRate(self.playback_rate)
            except Exception:
                pass

    def seek(self, sec: float) -> None:
        self.playhead = round(max(0.0, float(sec or 0.0)), 3)
        self.timeline_canvas.set_playhead(self.playhead)
        self._update_timecode_label()
        self._sync_preview_text_overlays()
        if self.playing:
            self._sync_media_player_playback(force_seek=True)
        else:
            clip, kind = self._find_active_playable_clip(self.playhead)
            if clip and kind == "image":
                pm = QPixmap(str(clip.get("source_path") or ""))
                if not pm.isNull():
                    self.preview_canvas.set_frame_pixmap(pm)
                    return
            self._refresh_preview_frame()

    def toggle_play(self) -> None:
        if self.playing:
            self.stop_play()
        else:
            dur = self._current_duration()
            if dur <= 0.05:
                return
            if self.playhead >= dur - 0.05:
                self.playhead = 0.0
            self.playing = True
            self._active_media_clip_id = ""
            self._last_tick = time.monotonic()
            self.play_btn.set_icon_name("pause", color="#FFFFFF")
            self.preview_canvas.set_playing(True)
            if self._fullscreen_canvas is not None:
                self._fullscreen_canvas.set_playing(True)
            self._sync_media_player_playback(force_seek=True)
            self.play_timer.start()

    def stop_play(self) -> None:
        self.playing = False
        self.play_timer.stop()
        self.play_btn.set_icon_name("play", color="#FFFFFF")
        self.preview_canvas.set_playing(False)
        if self._fullscreen_canvas is not None:
            self._fullscreen_canvas.set_playing(False)
        if self._media_player is not None:
            try:
                self._media_player.pause()
            except Exception:
                pass

    def _on_play_tick(self) -> None:
        now = time.monotonic()
        dt = max(0.005, min(0.2, now - self._last_tick)) * self.playback_rate
        self._last_tick = now
        dur = self._current_duration()
        nxt = self.playhead + dt
        if nxt >= dur:
            self.stop_play()
            self.seek(dur)
            return
        self.playhead = round(nxt, 3)
        self.timeline_canvas.set_playhead(self.playhead)
        self._update_timecode_label()
        self._sync_preview_text_overlays()
        self._sync_media_player_playback(force_seek=False)

    def _sync_media_player_playback(self, *, force_seek: bool = False) -> None:
        if not self.project:
            return
        clip, kind = self._find_active_playable_clip(self.playhead)
        if clip is None:
            self._active_media_clip_id = ""
            if self._media_player is not None:
                try:
                    self._media_player.pause()
                except Exception:
                    pass
            return

        cid = str(clip.get("clip_id") or "")
        src_path = str(clip.get("source_path") or "")

        if kind == "image":
            if cid != self._active_media_clip_id or force_seek:
                self._active_media_clip_id = cid
                if self._media_player is not None:
                    try:
                        self._media_player.pause()
                    except Exception:
                        pass
                pm = QPixmap(src_path)
                if not pm.isNull():
                    self.preview_canvas.set_frame_pixmap(pm)
            return

        if self._media_player is None:
            self._refresh_preview_frame()
            return

        clip_changed = (cid != self._active_media_clip_id) or (src_path != self._active_media_src)
        if clip_changed or force_seek:
            self._active_media_clip_id = cid
            st = float(clip.get("start") or 0.0)
            src_in = float(clip.get("source_in") or 0.0)
            clip_speed = float(clip.get("speed") or 1.0)
            offset_ms = max(0, int(round((src_in + (self.playhead - st) * clip_speed) * 1000)))
            try:
                if src_path != self._active_media_src:
                    self._active_media_src = src_path
                    self._media_player.setSource(QUrl.fromLocalFile(src_path))
                self._media_player.setPlaybackRate(self.playback_rate * clip_speed)
                self._media_player.setPosition(offset_ms)
                if self.playing:
                    self._media_player.play()
            except Exception:
                pass

    def _on_preview_volume_changed(self, val: int) -> None:
        if self._audio_output is not None:
            try:
                self._audio_output.setVolume(max(0.0, min(1.0, val / 100.0)))
            except Exception:
                pass

    def _update_timecode_label(self) -> None:
        fps = float((self.project or {}).get("fps") or 30.0)
        self.timecode_lbl.setText(f"{format_timecode(self.playhead, fps)} / {format_timecode(self._current_duration(), fps)}")

    def _sync_preview_text_overlays(self) -> None:
        tl, _ar, _d = self._active_timeline()
        active_texts = []
        for tr in tl.get("tracks") or []:
            if tr.get("kind") != "text" or tr.get("muted") or tr.get("visible", True) is False:
                continue
            for c in tr.get("clips") or []:
                st = float(c.get("start") or 0.0)
                if not c.get("muted") and st <= self.playhead < st + float(c.get("duration") or 0.0):
                    active_texts.append(c)
        sel = self.selected_clip_ids[0] if self.selected_clip_ids else ""
        self.preview_canvas.set_text_overlays(active_texts, selected_id=sel, playhead=self.playhead)

    def _refresh_preview_frame(self) -> None:
        if not self.project_id or self._preview_busy or not getattr(self.api, "ready", True):
            return
        self._preview_busy = True
        pid = self.project_id
        did = str((self.project or {}).get("active_draft_id") or "")
        tc = round(self.playhead, 2)
        mh = int(self.preview_max_height)

        def fetch():
            if hasattr(self.api, "get_bytes"):
                return self.api.get_bytes(f"/api/editor/preview/{pid}?t={tc}&draft={did}&text=0&max_h={mh}")
            return b""

        def ok(raw: bytes):
            self._preview_busy = False
            if raw:
                pm = QPixmap()
                if pm.loadFromData(raw):
                    self.preview_canvas.set_frame_pixmap(pm)
                    if self._fullscreen_canvas is not None and self._fullscreen_canvas.isVisible():
                        self._fullscreen_canvas.set_frame_pixmap(pm)

        def fail(_e):
            self._preview_busy = False

        run_async(fetch, ok, fail)

    # ------------------------------------------------------------------ Media Library & Role Folders
    def _clear_grid(self, grid: QGridLayout) -> None:
        while grid.count():
            item = grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _render_library(self) -> None:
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
            empty = QLabel("Chưa có video/ảnh. Nhấn 'Nhập tệp' hoặc chọn 'Thư mục'.")
            empty.setWordWrap(True)
            empty.setProperty("role", "secondary")
            self.media_grid.addWidget(empty, 0, 0, 1, 2)

        # 2. Âm thanh (Voiceover + Music)
        self._clear_grid(self.audio_grid)
        audio_items = [a for a in assets if a.get("kind") == "audio" and (not q or q in str(a.get("name", "")).lower())]
        for idx, a in enumerate(audio_items):
            dur_s = format_short_time(float(a.get("duration") or 0.0))
            role = str(a.get("role") or "")
            sub = "Lời thoại" if role == "voiceover" else ("Nhạc nền" if role == "music" else str(a.get("license") or "Audio"))
            target_tid = "A2" if role == "music" else "A1"
            payload = dict(a, drag_kind="audio")
            tile = DraggableAssetTile(payload, badge=dur_s, subtitle=sub)
            tile.doubleClicked.connect(lambda p, t_id=target_tid: self._on_library_item_dropped(p, t_id, self.playhead))
            self.audio_grid.addWidget(tile, idx // 2, idx % 2)
        if not audio_items:
            empty_a = QLabel("Chưa có tệp thoại/nhạc nền. Dùng nút 'Thoại' / 'Nhạc' hoặc 'Nhập tệp'.")
            empty_a.setWordWrap(True)
            empty_a.setProperty("role", "secondary")
            self.audio_grid.addWidget(empty_a, 0, 0, 1, 2)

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

        # 4. Hiệu ứng
        self._clear_grid(self.fx_grid)
        presets = (self.project or {}).get("effect_presets") or self.capabilities.get("effect_presets") or []
        for idx, fx in enumerate(presets):
            if q and q not in str(fx.get("name", "")).lower() and q not in str(fx.get("preset_id", "")).lower():
                continue
            payload = dict(fx, drag_kind="effect")
            tile = DraggableAssetTile(payload, badge=str(fx.get("category") or "FX"), subtitle=str(fx.get("description") or "")[:20])
            tile.doubleClicked.connect(lambda p: self._on_library_item_dropped(p, "FX1", self.playhead))
            self.fx_grid.addWidget(tile, idx // 2, idx % 2)

    def import_files_dialog(self) -> None:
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
            lambda r: (self._apply_project(r.get("project") or {}), self._notify(f"Đã nhập {len(r.get('added') or [])} tệp vào thư viện.")),
            lambda e: self._notify(str(e), True),
        )

    def import_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa video / ảnh / âm thanh")
        if folder:
            self.folder_paste.setText(folder)
            self.import_pasted_folder()

    def import_role_folder_dialog(self, role: str) -> None:
        if not self.project_id:
            return
        titles = {
            "video": "Chọn thư mục chứa Video / Hình ảnh nguồn",
            "voiceover": "Chọn thư mục chứa tệp Lời thoại có sẵn",
            "music": "Chọn thư mục chứa Nhạc nền có sẵn",
        }
        folder = QFileDialog.getExistingDirectory(self, titles.get(role, "Chọn thư mục"))
        if not folder:
            return
        run_async(
            lambda: self.api.post("/api/editor/import-folder", {"project_id": self.project_id, "folder": folder, "role": role}),
            lambda r: (
                self._apply_project(r.get("project") or {}),
                self._notify(f"Đã nạp thư mục {role} ({r.get('scanned', 0)} tệp)."),
            ),
            lambda e: self._notify(str(e), True),
        )

    def import_pasted_folder(self) -> None:
        folder = self.folder_paste.text().strip().strip('"')
        if not folder or not self.project_id:
            self.folder_paste.set_error(True)
            return self._notify("Nhập hoặc dán đường dẫn thư mục trước khi quét.", True)
        self.folder_paste.set_error(False)
        run_async(
            lambda: self.api.post("/api/editor/import-folder", {"project_id": self.project_id, "folder": folder}),
            lambda r: (self._apply_project(r.get("project") or {}), self._notify(f"Đã quét {r.get('scanned', 0)} tệp (thêm mới {len(r.get('added') or [])}).")),
            lambda e: self._notify(str(e), True),
        )

    # ------------------------------------------------------------------ Online Assets
    def search_online(self) -> None:
        q = self.online_query.text().strip()
        if not q:
            return self._notify("Nhập từ khóa tìm kiếm hoặc URL kho GitHub.", True)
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
                self.online_status.setText(f"Tìm thấy {len(self._online_results)} tài nguyên từ {r.get('provider')}.")
            self._render_online_results()

        run_async(lambda: self.api.post("/api/editor/search-online", body), ok, lambda e: self.online_status.setText(str(e)))

    def _render_online_results(self) -> None:
        while self.online_lay.count() > 1:
            item = self.online_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for it in self._online_results:
            card = QFrame()
            card.setStyleSheet(
                f"QFrame {{ background: {STUDIO_TOKENS.surface}; border: 1px solid {STUDIO_TOKENS.border}; border-radius: {STUDIO_TOKENS.r_sm}px; }}"
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(8, 6, 8, 6)
            cl.setSpacing(3)
            t = QLabel(f"[{it.get('kind', '')}] {it.get('title', '')[:48]}")
            t.setStyleSheet(f"color: {STUDIO_TOKENS.text_primary}; font-weight: 600; font-size: 11px; border: none;")
            cl.addWidget(t)
            meta = QLabel(f"Tác giả: {it.get('author', '—')} · Nguồn: {it.get('source', '—')} · Giấy phép: {it.get('license', '—')}")
            meta.setWordWrap(True)
            meta.setProperty("role", "caption")
            cl.addWidget(meta)

            btns = QHBoxLayout()
            if it.get("kind") == "github_repo":
                btns.addWidget(
                    StudioButton(
                        "Mở tệp kho này",
                        compact=True,
                        slot=lambda _=False, u=it.get("source_url", ""): (self.online_query.setText(u), self.search_online()),
                    )
                )
            else:
                btns.addWidget(StudioButton("Xem thử", compact=True, slot=lambda _=False, item=it: self._preview_online_item(item)))
                btns.addWidget(StudioButton("Nhập", variant="primary", compact=True, slot=lambda _=False, item=it: self._import_online_item(item)))
            btns.addStretch(1)
            cl.addLayout(btns)
            self.online_lay.insertWidget(self.online_lay.count() - 1, card)

    def _preview_online_item(self, item: dict[str, Any]) -> None:
        dlg = StudioDialog(f"Xem thử tài nguyên — {item.get('title', '')}", icon_name="globe", parent=self)
        info = QLabel(
            f"<b>Tên:</b> {item.get('title', '')}<br>"
            f"<b>Loại:</b> {item.get('kind', '')}<br>"
            f"<b>Tác giả:</b> {item.get('author', '')}<br>"
            f"<b>Nguồn:</b> {item.get('source', '')}<br>"
            f"<b>Giấy phép:</b> {item.get('license', '')}<br>"
            f"<b>URL nguồn:</b> {item.get('source_url', '')}"
        )
        info.setWordWrap(True)
        dlg.body_layout.addWidget(info)
        dlg.footer_layout.addWidget(
            StudioButton("Nhập vào thư viện", icon_name="download", variant="primary", compact=True, slot=lambda: (dlg.accept(), self._import_online_item(item)))
        )
        dlg.footer_layout.addWidget(StudioButton("Đóng", compact=True, slot=dlg.reject))
        dlg.exec()

    def _import_online_item(self, item: dict[str, Any]) -> None:
        if not self.project_id:
            return

        def ok(r):
            if r.get("project"):
                self._apply_project(r["project"])
            imp = r.get("imported") or {}
            if imp.get("kind") == "effect_preset":
                self._dispatch_command("add_effect", {"preset_id": imp["preset_id"], "start": self.playhead, "duration": 3.0, "params": imp.get("params") or {}})
                self._notify(f"Đã nhập và gắn preset hiệu ứng {imp.get('name', '')}.")
            else:
                self._notify(f"Đã nhập '{imp.get('name', '')}' ({imp.get('license', '')}) vào thư viện cục bộ.")

        run_async(
            lambda: self.api.post("/api/editor/import-online", {"project_id": self.project_id, "item": item}),
            ok,
            lambda e: self._notify(str(e), True),
        )

    # ------------------------------------------------------------------ Inspector Properties
    def _render_inspector(self) -> None:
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
            for w in (
                self.sp_start, self.sp_dur, self.sp_speed, self.sp_vol, self.sp_x, self.sp_y,
                self.sp_scale, self.sp_opacity, self.ed_text, self.sp_font, self.ed_color,
                self.ed_bg, self.chk_bold, self.ed_fx_params, self.insp_apply_btn,
                self.kf_prop_combo, self.add_kf_btn, self.clear_kf_btn,
            ):
                w.setEnabled(has)
            if not clip:
                self.insp_title.setText("Chọn một clip trên timeline để chỉnh thuộc tính & keyframe.")
                return
            kf_cnt = len(clip.get("keyframes") or [])
            kf_tag = f" · {kf_cnt} KF" if kf_cnt else ""
            self.insp_title.setText(f"[{clip.get('track_id')}] {clip.get('name')} ({clip.get('kind')}{kf_tag})")
            self.sp_start.setValue(float(clip.get("start") or 0.0))
            self.sp_dur.setValue(float(clip.get("duration") or 1.0))
            self.sp_speed.setValue(float(clip.get("speed") or 1.0))
            self.sp_vol.setValue(float(clip.get("volume_db") or 0.0))
            self.sp_x.setValue(float(clip.get("x") if clip.get("x") is not None else 0.5))
            self.sp_y.setValue(float(clip.get("y") if clip.get("y") is not None else 0.5))
            self.sp_scale.setValue(float(clip.get("scale") if clip.get("scale") is not None else 1.0))
            self.sp_opacity.setValue(float(clip.get("opacity") if clip.get("opacity") is not None else 1.0))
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

    def apply_inspector_changes(self) -> None:
        if not self.selected_clip_ids or not self.project:
            return
        cid = self.selected_clip_ids[0]
        fields: dict[str, Any] = {
            "duration": round(self.sp_dur.value(), 3),
            "speed": round(self.sp_speed.value(), 2),
            "volume_db": round(self.sp_vol.value(), 1),
            "x": round(self.sp_x.value(), 3),
            "y": round(self.sp_y.value(), 3),
            "scale": round(self.sp_scale.value(), 2),
            "opacity": round(self.sp_opacity.value(), 2),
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
                self.ed_fx_params.set_error(False)
            except ValueError:
                self.ed_fx_params.set_error(True)
                return self._notify("Tham số hiệu ứng JSON không hợp lệ.", True)

        tl, _ar, _d = self._active_timeline()
        cur_clip = next((c for tr in (tl.get("tracks") or []) for c in (tr.get("clips") or []) if c["clip_id"] == cid), None)
        if cur_clip and abs(self.sp_start.value() - float(cur_clip.get("start") or 0.0)) > 0.01:
            self._dispatch_command("move_clip", {"clip_id": cid, "start": round(self.sp_start.value(), 3)})
        self._dispatch_command("update_clip", {"clip_id": cid, "fields": fields}, toast_ok="Đã cập nhật thuộc tính clip.")

    # ------------------------------------------------------------------ AI Chat, Retry, Attachments & Draft Review
    def _on_agent_changed(self) -> None:
        self._populate_model_combo()
        self._update_agent_status_banner()

    def _populate_model_combo(self) -> None:
        agents = self.capabilities.get("agents") or {}
        aid = self.agent_combo.currentData() or "claude"
        info = agents.get(aid) or {}
        models = list(info.get("models") or [])
        default_m = str(info.get("default_model") or "")
        cur_txt = self.model_combo.currentText().strip()
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItem(f"Mặc định ({default_m})" if default_m else "Mặc định", "")
        for m in models:
            self.model_combo.addItem(str(m), str(m))
        if cur_txt and cur_txt != "Mặc định" and not cur_txt.startswith("Mặc định ("):
            idx = self.model_combo.findData(cur_txt)
            self.model_combo.setCurrentIndex(idx if idx >= 0 else 0)
        else:
            self.model_combo.setCurrentIndex(0)
        if self.model_combo.lineEdit() is not None:
            self.model_combo.lineEdit().setCursorPosition(0)
        self.model_combo.blockSignals(False)

    def _selected_chat_model(self) -> str:
        txt = self.model_combo.currentText().strip()
        if not txt or txt == "Mặc định" or txt.startswith("Mặc định ("):
            return ""
        data = self.model_combo.currentData()
        if data and str(data) == txt:
            return str(data)
        return txt

    def _update_agent_status_banner(self) -> None:
        self._populate_model_combo()
        agents = self.capabilities.get("agents") or {}
        aid = self.agent_combo.currentData() or "claude"
        info = agents.get(aid) or {}
        if not info:
            return
        if info.get("ready"):
            self.agent_status_lbl.setText(f"{info.get('name')} đã sẵn sàng")
            attach_studio_tooltip(self.agent_status_lbl, str(info.get("binary") or info.get("name") or ""))
            self.agent_status_lbl.setStyleSheet(
                f"color: {STUDIO_TOKENS.success}; font-size: 11px; font-weight: 600; padding: 5px 8px; "
                f"background: {STUDIO_TOKENS.success_soft}; border: 1px solid {STUDIO_TOKENS.success}; border-radius: {STUDIO_TOKENS.r_sm}px;"
            )
        else:
            self.agent_status_lbl.setText(str(info.get("guide") or "CLI chưa sẵn sàng."))
            self.agent_status_lbl.setStyleSheet(
                f"color: {STUDIO_TOKENS.warning}; font-size: 11px; padding: 5px 8px; "
                f"background: {STUDIO_TOKENS.warning_soft}; border: 1px solid {STUDIO_TOKENS.warning}; border-radius: {STUDIO_TOKENS.r_sm}px;"
            )

    def pick_chat_attachments(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Chọn tệp đính kèm cho AI Agent",
            "",
            "Tất cả hỗ trợ (*.mp4 *.mov *.mkv *.webm *.avi *.mp3 *.wav *.m4a *.aac *.flac *.ogg *.png *.jpg *.jpeg *.webp *.txt *.md *.srt *.vtt *.json *.csv);;Tất cả tệp (*)",
        )
        if not files:
            return
        for f in files:
            if f not in self.chat_attachments and len(self.chat_attachments) < 12:
                self.chat_attachments.append(f)
        self._render_attachment_chips()

    def remove_chat_attachment(self, path_str: str) -> None:
        self.chat_attachments = [p for p in self.chat_attachments if p != path_str]
        self._render_attachment_chips()

    def _render_attachment_chips(self) -> None:
        while self.attach_lay.count() > 1:
            it = self.attach_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not self.chat_attachments:
            self.attach_strip.hide()
            return
        for p in self.chat_attachments:
            chip = StudioButton(
                f"{Path(p).name[:20]} ×",
                icon_name="paperclip",
                compact=True,
                tooltip=f"Bấm để gỡ tệp: {p}",
                slot=lambda _=False, fp=p: self.remove_chat_attachment(fp),
            )
            self.attach_lay.insertWidget(self.attach_lay.count() - 1, chip)
        self.attach_strip.show()

    def insert_playhead_into_chat(self) -> None:
        tc_str = format_short_time(self.playhead)
        cur = self.chat_input.toPlainText()
        sep = " " if cur and not cur.endswith((" ", "\n")) else ""
        self.chat_input.insertPlainText(f"{sep}tại mốc {tc_str} ")
        self.chat_input.setFocus()

    def send_ai_chat(self) -> None:
        if not self.project_id:
            return
        txt = self.chat_input.toPlainText().strip()
        atts = list(self.chat_attachments)
        if not txt and not atts:
            return self._notify("Nhập yêu cầu hoặc đính kèm tệp cho AI trước khi gửi.", True)
        aid = self.agent_combo.currentData() or "claude"
        model_sel = self._selected_chat_model()
        payload = {
            "project_id": self.project_id,
            "agent": aid,
            "model": model_sel,
            "message": txt,
            "attachments": atts,
        }
        self._last_chat_request = dict(payload)
        self.retry_ai_btn.setEnabled(True)
        self.chat_input.clear()
        self.chat_attachments.clear()
        self._render_attachment_chips()
        self._execute_ai_chat_payload(payload)

    def retry_last_ai_chat(self) -> None:
        if not self._last_chat_request or not self.project_id:
            return
        payload = dict(self._last_chat_request, project_id=self.project_id)
        self._execute_ai_chat_payload(payload)

    def _execute_ai_chat_payload(self, payload: dict[str, Any]) -> None:
        self.send_ai_btn.hide()
        self.stop_ai_btn.show()
        self.plan_cancel_btn.setEnabled(True)

        def ok(r):
            if r.get("project"):
                self._apply_project(r["project"])
            self._render_agent_run(r.get("run") or {})
            if not self.agent_poll_timer.isActive():
                self.agent_poll_timer.start()

        def fail(e):
            self.stop_ai_btn.hide()
            self.send_ai_btn.show()
            self.send_ai_btn.setEnabled(True)
            self.plan_cancel_btn.setEnabled(False)
            self._notify(str(e), True)

        run_async(lambda: self.api.post("/api/editor/agent-chat", payload), ok, fail)

    def stop_ai_chat(self) -> None:
        if not self.project_id:
            return
        run_async(
            lambda: self.api.post("/api/editor/agent-stop", {"project_id": self.project_id}),
            lambda r: self._render_agent_run(r or {}),
            lambda e: self._notify(str(e), True),
        )

    def _poll_agent_run(self) -> None:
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
                self.stop_ai_btn.hide()
                self.send_ai_btn.show()
                self.send_ai_btn.setEnabled(True)
                self.plan_cancel_btn.setEnabled(False)
                self.load_project(self.project_id)

        run_async(lambda: self.api.get(f"/api/editor/agent/{self.project_id}"), ok, lambda _e: self.agent_poll_timer.stop())

    def _render_agent_run(self, run: dict[str, Any]) -> None:
        self.ai_prog_bar.setValue(int(run.get("progress") or 0))
        steps = run.get("steps") or []
        if steps:
            self.ai_steps_box.setPlainText("\n".join(f"- {s}" for s in steps))

    def _render_chat(self) -> None:
        while self.chat_lay.count() > 1:
            it = self.chat_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        msgs = (self.project or {}).get("chat") or []
        notes = (self.project or {}).get("notes") or []
        for m in msgs:
            role = m.get("role", "assistant")
            wrap = QWidget()
            wl = QVBoxLayout(wrap)
            wl.setContentsMargins(0, 0, 0, 0)
            wl.setSpacing(6)

            if role == "user":
                row = QHBoxLayout()
                row.addStretch(1)
                bubble = QFrame()
                bubble.setStyleSheet(
                    f"QFrame {{ background: {STUDIO_TOKENS.primary_soft_hex}; border: 1px solid {STUDIO_TOKENS.primary_border}; border-radius: {STUDIO_TOKENS.r_lg}px; }}"
                )
                bl = QVBoxLayout(bubble)
                bl.setContentsMargins(10, 7, 10, 7)
                bl.setSpacing(4)
                atts = m.get("attachments") or []
                if atts:
                    arow = QHBoxLayout()
                    arow.setSpacing(4)
                    for a in atts:
                        albl = QLabel(str(a.get("name", "tệp")))
                        albl.setStyleSheet(
                            f"background: {STUDIO_TOKENS.surface}; color: {STUDIO_TOKENS.text_primary}; border-radius: 5px; padding: 2px 6px; font-size: 10px;"
                        )
                        arow.addWidget(albl)
                    arow.addStretch(1)
                    bl.addLayout(arow)
                txt = QLabel(str(m.get("text") or ""))
                txt.setWordWrap(True)
                txt.setStyleSheet(f"color: {STUDIO_TOKENS.text_primary}; font-size: 12px; border: none;")
                bl.addWidget(txt)
                if m.get("model"):
                    mlbl = QLabel(f"{m.get('agent', '')} · {m.get('model')}")
                    mlbl.setProperty("role", "caption")
                    bl.addWidget(mlbl)
                row.addWidget(bubble, 5)
                wl.addLayout(row)

            elif role == "assistant":
                card = QFrame()
                card.setStyleSheet(
                    f"QFrame {{ background: {STUDIO_TOKENS.surface}; border: 1px solid {STUDIO_TOKENS.border}; border-radius: {STUDIO_TOKENS.r_md}px; }}"
                )
                cl = QVBoxLayout(card)
                cl.setContentsMargins(10, 8, 10, 8)
                cl.setSpacing(5)

                steps = m.get("steps") or []
                if steps:
                    m_info = f" · {m.get('model')}" if m.get("model") else ""
                    st_lbl = QLabel(f"Đã thực thi {len(steps)} tác vụ{m_info}")
                    st_lbl.setProperty("role", "caption")
                    attach_studio_tooltip(st_lbl, "\n".join(steps))
                    cl.addWidget(st_lbl)

                txt = QLabel(str(m.get("text") or ""))
                txt.setWordWrap(True)
                txt.setStyleSheet(f"color: {STUDIO_TOKENS.text_primary}; font-size: 12px; font-weight: 600; border: none;")
                cl.addWidget(txt)

                hls = m.get("highlights") or []
                if hls:
                    for h in hls:
                        tc = float(h.get("timecode") or 0.0)
                        h_row = QHBoxLayout()
                        h_row.setSpacing(6)
                        pill = StudioButton(format_short_time(tc), icon_name="clock", compact=True, slot=lambda _=False, t=tc: self.seek(t))
                        lbl = QLabel(str(h.get("label") or ""))
                        lbl.setWordWrap(True)
                        lbl.setProperty("role", "secondary")
                        h_row.addWidget(pill, 0, Qt.AlignmentFlag.AlignTop)
                        h_row.addWidget(lbl, 1)
                        cl.addLayout(h_row)

                did = str(m.get("draft_id") or "")
                if did:
                    draft = next((d for d in ((self.project or {}).get("drafts") or []) if d.get("draft_id") == did), None)
                    draft_notes = [n for n in notes if n.get("draft_id") == did]
                    if draft and draft.get("status") in ("pending", "conflict"):
                        if draft_notes:
                            n0 = draft_notes[-1]
                            nt_lbl = QLabel(f"Ghi chú ({format_short_time(float(n0.get('timecode') or 0.0))}): {n0.get('text', '')}")
                            nt_lbl.setWordWrap(True)
                            nt_lbl.setStyleSheet(f"color: {STUDIO_TOKENS.warning}; font-size: 11px; border: none;")
                            cl.addWidget(nt_lbl)
                        act_row = QHBoxLayout()
                        act_row.setSpacing(6)
                        act_row.addWidget(StudioButton("Xem nháp", icon_name="eye", compact=True, slot=lambda _=False, d_id=did: self.select_draft(d_id)))
                        act_row.addWidget(StudioButton("Áp dụng", icon_name="check", variant="success", compact=True, slot=lambda _=False, d_id=did: self.approve_draft(d_id)))
                        act_row.addWidget(StudioIconButton("x", tooltip="Bỏ bản nháp này", size=26, icon_size=13, slot=lambda _=False, d_id=did: self.discard_draft(d_id)))
                        act_row.addStretch(1)
                        cl.addLayout(act_row)
                wl.addWidget(card)
            else:
                bubble = QFrame()
                bubble.setStyleSheet(
                    f"QFrame {{ background: {STUDIO_TOKENS.warning_soft}; border: 1px solid {STUDIO_TOKENS.warning}; border-radius: {STUDIO_TOKENS.r_sm}px; }}"
                )
                bl = QVBoxLayout(bubble)
                bl.setContentsMargins(9, 6, 9, 6)
                txt = QLabel(str(m.get("text") or ""))
                txt.setWordWrap(True)
                txt.setStyleSheet(f"color: {STUDIO_TOKENS.warning}; font-size: 11px; border: none;")
                bl.addWidget(txt)
                wl.addWidget(bubble)

            self.chat_lay.insertWidget(self.chat_lay.count() - 1, wrap)

    def _on_draft_switched(self, _idx: int) -> None:
        did = self.draft_combo.currentData() or ""
        if self.project and did != (self.project.get("active_draft_id") or ""):
            self.select_draft(did)

    def select_draft(self, draft_id: str) -> None:
        if not self.project_id:
            return
        run_async(
            lambda: self.api.post("/api/editor/draft-select", {"project_id": self.project_id, "draft_id": draft_id}),
            lambda r: self._apply_project(r.get("project") or {}),
            lambda e: self._notify(str(e), True),
        )

    def approve_active_draft(self) -> None:
        did = str((self.project or {}).get("active_draft_id") or "")
        if did:
            self.approve_draft(did)

    def approve_draft(self, draft_id: str, force: bool = False) -> None:
        if not self.project_id:
            return

        def ok(r):
            if r.get("conflict"):
                ans = QMessageBox.warning(
                    self,
                    "Xung đột phiên bản bản nháp",
                    str(r.get("error") or "Timeline chính đã thay đổi từ lúc AI bắt đầu dựng.")
                    + "\n\nBạn có muốn VẪN ÁP DỤNG bản nháp (ghi đè thay đổi trên timeline chính)?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if ans == QMessageBox.StandardButton.Yes:
                    self.approve_draft(draft_id, force=True)
                elif r.get("project"):
                    self._apply_project(r["project"])
                return
            if r.get("project"):
                self._apply_project(r["project"])
            self._notify("Đã duyệt và áp dụng bản nháp vào timeline chính!")

        run_async(
            lambda: self.api.post("/api/editor/draft-approve", {"project_id": self.project_id, "draft_id": draft_id, "force": force}),
            ok,
            lambda e: self._notify(str(e), True),
        )

    def discard_active_draft(self) -> None:
        did = str((self.project or {}).get("active_draft_id") or "")
        if did:
            self.discard_draft(did)

    def discard_draft(self, draft_id: str) -> None:
        if not self.project_id:
            return
        run_async(
            lambda: self.api.post("/api/editor/draft-discard", {"project_id": self.project_id, "draft_id": draft_id}),
            lambda r: (self._apply_project(r.get("project") or {}), self._notify("Đã bỏ bản nháp, quay lại timeline chính.")),
            lambda e: self._notify(str(e), True),
        )

    # ------------------------------------------------------------------ Timecode Notes
    def quick_add_note_dialog(self) -> None:
        tc_txt = format_short_time(self.playhead)
        txt, ok = QInputDialog.getText(self, f"Ghi chú tại {tc_txt}", f"Nội dung ghi chú tại mốc {tc_txt}:")
        if ok and txt.strip():
            self._submit_note(self.playhead, txt.strip())

    def add_note_from_input(self) -> None:
        txt = self.note_input.text().strip()
        if not txt:
            return
        self.note_input.clear()
        self._submit_note(self.playhead, txt)

    def _submit_note(self, tc: float, text: str) -> None:
        if not self.project_id:
            return
        did = str((self.project or {}).get("active_draft_id") or "")
        run_async(
            lambda: self.api.post("/api/editor/note-add", {"project_id": self.project_id, "timecode": round(tc, 3), "text": text, "draft_id": did}),
            lambda r: (self._apply_project(r.get("project") or {}), self._notify(f"Đã thêm ghi chú tại {format_short_time(tc)}.")),
            lambda e: self._notify(str(e), True),
        )

    def _on_note_clicked(self, note: dict[str, Any]) -> None:
        self._focus_dock("notes")
        self.notes_tabs.setCurrentIndex(0)
        self._notify(f"Ghi chú · {format_short_time(float(note.get('timecode') or 0.0))}: {note.get('text', '')}")

    def _render_notes(self) -> None:
        while self.notes_lay.count() > 1:
            it = self.notes_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        notes = sorted((self.project or {}).get("notes") or [], key=lambda n: float(n.get("timecode") or 0.0))
        for n in notes:
            card = QFrame()
            card.setStyleSheet(
                f"QFrame {{ background: {STUDIO_TOKENS.surface}; border: 1px solid {STUDIO_TOKENS.warning}; border-radius: {STUDIO_TOKENS.r_sm}px; }}"
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(8, 6, 8, 6)
            cl.setSpacing(4)
            top = QHBoxLayout()
            tc = float(n.get("timecode") or 0.0)
            jump = StudioButton(format_short_time(tc), icon_name="bookmark", variant="warning", compact=True, slot=lambda _=False, t=tc: self.seek(t))
            top.addWidget(jump)
            top.addStretch(1)
            chk = StudioCheckbox("Xong", checked=bool(n.get("resolved")))
            chk.toggled.connect(
                lambda v, nid=n["note_id"]: run_async(
                    lambda: self.api.post("/api/editor/note-toggle", {"project_id": self.project_id, "note_id": nid, "resolved": v}),
                    lambda r: self._apply_project(r.get("project") or {}),
                    lambda e: self._notify(str(e), True),
                )
            )
            top.addWidget(chk)
            top.addWidget(
                StudioIconButton(
                    "x",
                    tooltip="Xóa ghi chú",
                    size=22,
                    icon_size=12,
                    slot=lambda _=False, nid=n["note_id"]: run_async(
                        lambda: self.api.post("/api/editor/note-delete", {"project_id": self.project_id, "note_id": nid}),
                        lambda r: self._apply_project(r.get("project") or {}),
                        lambda e: self._notify(str(e), True),
                    ),
                )
            )
            cl.addLayout(top)
            lbl = QLabel(str(n.get("text") or ""))
            lbl.setWordWrap(True)
            lbl.setStyleSheet(f"color: {STUDIO_TOKENS.text_primary}; font-size: 11px; border: none;")
            cl.addWidget(lbl)
            self.notes_lay.insertWidget(self.notes_lay.count() - 1, card)

    # ------------------------------------------------------------------ MP4 Export
    def export_video_dialog(self) -> None:
        if not self.project_id or not self.project:
            return
        default_name = f"{(self.project.get('name') or 'video').replace(' ', '_')}.mp4"
        out_path, _ = QFileDialog.getSaveFileName(self, "Xuất video MP4", default_name, "MP4 Video (*.mp4)")
        if not out_path:
            return
        did = str(self.project.get("active_draft_id") or "")
        res_mode = str(self.export_res_combo.currentData() or "720p")
        self.export_bar_wrap.show()
        self.export_bar.setValue(0)
        self.export_lbl.setText(f"Đang khởi tạo FFmpeg ({res_mode})…")
        self.export_btn.set_loading(True, "Đang xuất…")

        def started(job):
            self._export_job_id = str(job.get("job_id") or "")
            if not self.export_poll_timer.isActive():
                self.export_poll_timer.start()

        def fail(e):
            self.export_btn.set_loading(False)
            self.export_bar_wrap.hide()
            self._notify(str(e), True)

        run_async(
            lambda: self.api.post(
                "/api/editor/export",
                {
                    "project_id": self.project_id,
                    "output_path": out_path,
                    "draft_id": did,
                    "resolution": res_mode,
                },
            ),
            started,
            fail,
        )

    def cancel_export(self) -> None:
        if self._export_job_id:
            run_async(lambda: self.api.post("/api/editor/export-cancel", {"job_id": self._export_job_id}), lambda _r: None, lambda _e: None)

    def _poll_export_job(self) -> None:
        if not self._export_job_id:
            self.export_poll_timer.stop()
            return

        def ok(job):
            self.export_bar.setValue(int(job.get("progress") or 0))
            self.export_lbl.setText(str(job.get("message") or ""))
            st = job.get("status")
            if st != "running":
                self.export_poll_timer.stop()
                self.export_btn.set_loading(False)
                if st == "completed":
                    res = job.get("result") or {}
                    ver = res.get("verification") or {}
                    self.export_bar.set_variant("success")
                    self._notify(
                        f"Xuất MP4 thành công ({res.get('width')}x{res.get('height')}, {res.get('duration', 0):.2f}s, "
                        f"kiểm chứng: {'ĐẠT' if ver.get('passed') else 'Cảnh báo'}) → {res.get('path')}"
                    )
                else:
                    self.export_bar.set_variant("error")
                    self._notify(f"Xuất video thất bại: {job.get('error') or st}", True)

        run_async(lambda: self.api.get(f"/api/editor/export/{self._export_job_id}"), ok, lambda _e: self.export_poll_timer.stop())
