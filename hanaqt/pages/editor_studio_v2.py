"""Phase 12 — HANA AI EDITING STUDIO V2.0 (20-Agent Multi-Agent Visual CapCut Editing Workspace).

Implements all 10 required workspace panels directly inside HanaMedia's PySide6 design system:
1. PROJECT SETUP       (10 source/destination inputs, 1/3/5/10/20 worker selector, aspect/style/FPS, provider routing)
2. LIVE DESKTOP VISION (CapCut status, zoom controls, active action, 20 Virtual Cursor Overlay toggles, cursor monitor)
3. AGENT DASHBOARD     (20 real Agent cards A01–A20 with status, task, progress, model, tokens, error)
4. AGENT CHAT          (20 independent agent conversations + Master Director sharing persistent memory)
5. EDITING TIMELINE    (Frame-accurate planned/completed/pending/failed EDL clips + remaining workload)
6. ACTION QUEUE        (Live action table: Agent ID, Action, Target, Screenshot Rev, Status, Latency, Verification)
7. STYLE LIBRARY       (Create from reference video, feedback update, import/export JSON, preview, version history)
8. QUALITY REPORT      (A19 errors/warnings/repairs, transparent Style Similarity formula, A20 Final Review)
9. SYSTEM MONITOR      (Real CPU, RAM, GPU, API tokens, active workers, mouse lock & Emergency Stop state)
10. CONTROL BAR        (Start, Pause, Resume, Stop, Emergency Stop, Manual Takeover, Retry Failed, Save Checkpoint)
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..api import run_async
from ..cursor_overlay import VirtualCursorOverlay
from ..widgets import StatCard, button, fill, label, note, row, section, stat_row, table


class AgentCardWidget(QFrame):
    """Compact live card for one of the 20 AI Editing Agents (A01–A20)."""

    def __init__(self, agent_id: str, name: str, color: str):
        super().__init__()
        self.agent_id = agent_id
        self.setObjectName("card")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            f"QFrame#card {{ border-left: 4px solid {color}; border-radius: 6px; padding: 6px; }}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(3)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        self.title_lbl = QLabel(f"<b>{agent_id}</b> {name}")
        self.state_lbl = QLabel("QUEUED")
        self.state_lbl.setStyleSheet("font-size: 11px; font-weight: 600; color: #64748B;")
        head.addWidget(self.title_lbl, 1)
        head.addWidget(self.state_lbl, 0)
        lay.addLayout(head)

        self.task_lbl = QLabel("Chờ giao việc...")
        self.task_lbl.setWordWrap(True)
        self.task_lbl.setStyleSheet("font-size: 11px; color: #475569;")
        lay.addWidget(self.task_lbl)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedHeight(8)
        self.progress.setTextVisible(False)
        lay.addWidget(self.progress)

        self.meta_lbl = QLabel("Model: local • Tokens: 0")
        self.meta_lbl.setStyleSheet("font-size: 10px; color: #64748B;")
        lay.addWidget(self.meta_lbl)

        self.err_lbl = QLabel("")
        self.err_lbl.setWordWrap(True)
        self.err_lbl.setStyleSheet("font-size: 10px; color: #DC2626;")
        self.err_lbl.setVisible(False)
        lay.addWidget(self.err_lbl)

    def apply_data(self, data: dict[str, Any]) -> None:
        state = str(data.get("state") or "QUEUED")
        color_map = {
            "COMPLETED": "#16A34A",
            "CONTROLLING": "#EF4444",
            "THINKING": "#6366F1",
            "OBSERVING": "#0EA5E9",
            "PLANNING": "#2563EB",
            "VERIFYING": "#0D9488",
            "RECOVERING": "#D97706",
            "FAILED": "#DC2626",
            "PAUSED": "#64748B",
        }
        st_col = color_map.get(state, "#64748B")
        slot_mark = "●" if data.get("active_slot") else "○"
        self.state_lbl.setText(f"{slot_mark} {state}")
        self.state_lbl.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {st_col};")
        self.task_lbl.setText(str(data.get("current_task") or "Sẵn sàng")[:110])
        self.progress.setValue(int(data.get("progress") or 0))
        self.meta_lbl.setText(
            f"Model: {data.get('model', 'local')} • Tokens: {data.get('tokens_used', 0)} • Actions: {data.get('actions_used', 0)}"
        )
        err = str(data.get("error") or "").strip()
        self.err_lbl.setVisible(bool(err))
        if err:
            self.err_lbl.setText(err[:120])


class StudioV2Workspace(QWidget):
    """Full 10-panel HANA AI EDITING STUDIO V2.0 PySide6 workspace."""

    def __init__(self, window):
        super().__init__()
        self.win = window
        self.api = window.api
        self.toast = window.toast
        self.project_id = ""
        self.current_project: dict[str, Any] | None = None
        self.styles_cache: list[dict[str, Any]] = []
        self._poll_busy = False
        self._visible = False
        self._manual_takeover_state = False

        self.cursor_overlay = VirtualCursorOverlay()
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(1500)
        self.poll_timer.timeout.connect(self._poll_live_state)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        # ---- 10. CONTROL BAR (Always visible at top) ----
        ctrl_box, ctrl_lay = section("HANA AI EDITING STUDIO V2.0 — Control Bar & An toàn vận hành")
        self.project_combo = QComboBox()
        self.project_combo.currentIndexChanged.connect(self._on_project_changed)
        self.worker_combo = QComboBox()
        for cnt in (1, 3, 5, 10, 20):
            self.worker_combo.addItem(f"{cnt} Agent hoạt động", cnt)
        self.worker_combo.setCurrentIndex(2)  # default 5

        self.capcut_exec_chk = QCheckBox("Điều khiển CapCut Desktop thật (Windows)")
        self.capcut_exec_chk.setChecked(False)
        self.overlay_chk = QCheckBox("Hiện 20 Con trỏ AI Overlay")
        self.overlay_chk.toggled.connect(self._toggle_overlay)
        self.capcut_exec_chk.toggled.connect(lambda checked: self.overlay_chk.setChecked(True) if checked and not self.overlay_chk.isChecked() else None)

        ctrl_lay.addWidget(row(
            label("Dự án V2:", "muted", wrap=False),
            self.project_combo,
            self.worker_combo,
            self.capcut_exec_chk,
            self.overlay_chk,
            button("Tải lại", slot=self.refresh_all),
        ))

        self.btn_start = button("Start", primary=True, slot=self._start_run)
        self.btn_pause = button("Pause", slot=self._pause_run)
        self.btn_resume = button("Resume", slot=self._resume_run)
        self.btn_stop = button("Stop", slot=self._stop_run)
        self.btn_estop = button("Emergency Stop", slot=self._emergency_stop)
        self.btn_estop.setStyleSheet("background: #DC2626; color: white; font-weight: 700; padding: 6px 12px; border-radius: 6px;")
        self.btn_reset_estop = button("Reset E-Stop", slot=self._reset_emergency_stop)
        self.btn_takeover = button("Manual Takeover", slot=self._toggle_takeover)
        self.btn_retry = button("Retry Failed Task", slot=self._retry_failed)
        self.btn_checkpoint = button("Save Checkpoint", slot=self._save_checkpoint)
        self.btn_render_local = button("Xuất MP4 + QC", slot=self._render_local)
        ctrl_lay.addWidget(row(
            self.btn_start, self.btn_pause, self.btn_resume, self.btn_stop,
            self.btn_estop, self.btn_reset_estop, self.btn_takeover,
            self.btn_retry, self.btn_checkpoint, self.btn_render_local,
        ))

        self.status_banner = label("Đang khởi tạo HANA AI Editing Studio V2.0...", "small")
        ctrl_lay.addWidget(self.status_banner)
        outer.addWidget(ctrl_box)

        # ---- 9-Section Sub-Tabs (Responsive, zero-freeze layout) ----
        self.subtabs = QTabWidget()
        outer.addWidget(self.subtabs, 1)

        self.subtabs.addTab(self._build_setup_panel(), "1. Project Setup")
        self.subtabs.addTab(self._build_vision_panel(), "2. Live Desktop Vision")
        self.subtabs.addTab(self._build_agents_panel(), "3. Agent Dashboard (20)")
        self.subtabs.addTab(self._build_chat_panel(), "4. Agent Chat (20)")
        self.subtabs.addTab(self._build_timeline_panel(), "5. Editing Timeline")
        self.subtabs.addTab(self._build_action_queue_panel(), "6. Action Queue")
        self.subtabs.addTab(self._build_style_library_panel(), "7. Style Library")
        self.subtabs.addTab(self._build_quality_panel(), "8. Quality Report")
        self.subtabs.addTab(self._build_monitor_panel(), "9. System Monitor")

    def on_show(self) -> None:
        self._visible = True
        self.refresh_all()
        if not self.poll_timer.isActive():
            self.poll_timer.start()

    def on_hide(self) -> None:
        self._visible = False
        self.poll_timer.stop()
        if self.cursor_overlay.isVisible():
            self.cursor_overlay.hide()
            self.overlay_chk.blockSignals(True)
            self.overlay_chk.setChecked(False)
            self.overlay_chk.blockSignals(False)

    # ---------------- Panel Builders ----------------
    def _wrap_scroll(self, content: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setWidget(content)
        return sc

    def _pick_dir(self, edit: QLineEdit, title: str) -> None:
        d = QFileDialog.getExistingDirectory(self, title, edit.text().strip() or "")
        if d:
            edit.setText(d)

    def _pick_file(self, edit: QLineEdit, title: str, flt: str) -> None:
        f, _ = QFileDialog.getOpenFileName(self, title, edit.text().strip() or "", flt)
        if f:
            edit.setText(f)

    def _build_setup_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        box, bl = section("1. Cấu hình dự án & Nguồn đầu vào (ưu tiên lời thoại & nhạc có sẵn — không ép TTS)")
        self.name_in = QLineEdit("Dự án HANA Editing Studio V2")
        self.video_dir_in = QLineEdit()
        self.image_dir_in = QLineEdit()
        self.ref_dir_in = QLineEdit()
        self.voice_dir_in = QLineEdit()
        self.music_dir_in = QLineEdit()
        self.sfx_dir_in = QLineEdit()
        self.script_path_in = QLineEdit()
        self.subtitle_path_in = QLineEdit()
        self.capcut_dest_in = QLineEdit()
        self.export_dest_in = QLineEdit()

        grid = QGridLayout()
        fields = [
            ("Tên dự án:", self.name_in, None),
            ("Video nguồn:", self.video_dir_in, lambda: self._pick_dir(self.video_dir_in, "Chọn thư mục video nguồn")),
            ("Hình ảnh nguồn:", self.image_dir_in, lambda: self._pick_dir(self.image_dir_in, "Chọn thư mục hình ảnh")),
            ("Video mẫu (Style):", self.ref_dir_in, lambda: self._pick_dir(self.ref_dir_in, "Chọn thư mục video mẫu")),
            ("Lời thoại có sẵn:", self.voice_dir_in, lambda: self._pick_dir(self.voice_dir_in, "Chọn thư mục lời thoại (MP3/WAV/M4A/AAC/FLAC)")),
            ("Nhạc nền có sẵn:", self.music_dir_in, lambda: self._pick_dir(self.music_dir_in, "Chọn thư mục nhạc nền")),
            ("Sound Effects (SFX):", self.sfx_dir_in, lambda: self._pick_dir(self.sfx_dir_in, "Chọn thư mục SFX")),
            ("File kịch bản:", self.script_path_in, lambda: self._pick_file(self.script_path_in, "Chọn kịch bản", "Scripts (*.txt *.md *.json *.docx)")),
            ("File phụ đề (SRT/VTT):", self.subtitle_path_in, lambda: self._pick_file(self.subtitle_path_in, "Chọn phụ đề", "Subtitles (*.srt *.vtt)")),
            ("Đích CapCut project:", self.capcut_dest_in, lambda: self._pick_dir(self.capcut_dest_in, "Chọn thư mục dự án CapCut")),
            ("Đích xuất video:", self.export_dest_in, lambda: self._pick_dir(self.export_dest_in, "Chọn thư mục xuất MP4")),
        ]
        for idx, (lbl, edit, fn) in enumerate(fields):
            grid.addWidget(label(lbl, "fieldLabel", wrap=False), idx, 0)
            grid.addWidget(edit, idx, 1)
            if fn:
                grid.addWidget(button("Chọn...", slot=fn), idx, 2)
        grid.setColumnStretch(1, 1)
        bl.addLayout(grid)

        self.script_text_in = QPlainTextEdit()
        self.script_text_in.setFixedHeight(84)
        self.script_text_in.setPlaceholderText("Hoặc dán trực tiếp kịch bản / phân cảnh tại đây...")
        bl.addWidget(self.script_text_in)

        self.aspect_combo = QComboBox()
        for ar in ("16:9", "9:16", "1:1", "21:9"):
            self.aspect_combo.addItem(ar, ar)
        self.style_type_combo = QComboBox()
        for st in ("documentary", "shorts", "long_form", "cinematic", "talking_head", "product", "wildlife", "engineering", "custom"):
            self.style_type_combo.addItem(st, st)
        self.fps_combo = QComboBox()
        for f in ("30", "29.97", "25", "24", "60"):
            self.fps_combo.addItem(f"{f} FPS", f)
        self.target_dur_spin = QDoubleSpinBox()
        self.target_dur_spin.setRange(0.0, 3600.0)
        self.target_dur_spin.setSuffix(" s (0 = tự động)")
        self.style_profile_combo = QComboBox()
        self.style_profile_combo.addItem("Không dùng Style Profile", "")

        bl.addWidget(row(
            label("Tỷ lệ:", "muted", wrap=False), self.aspect_combo,
            label("Thể loại:", "muted", wrap=False), self.style_type_combo,
            label("FPS:", "muted", wrap=False), self.fps_combo,
            label("Thời lượng:", "muted", wrap=False), self.target_dur_spin,
        ))
        bl.addWidget(row(
            label("Style Profile:", "muted", wrap=False), self.style_profile_combo,
            button("Tạo dự án V2 mới", primary=True, slot=self._create_project),
        ))
        lay.addWidget(box)

        # Provider Group Routing
        pbox, pbl = section("Phân tuyến AI Model Provider theo nhóm Agent (dùng KeyVault hiện có)")
        self.routing_combos: dict[str, QComboBox] = {}
        pgrid = QGridLayout()
        providers_list = ["local_deterministic", "gemini_cli", "cli", "gemini", "openai", "claude", "local_vision"]
        groups = [
            ("video_analysis", "Phân tích Video/Audio (A02, A05, A13, A14):"),
            ("planning", "Lập kế hoạch & Kịch bản (A01, A03, A04, A06–A08):"),
            ("desktop_control", "Điều khiển CapCut Visual (A09–A12, A15–A18):"),
            ("verification", "Kiểm định & Thẩm định QC (A19, A20):"),
        ]
        for idx, (gid, glabel) in enumerate(groups):
            cb = QComboBox()
            for p in providers_list:
                cb.addItem(p, p)
            self.routing_combos[gid] = cb
            pgrid.addWidget(label(glabel, "fieldLabel", wrap=False), idx, 0)
            pgrid.addWidget(cb, idx, 1)
        pbl.addLayout(pgrid)
        pbl.addWidget(row(button("Lưu phân tuyến AI Provider", slot=self._save_routing)))
        lay.addWidget(pbox)
        lay.addStretch(1)
        return self._wrap_scroll(w)

    def _build_vision_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        box, bl = section("2. Live Desktop Vision & 20 Virtual AI Cursors")
        self.vision_status_lbl = label("Trạng thái môi trường desktop đang kiểm tra...", "small")
        self.vision_active_action_lbl = label("Thao tác đang thực thi: Chưa có", "small")
        self.zoom_combo = QComboBox()
        for z, sc in (("50%", 0.5), ("75%", 0.75), ("100%", 1.0), ("150%", 1.5)):
            self.zoom_combo.addItem(f"Zoom {z}", sc)
        self.zoom_combo.setCurrentIndex(2)
        self.zoom_combo.currentIndexChanged.connect(lambda _i: self.cursor_overlay.set_scale(float(self.zoom_combo.currentData() or 1.0)))
        self.trails_chk = QCheckBox("Hiện vệt di chuyển con trỏ (Trails)")
        self.trails_chk.setChecked(True)
        self.trails_chk.toggled.connect(self.cursor_overlay.set_trails_enabled)
        self.inactive_chk = QCheckBox("Hiện cả Agent đang chờ (Queued)")
        self.inactive_chk.toggled.connect(self.cursor_overlay.set_show_inactive)

        bl.addWidget(self.vision_status_lbl)
        bl.addWidget(self.vision_active_action_lbl)
        bl.addWidget(row(self.zoom_combo, self.trails_chk, self.inactive_chk))

        self.cursor_tbl = table(["Agent", "Tên vai trò", "Trạng thái", "Tọa độ (x, y)", "Mouse Lock", "Mục tiêu hiện tại"])
        self.cursor_tbl.setMinimumHeight(280)
        bl.addWidget(self.cursor_tbl)
        bl.addWidget(note(
            "Overlay 20 con trỏ dùng chế độ click-through và WDA_EXCLUDEFROMCAPTURE trên Windows nên không chắn chuột thật và không lọt vào ảnh chụp gửi cho AI. "
            "Chỉ duy nhất 1 Agent giữ MouseOwnershipManager khóa chuột vật lý tại một thời điểm.",
            "muted",
            "shield",
        ))
        lay.addWidget(box)
        return self._wrap_scroll(w)

    def _build_agents_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        box, bl = section("3. Agent Dashboard — 20 AI Editing Agents chuyên môn hóa (A01–A20)")
        self.agent_cards: dict[str, AgentCardWidget] = {}
        grid = QGridLayout()
        grid.setSpacing(8)
        from runner.editor.studio_v2 import AGENT_SPECS
        for idx, spec in enumerate(AGENT_SPECS):
            card = AgentCardWidget(spec.agent_id, spec.name, spec.color)
            self.agent_cards[spec.agent_id] = card
            grid.addWidget(card, idx // 4, idx % 4)
        bl.addLayout(grid)
        lay.addWidget(box)
        return self._wrap_scroll(w)

    def _build_chat_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        box, bl = section("4. Agent Chat — 20 luồng hội thoại độc lập dùng chung bộ nhớ dự án")
        self.chat_agent_combo = QComboBox()
        from runner.editor.studio_v2 import AGENT_SPECS
        for spec in AGENT_SPECS:
            self.chat_agent_combo.addItem(f"{spec.agent_id} — {spec.name}", spec.agent_id)
        self.chat_agent_combo.currentIndexChanged.connect(self._load_chat)
        bl.addWidget(row(
            label("Chọn Agent:", "muted", wrap=False),
            self.chat_agent_combo,
            button("Tải lịch sử chat", slot=self._load_chat),
        ))
        self.chat_log = QPlainTextEdit()
        self.chat_log.setReadOnly(True)
        self.chat_log.setMinimumHeight(260)
        bl.addWidget(self.chat_log)
        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText("Nhập chỉ đạo cho Agent đã chọn (hoặc A01 Master Director)...")
        self.chat_input.returnPressed.connect(self._send_chat)
        bl.addWidget(row(self.chat_input, button("Gửi chỉ đạo", primary=True, slot=self._send_chat)))
        lay.addWidget(box)
        return self._wrap_scroll(w)

    def _build_timeline_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        box, bl = section("5. Editing Timeline — EDL chính xác từng Frame (Fraction, không trôi float)")
        self.timeline_summary_lbl = label("Chưa lập kế hoạch timeline.", "small")
        bl.addWidget(self.timeline_summary_lbl)
        self.timeline_tbl = table([
            "Clip ID", "Track", "Scene", "Timecode In–Out", "Frames", "Speed", "Transition", "Agent", "Trạng thái", "Confidence",
        ])
        self.timeline_tbl.setMinimumHeight(300)
        bl.addWidget(self.timeline_tbl)
        lay.addWidget(box)
        return self._wrap_scroll(w)

    def _build_action_queue_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        box, bl = section("6. Action Queue — Chuỗi thao tác Visual Computer Use & Kết quả xác minh")
        self.action_tbl = table(["Action ID", "Agent", "Action", "Target Window", "Rev", "Status", "Latency (ms)", "Verification"])
        self.action_tbl.setMinimumHeight(300)
        bl.addWidget(self.action_tbl)
        lay.addWidget(box)
        return self._wrap_scroll(w)

    def _build_style_library_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        box, bl = section("7. Style Library — Học phong cách từ Video mẫu & Quản lý phiên bản")
        self.style_name_in = QLineEdit("Phong cách dựng mới")
        self.style_ref_in = QLineEdit()
        self.style_ref_in.setPlaceholderText("Đường dẫn file video mẫu (.mp4, .mov, .mkv)...")
        bl.addWidget(row(
            self.style_name_in,
            self.style_ref_in,
            button("Chọn video mẫu...", slot=lambda: self._pick_file(self.style_ref_in, "Chọn video mẫu", "Videos (*.mp4 *.mov *.mkv *.webm)")),
            button("Học Style mới", primary=True, slot=self._learn_style),
        ))
        bl.addWidget(row(
            button("Cập nhật Feedback", slot=self._feedback_style),
            button("Import JSON", slot=self._import_style),
            button("Export JSON", slot=self._export_style),
            button("Tải lại thư viện", slot=self._load_styles),
        ))
        self.style_tbl = table(["Style ID", "Tên phong cách", "Version", "Tỷ lệ", "Số video mẫu", "Cuts/phút"])
        self.style_tbl.setMinimumHeight(160)
        self.style_tbl.itemSelectionChanged.connect(self._preview_selected_style)
        bl.addWidget(self.style_tbl)
        self.style_preview = QPlainTextEdit()
        self.style_preview.setReadOnly(True)
        self.style_preview.setFixedHeight(170)
        bl.addWidget(self.style_preview)
        lay.addWidget(box)
        return self._wrap_scroll(w)

    def _build_quality_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        box, bl = section("8. Quality Report — A19 Quality Inspector & A20 Final Reviewer")
        self.qc_summary_lbl = label("Chưa có báo cáo kiểm định A19/A20.", "small")
        bl.addWidget(self.qc_summary_lbl)
        self.qc_detail = QPlainTextEdit()
        self.qc_detail.setReadOnly(True)
        self.qc_detail.setMinimumHeight(300)
        bl.addWidget(self.qc_detail)
        lay.addWidget(box)
        return self._wrap_scroll(w)

    def _build_monitor_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        box, bl = section("9. System Monitor — Tài nguyên máy, API Usage, Workers & Độ trễ thực tế")
        self.st_cpu = StatCard("cpu", "CPU", "0%")
        self.st_ram = StatCard("layers", "RAM", "0 MB")
        self.st_gpu = StatCard("sparkles", "GPU Encoder", "Auto")
        self.st_workers = StatCard("users", "Active Workers", "0")
        bl.addWidget(stat_row(self.st_cpu, self.st_ram, self.st_gpu, self.st_workers))
        self.monitor_detail = QPlainTextEdit()
        self.monitor_detail.setReadOnly(True)
        self.monitor_detail.setMinimumHeight(240)
        bl.addWidget(self.monitor_detail)
        lay.addWidget(box)
        return self._wrap_scroll(w)

    # ---------------- Backend Wiring ----------------
    def _current_setup_config(self) -> dict[str, Any]:
        return {
            "video_dir": self.video_dir_in.text().strip(),
            "image_dir": self.image_dir_in.text().strip(),
            "reference_dir": self.ref_dir_in.text().strip(),
            "voice_dir": self.voice_dir_in.text().strip(),
            "music_dir": self.music_dir_in.text().strip(),
            "sfx_dir": self.sfx_dir_in.text().strip(),
            "script_path": self.script_path_in.text().strip(),
            "script_text": self.script_text_in.toPlainText().strip(),
            "subtitle_path": self.subtitle_path_in.text().strip(),
            "capcut_destination": self.capcut_dest_in.text().strip(),
            "output_dir": self.export_dest_in.text().strip(),
            "aspect_ratio": self.aspect_combo.currentData() or "16:9",
            "video_style": self.style_type_combo.currentData() or "documentary",
            "fps": self.fps_combo.currentData() or "30",
            "target_duration": self.target_dur_spin.value() or None,
            "style_id": self.style_profile_combo.currentData() or "",
        }

    def refresh_all(self) -> None:
        self._load_projects()
        self._load_styles()
        self._load_providers()
        self._refresh_monitor()

    def _load_projects(self) -> None:
        def done(res):
            projs = list((res or {}).get("projects") or [])
            st = (res or {}).get("status") or {}
            env = st.get("desktop_env") or {}
            capcut_detected = bool(env.get("capcut_detected"))
            mode_hint = (
                "Sẵn sàng điều khiển trực tiếp"
                if (capcut_detected and self.capcut_exec_chk.isChecked())
                else ("Đã mở CapCut — hãy tick «Điều khiển CapCut Desktop thật (Windows)» để thao tác trực tiếp" if capcut_detected else "Chưa phát hiện CapCut (chạy chế độ lập kế hoạch)")
            )
            self.vision_status_lbl.setText(
                f"Môi trường Desktop: {env.get('status', 'UNKNOWN')} | OS: {env.get('platform', '')} | {mode_hint}"
            )
            self.project_combo.blockSignals(True)
            self.project_combo.clear()
            for p in projs:
                self.project_combo.addItem(f"{p.get('name')} ({p.get('status')} • {p.get('active_agent_count')}A)", p.get("project_id"))
            if self.project_id:
                idx = self.project_combo.findData(self.project_id)
                if idx >= 0:
                    self.project_combo.setCurrentIndex(idx)
            elif projs:
                self.project_id = projs[0]["project_id"]
            self.project_combo.blockSignals(False)
            if self.project_id:
                self._fetch_project(self.project_id)
        run_async(lambda: self.api.get("/api/editor/v2/projects"), done, lambda e: self.toast(str(e), True))

    def _on_project_changed(self, idx: int) -> None:
        pid = self.project_combo.itemData(idx)
        if pid and pid != self.project_id:
            self.project_id = pid
            self._fetch_project(pid)

    def _create_project(self) -> None:
        payload = {
            "name": self.name_in.text().strip() or "HANA AI Editing Studio Project",
            "active_agent_count": int(self.worker_combo.currentData() or 5),
            "config": self._current_setup_config(),
        }
        def ok(proj):
            self.project_id = proj["project_id"]
            self._apply_project(proj)
            self._load_projects()
            self.toast(f"Đã tạo dự án V2 '{proj['name']}' với 20 Agent sẵn sàng.")
        run_async(lambda: self.api.post("/api/editor/v2/create", payload), ok, lambda e: self.toast(str(e), True))

    def _fetch_project(self, pid: str) -> None:
        run_async(lambda: self.api.get(f"/api/editor/v2/project/{pid}"), self._apply_project, lambda e: self.toast(str(e), True))

    def _apply_project(self, proj: dict[str, Any]) -> None:
        self.current_project = proj
        st = proj.get("state") or {}
        estop = (proj.get("emergency_stop") or {}).get("stopped", False)
        self._manual_takeover_state = bool(proj.get("manual_takeover", False))
        self.btn_takeover.setText("Release Takeover" if self._manual_takeover_state else "Manual Takeover")
        self.status_banner.setText(
            f"Dự án: {proj.get('name')} | Trạng thái: {proj.get('status')} | Workers: {proj.get('active_agent_count')} | "
            f"Emergency Stop: {'BẬT' if estop else 'Tắt'} | Takeover: {'BẬT' if self._manual_takeover_state else 'Tắt'}"
        )

        # 3. Update 20 Agent cards
        for ag in proj.get("agents") or []:
            card = self.agent_cards.get(ag["agent_id"])
            if card:
                card.apply_data(ag)

        # 2. Update Virtual Cursors + Overlay
        cursors = proj.get("cursors") or []
        self.cursor_overlay.update_cursors(cursors)
        active_c = [c for c in cursors if c.get("active") or c.get("has_mouse_lock")]
        if active_c:
            self.vision_active_action_lbl.setText(
                "Thao tác đang chạy: " + " | ".join(f"{c['agent_id']} [{c['state']}] {c.get('target_label', '')}" for c in active_c[:3])
            )
        fill(self.cursor_tbl, [
            [
                c.get("agent_id", ""),
                c.get("name", ""),
                c.get("state", ""),
                f"({c.get('x', 0)}, {c.get('y', 0)})",
                "LOCKED" if c.get("has_mouse_lock") else "-",
                c.get("target_label", ""),
            ]
            for c in cursors
        ])

        # 5. Update Editing Timeline
        edl = st.get("edl") or {}
        clips = edl.get("clips") or []
        tasks = proj.get("tasks") or []
        done_t = sum(1 for t in tasks if t.get("status") == "COMPLETED")
        fail_t = sum(1 for t in tasks if t.get("status") == "FAILED")
        draft = st.get("capcut_draft") or {}
        draft_txt = f" | CapCut Draft: {draft.get('draft_dir')}" if draft.get("draft_dir") else ""
        self.timeline_summary_lbl.setText(
            f"EDL: {len(clips)} clips | {edl.get('total_frames', 0)} frames ({edl.get('total_timecode', '00:00:00:00')} @ {edl.get('fps', 30)}fps) | "
            f"Tác vụ hoàn thành: {done_t}/{len(tasks)} | Lỗi: {fail_t}{draft_txt}"
        )
        fill(self.timeline_tbl, [
            [
                c.get("clip_id", ""),
                c.get("target_track", ""),
                c.get("scene_id", ""),
                f"{c.get('timeline_start_tc', c.get('timeline_start', 0))} → {c.get('timeline_end_tc', c.get('timeline_end', 0))}",
                f"{c.get('timeline_start_frame', 0)}–{c.get('timeline_end_frame', 0)}",
                f"{c.get('playback_speed', 1.0)}x",
                c.get("transition", ""),
                c.get("assigned_agent", ""),
                c.get("verification_status", ""),
                f"{float(c.get('confidence') or 0.0):.2f}",
            ]
            for c in clips
        ])

        # 6. Update Action Queue (newest actions on top)
        actions = list(reversed(proj.get("actions") or []))
        fill(self.action_tbl, [
            [
                a.get("action_id", ""),
                a.get("agent_id", ""),
                a.get("action_type", ""),
                a.get("target_window", ""),
                str(a.get("screenshot_rev", 0)),
                a.get("status", ""),
                f"{float(a.get('latency_ms') or 0.0):.1f}",
                json.dumps(a.get("verification") or {}, ensure_ascii=False)[:100],
            ]
            for a in actions
        ])

        # 8. Update Quality Report
        qc = st.get("qc_report")
        rev = st.get("final_review")
        if qc or rev:
            sim = (qc or {}).get("style_similarity") or {}
            self.qc_summary_lbl.setText(
                f"A19: {(qc or {}).get('status', 'N/A')} ({len((qc or {}).get('errors') or [])} lỗi, {len((qc or {}).get('warnings') or [])} cảnh báo) | "
                f"Style Similarity: {sim.get('score')} | A20 Decision: {(rev or {}).get('decision', 'N/A')}"
            )
            self.qc_detail.setPlainText(json.dumps({"A19_quality_report": qc, "A20_final_review": rev}, ensure_ascii=False, indent=2))

    # ---- Control Bar Actions ----
    def _ensure_project(self) -> bool:
        if not self.project_id:
            self.toast("Hãy tạo hoặc chọn một dự án V2 trước.", True)
            return False
        return True

    def _start_run(self) -> None:
        if not self._ensure_project():
            return
        payload = {
            "project_id": self.project_id,
            "active_agent_count": int(self.worker_combo.currentData() or 5),
            "execute_capcut_desktop": self.capcut_exec_chk.isChecked(),
            "background": True,
            "config": self._current_setup_config(),
        }
        run_async(
            lambda: self.api.post("/api/editor/v2/run", payload),
            lambda r: (self.toast("Đã khởi chạy hệ thống Multi-Agent V2." if r.get("ok") else str(r.get("error")), not r.get("ok")), self._fetch_project(self.project_id)),
            lambda e: self.toast(str(e), True),
        )

    def _pause_run(self) -> None:
        if not self._ensure_project():
            return
        run_async(lambda: self.api.post("/api/editor/v2/pause", {"project_id": self.project_id}), lambda _r: (self.toast("Đã tạm dừng."), self._fetch_project(self.project_id)), lambda e: self.toast(str(e), True))

    def _resume_run(self) -> None:
        if not self._ensure_project():
            return
        run_async(lambda: self.api.post("/api/editor/v2/resume", {"project_id": self.project_id}), lambda r: (self.toast("Đã tiếp tục." if r.get("ok") else str(r.get("error")), not r.get("ok")), self._fetch_project(self.project_id)), lambda e: self.toast(str(e), True))

    def _stop_run(self) -> None:
        if not self._ensure_project():
            return
        run_async(lambda: self.api.post("/api/editor/v2/stop", {"project_id": self.project_id}), lambda _r: (self.toast("Đã dừng toàn bộ Agent."), self._fetch_project(self.project_id)), lambda e: self.toast(str(e), True))

    def _emergency_stop(self) -> None:
        run_async(
            lambda: self.api.post("/api/editor/v2/emergency-stop", {"project_id": self.project_id, "reason": "control_bar_button"}),
            lambda _r: (self.toast("EMERGENCY STOP ĐÃ KÍCH HOẠT — Đã nhả phím/chuột & khóa input!", True), self._fetch_project(self.project_id) if self.project_id else None),
            lambda e: self.toast(str(e), True),
        )

    def _reset_emergency_stop(self) -> None:
        run_async(
            lambda: self.api.post("/api/editor/v2/reset-emergency", {"project_id": self.project_id}),
            lambda _r: (self.toast("Đã reset Emergency Stop."), self._fetch_project(self.project_id) if self.project_id else None),
            lambda e: self.toast(str(e), True),
        )

    def _toggle_takeover(self) -> None:
        if not self._ensure_project():
            return
        nxt = not self._manual_takeover_state
        run_async(
            lambda: self.api.post("/api/editor/v2/takeover", {"project_id": self.project_id, "active": nxt}),
            lambda _r: (self.toast("Đã giành quyền chuột thủ công (Agent tạm dừng)." if nxt else "Đã trả lại quyền điều khiển cho Agent."), self._fetch_project(self.project_id)),
            lambda e: self.toast(str(e), True),
        )

    def _retry_failed(self) -> None:
        if not self._ensure_project():
            return
        payload = {
            "project_id": self.project_id,
            "execute_capcut_desktop": self.capcut_exec_chk.isChecked(),
        }
        run_async(
            lambda: self.api.post("/api/editor/v2/retry-failed", payload),
            lambda r: (
                self.toast(
                    f"Đang chạy lại {r.get('reset_count', 0)} tác vụ lỗi." if r.get("ok") else str(r.get("error") or "Không thể chạy lại."),
                    not r.get("ok"),
                ),
                self._fetch_project(self.project_id),
            ),
            lambda e: self.toast(str(e), True),
        )

    def _save_checkpoint(self) -> None:
        if not self._ensure_project():
            return
        lbl, ok = QInputDialog.getText(self, "Lưu Checkpoint", "Nhãn checkpoint:", text="manual_checkpoint")
        if not ok:
            return
        run_async(
            lambda: self.api.post("/api/editor/v2/checkpoint", {"project_id": self.project_id, "label": lbl or "manual_checkpoint"}),
            lambda r: (self.toast(f"Đã lưu checkpoint {r.get('checkpoint_id')}."), self._fetch_project(self.project_id)),
            lambda e: self.toast(str(e), True),
        )

    def _render_local(self) -> None:
        if not self._ensure_project():
            return
        self.toast("Đang xuất MP4 cục bộ bằng FFmpeg & kiểm định A19/A20...")
        run_async(
            lambda: self.api.post("/api/editor/v2/render-local", {"project_id": self.project_id}),
            lambda r: (self.toast(f"Xuất MP4 xong: {r.get('output_path')} | A20: {(r.get('final_review') or {}).get('decision')}"), self._fetch_project(self.project_id)),
            lambda e: self.toast(str(e), True),
        )

    def _toggle_overlay(self, checked: bool) -> None:
        if checked:
            self.cursor_overlay.cover_primary_screen()
            self.cursor_overlay.show()
        else:
            self.cursor_overlay.hide()

    # ---- Chat, Styles, Providers, Monitor ----
    def _load_chat(self) -> None:
        if not self.project_id:
            return
        aid = self.chat_agent_combo.currentData() or "A01"
        def ok(res):
            msgs = (res or {}).get("messages") or []
            lines = [f"[{m.get('sender')}] {m.get('content')}" for m in msgs]
            self.chat_log.setPlainText("\n\n".join(lines) or f"Chưa có tin nhắn với {aid}.")
        run_async(lambda: self.api.get(f"/api/editor/v2/chat/{self.project_id}?agent_id={aid}"), ok, lambda e: self.toast(str(e), True))

    def _send_chat(self) -> None:
        if not self._ensure_project():
            return
        txt = self.chat_input.text().strip()
        if not txt:
            return
        aid = self.chat_agent_combo.currentData() or "A01"
        self.chat_input.clear()
        run_async(
            lambda: self.api.post("/api/editor/v2/chat", {"project_id": self.project_id, "agent_id": aid, "message": txt}),
            lambda _r: self._load_chat(),
            lambda e: self.toast(str(e), True),
        )

    def _load_styles(self) -> None:
        def ok(res):
            self.styles_cache = list((res or {}).get("styles") or [])
            fill(self.style_tbl, [
                [
                    s.get("style_id", ""),
                    s.get("style_name", ""),
                    s.get("version", ""),
                    s.get("aspect_ratio", ""),
                    str(len(s.get("reference_videos") or [])),
                    str((s.get("shot_duration_statistics") or {}).get("cuts_per_minute", "")),
                ]
                for s in self.styles_cache
            ])
            cur = self.style_profile_combo.currentData()
            self.style_profile_combo.blockSignals(True)
            self.style_profile_combo.clear()
            self.style_profile_combo.addItem("Không dùng Style Profile", "")
            for s in self.styles_cache:
                self.style_profile_combo.addItem(f"{s['style_name']} (v{s['version']})", s["style_id"])
            idx = self.style_profile_combo.findData(cur)
            if idx >= 0:
                self.style_profile_combo.setCurrentIndex(idx)
            self.style_profile_combo.blockSignals(False)
        run_async(lambda: self.api.get("/api/editor/v2/styles"), ok, lambda e: self.toast(str(e), True))

    def _preview_selected_style(self) -> None:
        r = self.style_tbl.currentRow()
        if 0 <= r < len(self.styles_cache):
            self.style_preview.setPlainText(json.dumps(self.styles_cache[r], ensure_ascii=False, indent=2))

    def _learn_style(self) -> None:
        ref = self.style_ref_in.text().strip()
        if not ref:
            self.toast("Chọn ít nhất 1 file video mẫu để học phong cách.", True)
            return
        name = self.style_name_in.text().strip() or "Custom Style"
        run_async(
            lambda: self.api.post("/api/editor/v2/learn-style", {"style_name": name, "reference_videos": [ref]}),
            lambda s: (self.toast(f"Đã học Style Profile '{s['style_name']}' v{s['version']}."), self._load_styles()),
            lambda e: self.toast(str(e), True),
        )

    def _feedback_style(self) -> None:
        r = self.style_tbl.currentRow()
        if not (0 <= r < len(self.styles_cache)):
            self.toast("Chọn một Style Profile trong bảng để gửi feedback.", True)
            return
        sid = self.styles_cache[r]["style_id"]
        note_txt, ok = QInputDialog.getText(self, "Feedback Style Profile", "Ghi chú điều chỉnh (vd: cắt nhanh hơn, ít chuyển cảnh):")
        if not ok or not note_txt.strip():
            return
        run_async(
            lambda: self.api.post("/api/editor/v2/feedback-style", {
                "style_id": sid,
                "feedback": {"pacing_rules": {"user_preference": note_txt.strip()}, "note": note_txt.strip()},
            }),
            lambda s: (self.toast(f"Đã cập nhật Style lên v{s['version']}."), self._load_styles()),
            lambda e: self.toast(str(e), True),
        )

    def _import_style(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Import Style Profile JSON", "", "JSON (*.json)")
        if not f:
            return
        try:
            data = json.loads(Path(f).read_text(encoding="utf-8"))
        except Exception as exc:
            self.toast(f"File JSON không hợp lệ: {exc}", True)
            return
        run_async(
            lambda: self.api.post("/api/editor/v2/import-style", {"profile": data}),
            lambda s: (self.toast(f"Đã nhập Style '{s['style_name']}'."), self._load_styles()),
            lambda e: self.toast(str(e), True),
        )

    def _export_style(self) -> None:
        r = self.style_tbl.currentRow()
        if not (0 <= r < len(self.styles_cache)):
            self.toast("Chọn một Style Profile để xuất JSON.", True)
            return
        out, _ = QFileDialog.getSaveFileName(self, "Export Style Profile JSON", f"{self.styles_cache[r]['style_id']}.json", "JSON (*.json)")
        if not out:
            return
        Path(out).write_text(json.dumps(self.styles_cache[r], ensure_ascii=False, indent=2), encoding="utf-8")
        self.toast(f"Đã xuất Style Profile ra {out}.")

    def _load_providers(self) -> None:
        def ok(res):
            routing = (res or {}).get("routing") or {}
            for gid, cb in self.routing_combos.items():
                idx = cb.findData(routing.get(gid))
                if idx >= 0:
                    cb.setCurrentIndex(idx)
        run_async(lambda: self.api.get("/api/editor/v2/providers"), ok, lambda _e: None)

    def _save_routing(self) -> None:
        routing = {gid: cb.currentData() for gid, cb in self.routing_combos.items()}
        run_async(
            lambda: self.api.post("/api/editor/v2/providers-routing", {"routing": routing}),
            lambda _r: self.toast("Đã lưu phân tuyến AI Provider cho 4 nhóm Agent."),
            lambda e: self.toast(str(e), True),
        )

    def _refresh_monitor(self) -> None:
        q = f"?project_id={self.project_id}" if self.project_id else ""
        def ok(m):
            self.st_cpu.set(f"{m.get('cpu_percent', 0)}% ({m.get('cpu_cores', 1)}c)")
            self.st_ram.set(f"{m.get('ram_used_mb', 0):.0f}/{m.get('ram_total_mb', 0):.0f} MB")
            self.st_gpu.set(str(m.get("gpu_name", "CPU")))
            self.st_workers.set(f"{m.get('active_workers', 0)} / {m.get('tokens_total', 0)} tok")
            self.monitor_detail.setPlainText(json.dumps(m, ensure_ascii=False, indent=2))
        run_async(lambda: self.api.get(f"/api/editor/v2/monitor{q}"), ok, lambda _e: None)

    def _poll_live_state(self) -> None:
        if not self._visible or self._poll_busy:
            return
        self._poll_busy = True
        pid = self.project_id
        def done(_=None):
            self._poll_busy = False
        if pid:
            run_async(
                lambda: self.api.get(f"/api/editor/v2/project/{pid}"),
                lambda p: (self._apply_project(p), self._refresh_monitor(), done()),
                lambda _e: done(),
            )
        else:
            self._refresh_monitor()
            done()
