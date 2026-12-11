"""AI Video Editor — PySide6 Desktop UI.

Cho phép người dùng:
1. Chọn nguồn đầu vào có sẵn (không bắt buộc TTS hay AI Music):
   - Kịch bản (TXT, MD, JSON, DOCX, hoặc dán trực tiếp từ Clipboard / ChatGPT)
   - Thư mục Video nguồn (MP4, MOV, MKV, WEBM)
   - Thư mục Lời thoại có sẵn (WAV, MP3, M4A, FLAC, AAC, OGG)
   - Thư mục Nhạc nền có sẵn
   - Thư mục SFX tùy chọn & Thư mục Xuất video
2. Phân tích thực tế lời thoại, nhạc nền, kho video & đối chiếu kịch bản–thoại.
3. Lập kế hoạch dựng (Edit Decision List) theo 5 chế độ + preset Muse/Flow-Veo/Custom.
4. Chỉnh sửa thủ công Multitrack Timeline (V1–V3, A1–A4): Trim, Split, Replace, Reorder, Delete, Mute/Solo/Volume, Undo/Redo, xuất OTIO JSON.
5. Hòa âm tự động (ducking, -14 LUFS two-pass) & Render FFmpeg nền với tiến độ, hủy và báo cáo QC 4 lớp.
6. Nhờ Agent CLI (Codex / Claude Code) sửa timeline bằng lời: Agent ghi edit_ops.json, app kiểm tra rồi áp (1 bước Undo).
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QInputDialog,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..api import run_async
from ..base import Page, scroll_page
from ..widgets import StatCard, button, fill, label, note, page_header, row, section, stat_row, table
from .editor_studio_v2 import StudioV2Workspace


class EditorPage(Page):
    key = "editor"
    title = "AI Video Editor"

    def __init__(self, window):
        super().__init__(window)
        self.project_id = ""
        self.project_data = None
        self.render_job_id = ""
        self._poll_busy = False

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(1200)
        self.poll_timer.timeout.connect(self._poll_render)
        self.agent_timer = QTimer(self)
        self.agent_timer.setInterval(1500)
        self.agent_timer.timeout.connect(self._poll_agent)
        self._agent_busy = False
        self._agent_last_state = "idle"

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(16, 12, 16, 12)
        root_lay.setSpacing(10)
        root_lay.addWidget(page_header(
            "HANA AI Editing Studio",
            "Hệ thống dựng phim 20 AI Agent chuyên môn hóa (Visual CapCut V2.0) & Trình dựng FFmpeg đa track cục bộ.",
        ))

        self.workspace_tabs = QTabWidget()
        root_lay.addWidget(self.workspace_tabs, 1)

        # Tab 0: HANA AI EDITING STUDIO V2.0 (20 Agents + Visual Computer Use + Style Library)
        self.studio_v2 = StudioV2Workspace(window)
        self.workspace_tabs.addTab(self.studio_v2, "HANA AI EDITING STUDIO V2.0 (20 Agents)")

        # Tab 1: Local FFmpeg Editor (existing full multitrack local pipeline preserved 100%)
        classic_host = QWidget()
        self.workspace_tabs.addTab(classic_host, "Local FFmpeg Editor (Đa track)")
        lay = scroll_page(classic_host)

        self.stat_scenes = StatCard("file", "Cảnh kịch bản", "0")
        self.stat_videos = StatCard("film", "Video nguồn", "0")
        self.stat_voices = StatCard("mic", "File lời thoại", "0")
        self.stat_music = StatCard("sparkles", "Nhạc nền", "0")
        lay.addWidget(stat_row(self.stat_scenes, self.stat_videos, self.stat_voices, self.stat_music))

        # --- 1. Dự án & Đầu vào (không bắt buộc TTS / AI Music) ---
        box_in, bl_in = section("1. Nguồn đầu vào dự án (dùng trực tiếp thoại & nhạc có sẵn)")
        self.project_combo = QComboBox()
        self.project_combo.currentIndexChanged.connect(self._on_project_selected)
        self.name_in = QLineEdit("Dự án dựng phim AI")
        self.name_in.setPlaceholderText("Tên dự án mới...")
        bl_in.addWidget(row(
            label("Dự án:", "muted", wrap=False),
            self.project_combo,
            self.name_in,
            button("Tạo dự án mới", primary=True, slot=self._create_project),
            button("Tải lại", slot=self._load_projects),
        ))

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.script_path_in = QLineEdit()
        self.script_path_in.setPlaceholderText("File kịch bản (.txt, .md, .json, .docx) hoặc để trống và dán bên dưới")
        self.video_dir_in = QLineEdit()
        self.video_dir_in.setPlaceholderText("Thư mục chứa video nguồn (MP4, MOV, MKV, WEBM)")
        self.voice_dir_in = QLineEdit()
        self.voice_dir_in.setPlaceholderText("Thư mục lời thoại có sẵn (WAV, MP3, M4A, FLAC, AAC, OGG — không bắt buộc TTS)")
        self.music_dir_in = QLineEdit()
        self.music_dir_in.setPlaceholderText("Thư mục nhạc nền có sẵn (tùy chọn — không tự tải nhạc mạng)")
        self.sfx_dir_in = QLineEdit()
        self.sfx_dir_in.setPlaceholderText("Thư mục hiệu ứng âm thanh SFX (tùy chọn)")
        self.out_dir_in = QLineEdit()
        self.out_dir_in.setPlaceholderText("Thư mục xuất video thành phẩm (không bao giờ ghi đè file nguồn)")

        rows_spec = [
            ("Kịch bản (File):", self.script_path_in, lambda: self._pick_file(self.script_path_in, "Chọn file kịch bản", "Scripts (*.txt *.md *.json *.docx)")),
            ("Thư mục Video:", self.video_dir_in, lambda: self._pick_dir(self.video_dir_in, "Chọn thư mục video nguồn")),
            ("Thư mục Lời thoại:", self.voice_dir_in, lambda: self._pick_dir(self.voice_dir_in, "Chọn thư mục lời thoại có sẵn")),
            ("Thư mục Nhạc nền:", self.music_dir_in, lambda: self._pick_dir(self.music_dir_in, "Chọn thư mục nhạc nền có sẵn")),
            ("Thư mục SFX (tùy chọn):", self.sfx_dir_in, lambda: self._pick_dir(self.sfx_dir_in, "Chọn thư mục SFX")),
            ("Thư mục Xuất:", self.out_dir_in, lambda: self._pick_dir(self.out_dir_in, "Chọn thư mục xuất video")),
        ]
        for idx, (lbl_txt, edit, picker) in enumerate(rows_spec):
            grid.addWidget(label(lbl_txt, "fieldLabel", wrap=False), idx, 0)
            grid.addWidget(edit, idx, 1)
            grid.addWidget(button("Chọn...", slot=picker), idx, 2)
        grid.setColumnStretch(1, 1)
        bl_in.addLayout(grid)

        self.script_text_in = QPlainTextEdit()
        self.script_text_in.setFixedHeight(88)
        self.script_text_in.setPlaceholderText("Hoặc dán trực tiếp kịch bản / kịch bản ChatGPT tại đây (mỗi đoạn hoặc mỗi dòng là 1 cảnh)...")
        bl_in.addWidget(self.script_text_in)

        self.use_asr_chk = QCheckBox("Dùng nhận diện thoại cục bộ (nếu cài Whisper/sidecar SRT)")
        self.use_asr_chk.setChecked(True)
        self.detect_shots_chk = QCheckBox("Dò ranh giới shot trong video nguồn")
        self.detect_shots_chk.setChecked(True)
        bl_in.addWidget(row(
            self.use_asr_chk,
            self.detect_shots_chk,
            button("Phân tích & Đối chiếu Kịch bản–Thoại", primary=True, slot=self._run_scan_and_analyze),
        ))
        self.analysis_summary = label("Chưa chạy phân tích nguồn.", "small")
        bl_in.addWidget(self.analysis_summary)
        lay.addWidget(box_in)

        # --- 2. Chế độ dựng & EDL ---
        box_plan, bl_plan = section("2. AI Editing Agent — Chế độ dựng & Edit Decision List (EDL)")
        self.mode_combo = QComboBox()
        for code, title in (
            ("documentary", "Mode 5 — Documentary Editing (Hard Cut mặc định)"),
            ("strict_script", "Mode 1 — Strict Script Editing (Giữ thứ tự & khóa timeline)"),
            ("voice_driven", "Mode 2 — Voice-driven Editing (Cắt theo lời thoại)"),
            ("music_driven", "Mode 3 — Music-driven Editing (Cắt theo nhịp nhạc)"),
            ("hybrid", "Mode 4 — Hybrid Editing (Thoại + Nhịp nhạc)"),
        ):
            self.mode_combo.addItem(title, code)
        self.preset_combo = QComboBox()
        for code, title in (
            ("custom", "Custom (theo thời lượng thực tế FFprobe)"),
            ("muse", "Muse (clip 10s → dùng 8s đầu)"),
            ("flow_veo", "Google Flow / Veo (clip 8s)"),
        ):
            self.preset_combo.addItem(title, code)
        self.orig_audio_combo = QComboBox()
        for code, title in (
            ("mute", "Âm thanh gốc video: Tắt"),
            ("ambient", "Âm thanh gốc video: Nền nhẹ (-18 dB)"),
            ("reduce", "Âm thanh gốc video: Giảm (-12 dB)"),
            ("keep", "Âm thanh gốc video: Giữ nguyên"),
        ):
            self.orig_audio_combo.addItem(title, code)

        self.lock_dur_chk = QCheckBox("Khóa tổng thời lượng dự án")
        self.allow_trans_chk = QCheckBox("Cho phép chuyển cảnh mờ qua đen")
        self.allow_freeze_chk = QCheckBox("Cho phép Freeze Frame cuối clip")
        self.allow_speed_chk = QCheckBox("Cho phép điều chỉnh tốc độ nhẹ")
        self.allow_reuse_chk = QCheckBox("Cho phép dùng lại clip nếu thiếu")

        self.ducking_spin = QDoubleSpinBox()
        self.ducking_spin.setRange(-30.0, 0.0)
        self.ducking_spin.setValue(-12.0)
        self.ducking_spin.setSuffix(" dB")

        bl_plan.addWidget(row(self.mode_combo, self.preset_combo, self.orig_audio_combo))
        bl_plan.addWidget(row(
            self.lock_dur_chk,
            self.allow_trans_chk,
            self.allow_freeze_chk,
            self.allow_speed_chk,
            self.allow_reuse_chk,
            label("Ducking:", "muted", wrap=False),
            self.ducking_spin,
            button("Lập kế hoạch dựng & Tạo Timeline", primary=True, slot=self._run_build_plan),
        ))

        self.edl_table = table(
            ["EDL", "Cảnh", "Track", "Trạng thái", "Clip nguồn", "In→Out", "Timeline", "Chuyển cảnh", "Điểm", "Lý do chọn"],
            stretch_col=9,
        )
        self.edl_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.edl_table.setMinimumHeight(200)
        bl_plan.addWidget(self.edl_table)
        lay.addWidget(box_plan)

        # --- 3. Multitrack Timeline thủ công (V1–V3, A1–A4) ---
        box_tl, bl_tl = section("3. Multitrack Timeline (V1 Main · V2 B-roll · V3 Overlay · A1 Voice · A2 Music · A3 Orig · A4 SFX)")
        self.tl_table = table(
            ["Track", "Clip ID", "Cảnh", "Nguồn", "Source In→Out", "Timeline In→Out", "Trạng thái"],
            stretch_col=3,
        )
        self.tl_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tl_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tl_table.setMinimumHeight(210)
        self._tl_rows = []

        self.track_ctrl_combo = QComboBox()
        for tid in ("V1", "V2", "V3", "A1", "A2", "A3", "A4"):
            self.track_ctrl_combo.addItem(tid, tid)
        bl_tl.addWidget(row(
            button("Trim Clip", slot=self._tl_trim),
            button("Split Clip", slot=self._tl_split),
            button("Replace Clip", slot=self._tl_replace),
            button("Ripple Delete", slot=self._tl_delete),
            button("Cảnh ▲", slot=lambda: self._tl_move_scene(-1)),
            button("Cảnh ▼", slot=lambda: self._tl_move_scene(1)),
            button("Xóa cả cảnh", slot=self._tl_delete_scene),
            button("Mờ qua đen", slot=self._tl_dip),
        ))
        bl_tl.addWidget(row(
            button("Undo", slot=lambda: self._tl_op("undo", {})),
            button("Redo", slot=lambda: self._tl_op("redo", {})),
            label("Track:", "muted", wrap=False),
            self.track_ctrl_combo,
            button("Mute/Unmute", slot=self._tl_toggle_mute),
            button("Xuất OTIO JSON", slot=self._export_otio),
        ))
        bl_tl.addWidget(self.tl_table)
        lay.addWidget(box_tl)

        # --- 4. Render FFmpeg & Kiểm soát chất lượng 4 lớp (QC) ---
        box_rnd, bl_rnd = section("4. Xuất video FFmpeg (-14 LUFS Two-Pass) & Kiểm soát chất lượng 4 lớp (QC)")
        self.out_name_in = QLineEdit("final_edit.mp4")
        self.res_combo = QComboBox()
        for r in ("720p", "1080p", "2k", "4k"):
            self.res_combo.addItem(r.upper(), r)
        self.res_combo.setCurrentIndex(1)
        self.aspect_combo = QComboBox()
        for ar in ("16:9", "9:16", "1:1", "21:9"):
            self.aspect_combo.addItem(ar, ar)
        self.codec_combo = QComboBox()
        self.codec_combo.addItem("H.264 (MP4)", "h264")
        self.codec_combo.addItem("H.265 (HEVC)", "h265")
        self.hw_chk = QCheckBox("Hardware Encoder (nếu máy hỗ trợ)")
        self.denoise_chk = QCheckBox("Lọc nhiễu lời thoại (afftdn)")
        self.lufs_spin = QDoubleSpinBox()
        self.lufs_spin.setRange(-24.0, -8.0)
        self.lufs_spin.setValue(-14.0)
        self.lufs_spin.setSuffix(" LUFS")

        bl_rnd.addWidget(row(
            label("Tên file:", "muted", wrap=False),
            self.out_name_in,
            self.res_combo,
            self.aspect_combo,
            self.codec_combo,
            self.lufs_spin,
        ))
        bl_rnd.addWidget(row(
            self.hw_chk,
            self.denoise_chk,
            button("Bắt đầu Render Nền", primary=True, slot=self._start_render),
            button("Hủy Render", slot=self._cancel_render),
            button("Chạy QC lại", slot=self._run_qc_only),
        ))
        self.render_bar = QProgressBar()
        self.render_bar.setRange(0, 100)
        self.render_bar.setValue(0)
        self.render_status = label("Sẵn sàng xuất video.", "small")
        bl_rnd.addWidget(self.render_bar)
        bl_rnd.addWidget(self.render_status)

        self.qc_box = QPlainTextEdit()
        self.qc_box.setReadOnly(True)
        self.qc_box.setFixedHeight(140)
        self.qc_box.setPlaceholderText("Báo cáo QC 4 lớp (Visual, Narrative, Audio, Export) sẽ hiển thị sau khi render...")
        bl_rnd.addWidget(self.qc_box)
        bl_rnd.addWidget(note(
            "AI Video Editor không bao giờ ghi đè file gốc, không tự động chi tiêu quota tạo video/TTS/nhạc khi chưa được phép, và không chạy lệnh shell tùy ý.",
            "muted",
            "shield",
        ))
        lay.addWidget(box_rnd)

        # --- 5. Sửa bằng AI Agent (Codex / Claude Code / Gemini CLI) ---
        box_ag, bl_ag = section("5. Sửa video bằng AI Agent (Codex / Claude Code / Gemini CLI)")
        bl_ag.addWidget(note(
            "Gõ yêu cầu bằng lời (vd: «thay clip cảnh 3 bằng cảnh có con hổ, bỏ cảnh 7, nhạc nhỏ lại»). Agent đọc kịch bản, "
            "thoại, kho video và timeline rồi ghi danh sách thao tác; app kiểm tra và áp lên timeline (bấm Undo để hoàn tác). "
            "Agent không được sửa file gốc hay tự render.",
            "muted",
            "sparkles",
        ))
        self.agent_engine_combo = QComboBox()
        self.agent_engine_combo.addItem("Codex CLI", "codex")
        self.agent_engine_combo.addItem("Claude Code", "claude")
        self.agent_engine_combo.addItem("Gemini CLI", "gemini")
        self.agent_auto_chk = QCheckBox("Tự áp dụng khi Agent xong")
        self.agent_auto_chk.setChecked(True)
        self.agent_req_in = QPlainTextEdit()
        self.agent_req_in.setFixedHeight(72)
        self.agent_req_in.setPlaceholderText("Yêu cầu sửa video cho Agent...")
        bl_ag.addWidget(self.agent_req_in)
        bl_ag.addWidget(row(
            self.agent_engine_combo,
            self.agent_auto_chk,
            button("Chạy Agent sửa video", primary=True, slot=self._agent_run),
            button("Dừng", slot=self._agent_stop),
            button("Áp dụng đề xuất", slot=self._agent_apply),
        ))
        bl_ag.addWidget(row(
            button("Chép lệnh chạy tay (terminal)", slot=self._agent_copy_command),
            button("Áp dụng edit_ops.json", slot=self._agent_apply_file),
        ))
        self.agent_status_lbl = label("Agent chưa chạy.", "small")
        bl_ag.addWidget(self.agent_status_lbl)
        self.agent_log = QPlainTextEdit()
        self.agent_log.setReadOnly(True)
        self.agent_log.setFixedHeight(160)
        self.agent_log.setPlaceholderText("Nhật ký Agent sẽ hiện ở đây...")
        bl_ag.addWidget(self.agent_log)
        lay.addWidget(box_ag)
        lay.addStretch(1)

    def on_show(self):
        super().on_show()
        self.studio_v2.on_show()
        self._load_projects()

    def on_hide(self):
        super().on_hide()
        self.studio_v2.on_hide()
        self.poll_timer.stop()
        self.agent_timer.stop()

    def _pick_dir(self, target_edit: QLineEdit, title: str):
        chosen = QFileDialog.getExistingDirectory(self, title, target_edit.text().strip() or "")
        if chosen:
            target_edit.setText(chosen)

    def _pick_file(self, target_edit: QLineEdit, title: str, flt: str):
        chosen, _ = QFileDialog.getOpenFileName(self, title, target_edit.text().strip() or "", flt)
        if chosen:
            target_edit.setText(chosen)

    def _current_config(self) -> dict:
        return {
            "script_path": self.script_path_in.text().strip() or None,
            "script_text": self.script_text_in.toPlainText().strip() or None,
            "video_folder": self.video_dir_in.text().strip() or None,
            "voiceover_folder": self.voice_dir_in.text().strip() or None,
            "music_folder": self.music_dir_in.text().strip() or None,
            "sfx_folder": self.sfx_dir_in.text().strip() or None,
            "output_folder": self.out_dir_in.text().strip() or None,
        }

    def _load_projects(self):
        def done(res):
            projs = list((res or {}).get("projects") or [])
            self.project_combo.blockSignals(True)
            self.project_combo.clear()
            for p in projs:
                self.project_combo.addItem(f"{p.get('name')} ({p.get('status')})", p.get("project_id"))
            if self.project_id:
                idx = self.project_combo.findData(self.project_id)
                if idx >= 0:
                    self.project_combo.setCurrentIndex(idx)
            elif projs:
                self.project_id = projs[0]["project_id"]
            self.project_combo.blockSignals(False)
            if self.project_id:
                self._fetch_project(self.project_id)
        run_async(lambda: self.api.get("/api/editor/projects"), done, lambda e: self.toast(str(e), True))

    def _on_project_selected(self, idx: int):
        pid = self.project_combo.itemData(idx)
        if pid and pid != self.project_id:
            self.project_id = pid
            self._fetch_project(pid)

    def _fetch_project(self, pid: str):
        run_async(lambda: self.api.get(f"/api/editor/project/{pid}"), self._apply_project, lambda e: self.toast(str(e), True))
        if pid == self.project_id and not self.agent_timer.isActive():
            self._poll_agent(force=True)

    def _create_project(self):
        name = self.name_in.text().strip() or "Dự án dựng phim AI"
        def ok(proj):
            self.project_id = proj["project_id"]
            self._apply_project(proj)
            self._load_projects()
            self.toast(f"Đã tạo dự án {proj['name']}.")
        run_async(lambda: self.api.post("/api/editor/create", {"name": name, "config": self._current_config()}), ok, lambda e: self.toast(str(e), True))

    def _ensure_project_then(self, fn):
        if self.project_id:
            fn(self.project_id)
            return
        name = self.name_in.text().strip() or "Dự án dựng phim AI"
        def created(proj):
            self.project_id = proj["project_id"]
            self._load_projects()
            fn(self.project_id)
        run_async(lambda: self.api.post("/api/editor/create", {"name": name, "config": self._current_config()}), created, lambda e: self.toast(str(e), True))

    def _run_scan_and_analyze(self):
        cfg = self._current_config()
        def go(pid):
            self.analysis_summary.setText("Đang quét & phân tích kịch bản, lời thoại, nhạc nền và video...")
            run_async(
                lambda: self.api.post("/api/editor/scan", {
                    "project_id": pid,
                    "config": cfg,
                    "use_asr": self.use_asr_chk.isChecked(),
                    "detect_shots": self.detect_shots_chk.isChecked(),
                }),
                lambda p: (self._apply_project(p), self.toast("Đã phân tích & đối chiếu kịch bản–thoại xong.")),
                lambda e: (self.analysis_summary.setText(f"Lỗi: {e}"), self.toast(str(e), True)),
            )
        self._ensure_project_then(go)

    def _run_build_plan(self):
        if not self.project_id:
            self.toast("Hãy phân tích nguồn trước khi lập kế hoạch dựng.", True)
            return
        payload = {
            "project_id": self.project_id,
            "mode": self.mode_combo.currentData(),
            "trim_preset": self.preset_combo.currentData(),
            "original_audio_mode": self.orig_audio_combo.currentData(),
            "lock_timeline_duration": self.lock_dur_chk.isChecked(),
            "allow_transitions": self.allow_trans_chk.isChecked(),
            "allow_freeze_frame": self.allow_freeze_chk.isChecked(),
            "allow_speed_adjust": self.allow_speed_chk.isChecked(),
            "allow_reuse": self.allow_reuse_chk.isChecked(),
            "ducking_db": self.ducking_spin.value(),
        }
        run_async(
            lambda: self.api.post("/api/editor/plan", payload),
            lambda p: (self._apply_project(p), self.toast("Đã tạo EDL & Multitrack Timeline.")),
            lambda e: self.toast(str(e), True),
        )

    def _apply_project(self, proj: dict):
        if not isinstance(proj, dict):
            return
        self.project_data = proj
        cfg = proj.get("config") or {}
        if cfg.get("script_path"):
            self.script_path_in.setText(str(cfg["script_path"]))
        if cfg.get("video_folder"):
            self.video_dir_in.setText(str(cfg["video_folder"]))
        if cfg.get("voiceover_folder"):
            self.voice_dir_in.setText(str(cfg["voiceover_folder"]))
        if cfg.get("music_folder"):
            self.music_dir_in.setText(str(cfg["music_folder"]))
        if cfg.get("sfx_folder"):
            self.sfx_dir_in.setText(str(cfg["sfx_folder"]))
        if cfg.get("output_folder"):
            self.out_dir_in.setText(str(cfg["output_folder"]))

        counts = ((proj.get("inputs") or {}).get("counts") or {})
        self.stat_scenes.set(str(counts.get("scenes", 0)))
        self.stat_videos.set(str(counts.get("videos", 0)))
        self.stat_voices.set(str(counts.get("voiceovers", 0)))
        self.stat_music.set(str(counts.get("music", 0)))

        aln = proj.get("alignment_report") or {}
        cat = proj.get("video_catalog") or {}
        mus = proj.get("music_report") or {}
        vo = proj.get("voice_report") or {}
        if aln:
            self.analysis_summary.setText(
                f"Đối chiếu ({aln.get('mode', '—')}): {len(aln.get('alignments') or [])} cảnh · "
                f"Độ tin cậy TB {aln.get('avg_confidence', 0)} · Cần xác nhận: {len(aln.get('needs_confirmation') or [])} · "
                f"Video hợp lệ: {cat.get('usable_count', 0)}/{cat.get('clip_count', 0)} · "
                f"Trùng lặp: {len(cat.get('duplicate_clips') or [])} · Lỗi file: {len(cat.get('corrupted_files') or [])} · "
                f"Tổng thoại: {vo.get('total_duration', 0)}s · Nhạc: {mus.get('track_count', 0)} track."
            )

        edl = proj.get("edl") or {}
        edl_rows = []
        for e in edl.get("entries") or []:
            edl_rows.append([
                e.get("entry_id", ""),
                e.get("scene_id", ""),
                e.get("track", "V1"),
                e.get("status", ""),
                Path(e["source_video"]).name if e.get("source_video") else "—",
                f"{e.get('source_in', 0):.1f}→{e.get('source_out', 0):.1f}s",
                f"{e.get('timeline_in', 0):.1f}→{e.get('timeline_out', 0):.1f}s",
                e.get("transition", ""),
                f"{e.get('confidence_score', 0):.2f}",
                e.get("reason_for_selection", ""),
            ])
        fill(self.edl_table, edl_rows)

        tl = proj.get("timeline") or {}
        self._tl_rows = []
        tl_display = []
        tracks = tl.get("tracks") or {}
        for tid in ("V1", "V2", "V3", "A1", "A2", "A3", "A4"):
            tr = tracks.get(tid) or {}
            t_tag = f"{tid}{' [M]' if tr.get('muted') else ''}{' [S]' if tr.get('solo') else ''}"
            for c in tr.get("clips") or []:
                self._tl_rows.append((tid, c))
                tl_display.append([
                    t_tag,
                    c.get("clip_id", ""),
                    c.get("scene_id", ""),
                    Path(c["source"]).name if c.get("source") else "—",
                    f"{c.get('source_in', 0):.2f}→{c.get('source_out', 0):.2f}s",
                    f"{c.get('timeline_in', 0):.2f}→{c.get('timeline_out', 0):.2f}s",
                    c.get("status", "OK") + (f" · {c['transition']}" if c.get("transition") in ("dip_to_black", "fade_from_black") else ""),
                ])
        fill(self.tl_table, tl_display)

        if proj.get("last_qc"):
            self.qc_box.setPlainText(json.dumps(proj["last_qc"], ensure_ascii=False, indent=2))

    def _selected_tl_clip(self):
        idx = self.tl_table.currentRow()
        if idx < 0 or idx >= len(self._tl_rows):
            self.toast("Chọn một clip trên Multitrack Timeline trước.", True)
            return None, None
        return self._tl_rows[idx]

    def _tl_op(self, op: str, payload: dict):
        if not self.project_id:
            return
        run_async(
            lambda: self.api.post("/api/editor/edit", {"project_id": self.project_id, "op": op, "payload": payload}),
            lambda p: (self._apply_project(p), self.toast(f"Đã thực hiện {op} trên timeline.")),
            lambda e: self.toast(str(e), True),
        )

    def _tl_trim(self):
        _tid, clip = self._selected_tl_clip()
        if not clip:
            return
        cur_in = float(clip.get("source_in") or 0.0)
        cur_out = float(clip.get("source_out") or 5.0)
        new_in, ok = QInputDialog.getDouble(self, "Trim Clip — điểm vào", "Điểm bắt đầu trên file nguồn (giây):", cur_in, 0.0, 3600.0, 2)
        if not ok:
            return
        new_out, ok = QInputDialog.getDouble(self, "Trim Clip — điểm ra", "Điểm kết thúc trên file nguồn (giây):", max(cur_out, new_in + 0.2), new_in + 0.1, 3600.0, 2)
        if ok:
            self._tl_op("trim", {"clip_id": clip["clip_id"], "source_in": new_in, "source_out": new_out})

    def _scene_order(self) -> list:
        tracks = (((self.project_data or {}).get("timeline") or {}).get("tracks") or {})
        items = []
        for order, tid in enumerate(("V1", "V2")):
            for c in (tracks.get(tid) or {}).get("clips") or []:
                items.append((float(c.get("timeline_in") or 0.0), order, str(c.get("scene_id") or "")))
        seen = []
        for _t, _o, sid in sorted(items):
            if sid and sid not in seen:
                seen.append(sid)
        return seen

    def _selected_scene(self):
        _tid, clip = self._selected_tl_clip()
        if not clip:
            return ""
        sid = str(clip.get("scene_id") or "")
        if not sid or sid not in self._scene_order():
            self.toast("Clip này không thuộc cảnh nào trên chuỗi hình.", True)
            return ""
        return sid

    def _tl_move_scene(self, step: int):
        sid = self._selected_scene()
        if not sid:
            return
        order = self._scene_order()
        target = order.index(sid) + step
        if target < 0 or target >= len(order):
            return
        self._tl_op("move_scene", {"scene_id": sid, "index": target})

    def _tl_delete_scene(self):
        sid = self._selected_scene()
        if sid:
            self._tl_op("delete_scene", {"scene_id": sid})

    def _tl_dip(self):
        tid, clip = self._selected_tl_clip()
        if not clip:
            return
        if tid not in ("V1", "V2"):
            self.toast("Chọn một clip hình (V1 / V2).", True)
            return
        new = "hard_cut" if clip.get("transition") == "dip_to_black" else "dip_to_black"
        self._tl_op("transition", {"clip_id": clip["clip_id"], "type": new})

    def _tl_split(self):
        _tid, clip = self._selected_tl_clip()
        if not clip:
            return
        dur = max(0.4, float(clip.get("source_out") or 2.0) - float(clip.get("source_in") or 0.0))
        val, ok = QInputDialog.getDouble(self, "Split Clip", "Tách tại giây (tính từ đầu clip):", round(dur / 2.0, 2), 0.2, dur - 0.1, 2)
        if ok:
            self._tl_op("split", {"clip_id": clip["clip_id"], "split_offset_sec": val})

    def _tl_replace(self):
        _tid, clip = self._selected_tl_clip()
        if not clip:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Chọn clip thay thế", "", "Media (*.mp4 *.mov *.mkv *.webm *.wav *.mp3 *.m4a)")
        if path:
            self._tl_op("replace", {"clip_id": clip["clip_id"], "new_source": path})

    def _tl_delete(self):
        _tid, clip = self._selected_tl_clip()
        if not clip:
            return
        self._tl_op("delete", {"clip_id": clip["clip_id"]})

    def _tl_toggle_mute(self):
        tid = self.track_ctrl_combo.currentData()
        cur = bool((((self.project_data or {}).get("timeline") or {}).get("tracks") or {}).get(tid, {}).get("muted", False))
        self._tl_op("track_control", {"track_id": tid, "muted": not cur})

    def _export_otio(self):
        if not self.project_id:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Xuất OpenTimelineIO JSON", "timeline.otio", "OTIO JSON (*.otio *.json)")
        if not path:
            return
        def save_otio(data):
            Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            self.toast(f"Đã xuất OTIO timeline ra {path}.")
        run_async(lambda: self.api.get(f"/api/editor/otio/{self.project_id}"), save_otio, lambda e: self.toast(str(e), True))

    def _start_render(self):
        if not self.project_id:
            self.toast("Chưa có dự án để render.", True)
            return
        payload = {
            "project_id": self.project_id,
            "output_filename": self.out_name_in.text().strip() or "final_edit.mp4",
            "resolution": self.res_combo.currentData(),
            "aspect_ratio": self.aspect_combo.currentData(),
            "codec": self.codec_combo.currentData(),
            "use_hardware": self.hw_chk.isChecked(),
            "audio_options": {
                "ducking_enabled": True,
                "voice_denoise": self.denoise_chk.isChecked(),
                "target_lufs": self.lufs_spin.value(),
            },
            "run_qc_after": True,
        }
        def started(job):
            self.render_job_id = job["job_id"]
            self.render_bar.setValue(2)
            self.render_status.setText(job.get("message") or "Đang render nền...")
            self.poll_timer.start()
        run_async(lambda: self.api.post("/api/editor/render", payload), started, lambda e: self.toast(str(e), True))

    def _poll_render(self):
        if not self.render_job_id or self._poll_busy or not self.visible_now:
            return
        self._poll_busy = True
        jid = self.render_job_id
        def updated(job):
            self._poll_busy = False
            self.render_bar.setValue(int(float(job.get("progress") or 0.0)))
            self.render_status.setText(f"[{job.get('status')}] {job.get('message', '')} {job.get('error', '')}".strip())
            if job.get("status") in ("completed", "cancelled", "error"):
                self.poll_timer.stop()
                self._fetch_project(self.project_id)
                if job.get("status") == "completed":
                    self.toast("Render & QC hoàn tất.")
                elif job.get("error"):
                    self.toast(job["error"], True)
        def failed(_e):
            self._poll_busy = False
        run_async(lambda: self.api.get(f"/api/editor/render/{jid}"), updated, failed)

    def _cancel_render(self):
        if not self.render_job_id:
            self.toast("Không có tác vụ render nào đang chạy.", True)
            return
        run_async(
            lambda: self.api.post("/api/editor/cancel-render", {"job_id": self.render_job_id}),
            lambda _r: self.toast("Đã gửi yêu cầu hủy render."),
            lambda e: self.toast(str(e), True),
        )

    def _run_qc_only(self):
        if not self.project_id:
            return
        run_async(
            lambda: self.api.post("/api/editor/qc", {"project_id": self.project_id}),
            lambda qc: (self.qc_box.setPlainText(json.dumps(qc, ensure_ascii=False, indent=2)),
                        self.toast(f"QC: {qc.get('status')} ({len(qc.get('critical_issues') or [])} lỗi nghiêm trọng).")),
            lambda e: self.toast(str(e), True),
        )

    # ---- Agent CLI ----
    def _agent_run(self):
        if not self.project_id:
            self.toast("Chưa có dự án.", True)
            return
        text = self.agent_req_in.toPlainText().strip()
        if not text:
            self.toast("Nhập yêu cầu sửa video cho Agent.", True)
            return
        payload = {"project_id": self.project_id, "engine": self.agent_engine_combo.currentData(), "instruction": text,
                   "auto_apply": self.agent_auto_chk.isChecked()}

        def started(st):
            self._apply_agent_status(st)
            self.agent_timer.start()
        run_async(lambda: self.api.post("/api/editor/agent-run", payload), started, lambda e: self.toast(str(e), True))

    def _agent_stop(self):
        if self.project_id:
            run_async(lambda: self.api.post("/api/editor/agent-stop", {"project_id": self.project_id}),
                      self._apply_agent_status, lambda e: self.toast(str(e), True))

    def _agent_apply(self):
        if not self.project_id:
            return
        run_async(lambda: self.api.post("/api/editor/agent-apply", {"project_id": self.project_id}),
                  lambda p: (self._apply_project(p), self.toast(f"Đã áp {len(p.get('applied_ops') or [])} thao tác của Agent."),
                             self._poll_agent(force=True)),
                  lambda e: self.toast(str(e), True))

    def _agent_apply_file(self):
        if not self.project_id:
            return
        run_async(lambda: self.api.post("/api/editor/agent-apply-file", {"project_id": self.project_id}),
                  lambda p: (self._apply_project(p), self.toast(f"Đã áp {len(p.get('applied_ops') or [])} thao tác từ edit_ops.json.")),
                  lambda e: self.toast(str(e), True))

    def _agent_copy_command(self):
        if not self.project_id:
            return
        engine = self.agent_engine_combo.currentData()
        text = self.agent_req_in.toPlainText().strip()

        def ready(info):
            cmd = (info.get("commands") or {}).get(engine, "")
            QGuiApplication.clipboard().setText(cmd)
            self.agent_log.setPlainText(
                f"Thư mục Agent: {info.get('workspace')}\n\nĐã chép lệnh — dán vào terminal để chạy:\n{cmd}\n\n"
                "Chạy xong, bấm «Áp dụng edit_ops.json».")
            self.toast("Đã chép lệnh chạy Agent.")
        run_async(lambda: self.api.post("/api/editor/agent-prepare", {"project_id": self.project_id, "instruction": text}),
                  ready, lambda e: self.toast(str(e), True))

    def _poll_agent(self, force: bool = False):
        if not self.project_id or self._agent_busy or (not force and not self.visible_now):
            return
        self._agent_busy = True
        pid = self.project_id

        def got(st):
            self._agent_busy = False
            was_running = self._agent_last_state == "running"
            self._apply_agent_status(st)
            if not st.get("running"):
                self.agent_timer.stop()
                if was_running and st.get("state") == "applied":
                    self._fetch_project(pid)  # chỉ tải lại khi Agent vừa chạy xong (tránh vòng lặp tải ↔ hỏi trạng thái)

        def failed(_e):
            self._agent_busy = False
        run_async(lambda: self.api.get(f"/api/editor/agent/{pid}"), got, failed)

    def _apply_agent_status(self, st: dict):
        if not isinstance(st, dict):
            return
        labels = {
            "idle": "Agent chưa chạy.",
            "running": "Agent đang làm việc...",
            "applied": "Đã áp kế hoạch của Agent lên timeline (bấm Undo để hoàn tác).",
            "proposed": "Agent đã đề xuất — xem bên dưới rồi bấm «Áp dụng đề xuất».",
            "no_changes": "Agent không đề xuất thay đổi nào.",
            "stopped": "Đã dừng Agent.",
            "error": "Agent lỗi.",
        }
        state = st.get("state", "idle")
        self._agent_last_state = state
        msg = labels.get(state, state)
        if st.get("error"):
            msg += f" {st['error']}"
        self.agent_status_lbl.setText(msg)
        parts = [st.get("log") or ""]
        prop = st.get("proposal") or {}
        if prop:
            parts.append(f"\n— Đề xuất: {prop.get('summary', '')}")
            parts.extend(f"  {i}. {json.dumps(op, ensure_ascii=False)}" for i, op in enumerate(prop.get("ops") or [], 1))
        if st.get("applied"):
            parts.append("\n— Đã áp: " + "; ".join(st["applied"]))
        text = "\n".join(p for p in parts if p)
        if text:
            self.agent_log.setPlainText(text)
            self.agent_log.verticalScrollBar().setValue(self.agent_log.verticalScrollBar().maximum())
