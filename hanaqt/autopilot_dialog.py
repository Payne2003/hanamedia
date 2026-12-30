"""Hộp thoại PySide6 «🤖 AI làm từ Link» — Dán link video rồi gọi AI Agent CLI (Claude Code / Codex / Gemini CLI)
nối trực tiếp MCP vào ứng dụng HanaMedia để tự thực thi trọn quy trình."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
    QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout,
)

from runner.paths import DISPLAY_NAME

from .api import run_async
from .widgets import Pill, button, card, field, label, note, row


class AutopilotDialog(QDialog):
    """Dán link video (YouTube/TikTok/Reels/Shorts/MP4) -> tải, đo nhịp cắt, nối MCP -> mở AI Agent CLI làm hết."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.api = window.api
        self.workspace_dir = ""
        self._busy = False

        self.setWindowTitle(f"{DISPLAY_NAME} — AI Agent điều khiển app từ Link video")
        self.setMinimumSize(780, 620)
        self.resize(860, 700)
        self._fit_screen()

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(11)

        self.status_pill = Pill("Sẵn sàng", "ok")
        root.addWidget(row(
            Pill("AI AGENT AUTOPILOT · MCP", "accent"),
            label("Dán link video để AI Agent CLI làm trọn gói", "h2"),
            None,
            self.status_pill,
            stretch_end=False,
        ))
        root.addWidget(note(
            "Chỉ cần dán <b>link video</b> (YouTube, TikTok, Reels, Shorts, Facebook hoặc file .mp4): "
            "app tự tải video bằng yt-dlp, đo nhịp cắt, tự nối <b>MCP hanamedia</b> rồi mở <b>Claude Code / Codex / Gemini CLI</b> "
            "điều khiển trực tiếp Proxy Pool, Tạo video hàng loạt, AI Voice và Ghép theo mẫu.",
            "accent",
            "sparkles",
        ))

        # ---- Trạng thái máy ----
        self.env_summary = label("Đang kiểm tra CLI & tài khoản Muse…", "small")
        root.addWidget(self.env_summary)

        # ---- Đầu vào chính ----
        c1, l1 = card()
        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        self.ed_url = QLineEdit()
        self.ed_url.setPlaceholderText("Dán link video (https://youtube.com/..., https://tiktok.com/..., https://...mp4)…")
        self.btn_pick_file = button("Hoặc chọn .mp4", icon="file", slot=self._pick_local_video)
        url_row.addWidget(self.ed_url, 1)
        url_row.addWidget(self.btn_pick_file)
        l1.addWidget(label("Link video nguồn (hoặc chọn file .mp4 trên máy) *", "fieldLabel", wrap=False))
        l1.addLayout(url_row)

        self.ed_idea = QLineEdit()
        self.ed_idea.setPlaceholderText("Ý tưởng biến tấu (tùy chọn, vd: Đổi nhân vật thành hổ trắng cứu đàn con trong bão tuyết)…")
        l1.addWidget(field("Ý tưởng / yêu cầu đổi mới cho AI (tùy chọn)", self.ed_idea))

        # Hàng chọn Ngách + Tỉ lệ + Engine CLI
        cfg_row = QHBoxLayout()
        cfg_row.setSpacing(10)
        self.cb_niche = QComboBox()
        for nid, title in (
            ("dong-vat", "Ngách Động Vật (ĐV)"),
            ("tai-lieu", "Tài liệu / Lịch sử (16:9)"),
            ("shorts-reels", "Shorts / Reels (9:16)"),
            ("da-ngach", "Khung chung Đa ngách"),
        ):
            self.cb_niche.addItem(title, nid)

        self.cb_aspect = QComboBox()
        for val, title in (("auto", "Tự động theo video gốc"), ("16:9", "16:9 Ngang"), ("9:16", "9:16 Dọc"), ("1:1", "1:1 Vuông")):
            self.cb_aspect.addItem(title, val)

        self.cb_engine = QComboBox()
        for val, title in (("auto", "Tự động (Claude → Codex → Gemini)"), ("claude", "Claude Code"), ("codex", "Codex CLI"), ("gemini", "Gemini CLI")):
            self.cb_engine.addItem(title, val)

        cfg_row.addWidget(field("Ngách nội dung", self.cb_niche), 1)
        cfg_row.addWidget(field("Tỉ lệ khung hình", self.cb_aspect), 1)
        cfg_row.addWidget(field("AI Agent CLI điều khiển", self.cb_engine), 1)
        l1.addLayout(cfg_row)

        # Tùy chọn tự động hóa
        self.chk_studio = QCheckBox("Tự nạp prompt vào Tạo video hàng loạt & bấm Chạy ngay (Xoay vòng nick + Tự ghép video dài)")
        self.chk_studio.setChecked(True)
        self.chk_voice = QCheckBox("Tự tạo lời thoại MP3 theo từng dòng qua AI Voice")
        self.chk_voice.setChecked(True)
        self.chk_remake = QCheckBox("Tự chạy Ghép theo nhịp Video Mẫu (video-style-remake · dừng duyệt ảnh preview)")
        self.chk_remake.setChecked(True)
        self.chk_pause = QCheckBox("Dừng hỏi duyệt kịch bản & prompt trước khi chạy Tạo video hàng loạt")
        self.chk_pause.setChecked(False)
        for cb in (self.chk_studio, self.chk_voice, self.chk_remake, self.chk_pause):
            l1.addWidget(cb)

        self.btn_run = button("Tải link & Gọi AI Agent làm hết", primary=True, icon="zap", slot=self.do_run)
        self.btn_run.setMinimumHeight(40)
        l1.addWidget(row(self.btn_run, None, stretch_end=True))
        root.addWidget(c1)

        # ---- Kết quả & Lệnh đã giao cho AI ----
        c2, l2 = card()
        self.result_info = label("Chưa chạy. Dán link video ở trên rồi bấm «Tải link & Gọi AI Agent làm hết».", "muted")
        l2.addWidget(label("Trạng thái & Câu lệnh giao cho AI Agent CLI", "h2"))
        l2.addWidget(self.result_info)
        self.prompt_view = QPlainTextEdit()
        self.prompt_view.setReadOnly(True)
        self.prompt_view.setMinimumHeight(130)
        self.prompt_view.setPlaceholderText("Sau khi tải xong video, toàn bộ câu lệnh điều phối MCP sẽ hiện tại đây…")
        l2.addWidget(self.prompt_view, 1)

        self.btn_copy = button("Sao chép câu lệnh AI", icon="copy", slot=self.copy_prompt)
        self.btn_open_ws = button("Mở thư mục dự án", icon="folder", slot=self._open_workspace)
        self.btn_copy.setEnabled(False)
        self.btn_open_ws.setEnabled(False)
        l2.addWidget(row(self.btn_copy, self.btn_open_ws, None, button("Đóng", slot=self.accept), stretch_end=False))
        root.addWidget(c2, 1)

        self._load_status()

    def _fit_screen(self):
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else None
        if area and area.width() > 0 and area.height() > 0:
            self.setMinimumSize(min(780, area.width() - 32), min(580, area.height() - 64))
            self.resize(min(860, area.width() - 32), min(700, area.height() - 64))

    def _pick_local_video(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn file video mẫu", str(Path.home()), "Video (*.mp4 *.mov *.mkv *.webm);;Tất cả (*.*)"
        )
        if path:
            self.ed_url.setText(path)

    def _load_status(self):
        def done(res):
            if not isinstance(res, dict):
                return
            engines = res.get("engines") or {}
            avail = [name for key, name in (("claude", "Claude Code"), ("codex", "Codex"), ("gemini", "Gemini CLI"))
                     if (engines.get(key) or {}).get("found")]
            cli_txt = ", ".join(avail) if avail else "Chưa phát hiện CLI (vào AI Skill Center để kiểm tra)"
            try:
                self.env_summary.setText(
                    f"AI CLI sẵn sàng: {cli_txt} · Tài khoản Muse sẵn sàng: {res.get('ready_accounts', 0)}/{res.get('total_accounts', 0)} · "
                    f"Proxy trong Pool: {res.get('proxy_count', 0)} · MCP: 13 công cụ điều khiển app"
                )
            except RuntimeError:
                return
        run_async(lambda: self.api.get("/api/autopilot/status"), done, lambda _e: None)

    def _set_busy(self, busy: bool, text: str = "", kind: str = "accent"):
        self._busy = busy
        if text:
            self.status_pill.set(text, kind)
        self.btn_run.setEnabled(not busy)
        self.btn_pick_file.setEnabled(not busy)

    def _open_workspace(self):
        if self.workspace_dir and Path(self.workspace_dir).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.workspace_dir))))

    def copy_prompt(self):
        txt = self.prompt_view.toPlainText().strip()
        if not txt:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(txt)
        self.window.toast("Đã sao chép câu lệnh AI Agent.")

    def do_run(self):
        raw_input = self.ed_url.text().strip()
        if not raw_input:
            self.window.toast("Hãy dán link video (hoặc chọn file .mp4 trên máy) trước.", True)
            return
        is_url = raw_input.lower().startswith(("http://", "https://"))
        payload = {
            "video_url": raw_input if is_url else "",
            "local_video": "" if is_url else raw_input,
            "niche": self.cb_niche.currentData() or "dong-vat",
            "aspect": self.cb_aspect.currentData() or "auto",
            "idea": self.ed_idea.text().strip(),
            "engine": self.cb_engine.currentData() or "auto",
            "auto_run_studio": self.chk_studio.isChecked(),
            "auto_voice": self.chk_voice.isChecked(),
            "auto_style_remake": self.chk_remake.isChecked(),
            "pause_for_review": self.chk_pause.isChecked(),
            "launch_cli": True,
        }
        self._set_busy(True, "Đang tải video & kết nối MCP…", "accent")

        def done(res):
            try:
                self.workspace_dir = str(res.get("workspace") or "")
                vid = res.get("video") or {}
                cli = res.get("cli") or {}
                self.prompt_view.setPlainText(str(res.get("prompt") or ""))
                self.btn_copy.setEnabled(bool(res.get("prompt")))
                self.btn_open_ws.setEnabled(bool(self.workspace_dir))
                shots = len(vid.get("shot_lengths_s") or [])
                cli_msg = (
                    f"Đã mở {cli.get('engine_name')} tự chạy tại thư mục dự án!"
                    if cli.get("opened")
                    else (cli.get("note") or "Hãy bấm «Sao chép câu lệnh AI» và dán vào Claude Code / Codex.")
                )
                self.result_info.setText(
                    f"✓ Video: {vid.get('title') or Path(str(vid.get('path') or '')).name} "
                    f"({vid.get('width')}×{vid.get('height')}, {vid.get('duration_s')}s, {shots} đoạn cắt) · "
                    f"MCP: .mcp.json đã gắn · {cli_msg}"
                )
                self._set_busy(False, "AI Agent đang chạy" if cli.get("opened") else "Đã sẵn sàng lệnh AI", "ok")
                self.window.toast(cli_msg)
            except RuntimeError:
                return

        def fail(err):
            try:
                self._set_busy(False, "Lỗi chuẩn bị", "danger")
                self.window.toast(str(err), True)
            except RuntimeError:
                return

        run_async(lambda: self.api.post("/api/autopilot/run", payload, timeout=1800), done, fail)
