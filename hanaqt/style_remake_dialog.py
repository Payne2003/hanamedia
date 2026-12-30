"""Hộp thoại PySide6 kết nối skill `video-style-remake` với HanaMedia:
- Chọn 5 đầu vào bằng hộp thoại chọn file/thư mục (Video mẫu, Dự án Hana, Thư mục clip Studio, Thư mục thoại, Thư mục nhạc).
- Tạo `Kịch bản/<dự-án>/hana_job.json`, hiện bảng khớp clip để xác nhận tên file Studio, và gọi / sao chép lệnh Claude Code.
- Xuất ảnh xem trước (Playwright nền trong suốt + FFmpeg), DỪNG cho người dùng xem ảnh preview, rồi mới cho bấm Duyệt & Xuất `Final/<dự-án>/<tên>_v01.mp4` (-14 LUFS, không ghi đè).
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QScrollArea, QVBoxLayout, QWidget,
)

from runner.paths import DISPLAY_NAME

from .api import run_async
from .widgets import Pill, button, card, fill, label, note, row, table


class StyleRemakeDialog(QDialog):
    """Giao diện 5 đầu vào + duyệt ảnh xem trước + gọi Claude Code / xuất video theo nhịp mẫu."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.api = window.api
        self.job_path = ""
        self.project_name = ""
        self.work_root = ""
        self.preview_dir = ""
        self.final_dir = ""
        self._busy = False

        self.setWindowTitle(f"{DISPLAY_NAME} — Ghép video theo mẫu (video-style-remake)")
        self.setMinimumSize(860, 620)
        self.resize(980, 760)
        self._fit_screen()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)

        self.status_pill = Pill("Chờ chọn 5 đầu vào", "muted")
        outer.addWidget(row(
            Pill("VIDEO-STYLE-REMAKE", "accent"),
            label("Nối HanaMedia với Video Mẫu (nhịp cắt + chữ HTML trong suốt + -14 LUFS)", "h2"),
            None,
            self.status_pill,
            stretch_end=False,
        ))
        outer.addWidget(note(
            "CHỈ ĐỌC các thư mục nguồn (Video Mẫu, Soucre, HanaMedia\\output, clip, thoại, nhạc). "
            "KHÔNG ghi vào input\\ của HanaMedia. Chỉ dùng nhạc có giấy phép thương mại.",
            "warn",
            "shield",
        ))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 6, 6)
        bl.setSpacing(12)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # ---- KHỐI 1: CHỌN 5 ĐẦU VÀO ----
        c1, l1 = card()
        l1.addWidget(label("1. Chọn 5 đầu vào & thư mục làm việc", "h2"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.ed_sample = self._add_picker_row(grid, 0, "1. Video mẫu (.mp4) *", "Chọn file video mẫu (vd D:\\Edit\\Video Mẫu\\mau.mp4)…", is_file=True, filt="Video (*.mp4 *.mov *.mkv *.webm);;Tất cả (*.*)")
        self.ed_hana = self._add_picker_row(grid, 1, "2. Dự án Hana (output\\<dự án>) *", "Chọn thư mục dự án có hanamedia_*.json trong HanaMedia\\output…", is_file=False)
        self.ed_clips = self._add_picker_row(grid, 2, "3. Thư mục clip Studio (.mp4)", "Trống = tự tìm .mp4 ngay trong thư mục dự án Hana", is_file=False)
        self.ed_voice = self._add_picker_row(grid, 3, "4. Thư mục lời thoại (tùy chọn)", "Thư mục chứa voice.mp3 hoặc các file 001_*.mp3 từ AI Voice", is_file=False)
        self.ed_music = self._add_picker_row(grid, 4, "5. Thư mục nhạc thương mại (tùy chọn)", "Chỉ chọn nhạc có giấy phép thương mại (.mp3/.wav)", is_file=False)
        self.ed_dna = self._add_picker_row(grid, 5, "Style DNA (tùy chọn)", "Trống = tự tìm Style\\<mẫu>\\style_dna.json hoặc tự đo nhịp cắt FFmpeg", is_file=True, filt="JSON (style_dna.json *.json);;Tất cả (*.*)")
        self.ed_root = self._add_picker_row(grid, 6, "Thư mục làm việc (Kịch bản / Final)", "Mặc định D:\\Edit (hoặc thư mục tùy chọn — không trùng nguồn)", is_file=False)
        l1.addLayout(grid)

        ov_row = QHBoxLayout()
        ov_row.setSpacing(10)
        self.ed_label = QLineEdit()
        self.ed_label.setPlaceholderText("Nhãn góc trên (tùy chọn, vd: TẬP 1 · ĐỘNG VẬT HOANG DÃ)")
        self.ed_cta = QLineEdit()
        self.ed_cta.setPlaceholderText("CTA cuối video (tùy chọn, vd: Đăng ký kênh để xem tập tiếp theo)")
        ov_row.addWidget(self.ed_label, 1)
        ov_row.addWidget(self.ed_cta, 1)
        l1.addLayout(ov_row)

        self.btn_setup = button("1. Tạo hana_job.json & Khớp clip", primary=True, icon="check", slot=self.do_setup)
        l1.addWidget(row(self.btn_setup, None, stretch_end=True))
        bl.addWidget(c1)

        # ---- KHỐI 2: BẢNG KHỚP CLIP & GỌI CLAUDE CODE ----
        c2, l2 = card()
        self.match_summary = label("Chưa tạo hana_job.json. Bấm «1. Tạo hana_job.json & Khớp clip» ở trên.", "muted")
        l2.addWidget(row(label("2. Xác nhận khớp clip Studio & Gọi Claude Code", "h2"), None, stretch_end=True))
        l2.addWidget(self.match_summary)
        self.match_table = table(["Cảnh", "Độ dài mẫu", "File clip khớp", "Cách khớp"], stretch_col=2)
        self.match_table.setMinimumHeight(140)
        self.match_table.setMaximumHeight(210)
        l2.addWidget(self.match_table)

        self.claude_box = QPlainTextEdit()
        self.claude_box.setReadOnly(True)
        self.claude_box.setMaximumHeight(68)
        self.claude_box.setPlaceholderText("Câu lệnh giao cho Claude Code sẽ hiện tại đây sau khi tạo hana_job.json…")
        l2.addWidget(self.claude_box)

        self.btn_claude = button("Gọi Claude Code", icon="terminal", slot=self.do_launch_claude)
        self.btn_copy_claude = button("Sao chép câu lệnh Claude", icon="copy", slot=self.copy_claude_prompt)
        self.btn_claude.setEnabled(False)
        self.btn_copy_claude.setEnabled(False)
        l2.addWidget(row(self.btn_claude, self.btn_copy_claude, None, stretch_end=True))
        bl.addWidget(c2)

        # ---- KHỐI 3: ẢNH XEM TRƯỚC (DỪNG CHỜ DUYỆT) & XUẤT FINAL ----
        c3, l3 = card()
        l3.addWidget(label("3. Bước ghép: Ảnh xem trước (dừng chờ duyệt) → Xuất Final (_v01.mp4)", "h2"))
        self.preview_info = label(
            "Bước ghép sẽ đọc hana_job.json + style_dna.json, vẽ chữ/nhãn/CTA nền trong suốt bằng Playwright "
            "(omit_background), dừng lại ở ảnh xem trước để bạn duyệt rồi mới ghép & trộn âm -14 LUFS.",
            "muted",
        )
        l3.addWidget(self.preview_info)

        self.btn_preview = button("2. Xuất ảnh xem trước (chờ duyệt)", icon="image", slot=self.do_preview)
        self.btn_open_preview = button("Mở thư mục preview", icon="folder", slot=lambda: self._open_folder(self.preview_dir))
        self.btn_approve_render = button("3. Duyệt ảnh & Xuất Final (_v01.mp4)", primary=True, icon="film", slot=self.do_approve_and_render)
        self.btn_open_final = button("Mở thư mục Final", icon="folder", slot=lambda: self._open_folder(self.final_dir))
        self.btn_preview.setEnabled(False)
        self.btn_open_preview.setEnabled(False)
        self.btn_approve_render.setEnabled(False)
        self.btn_open_final.setEnabled(False)
        l3.addWidget(row(self.btn_preview, self.btn_open_preview, None, self.btn_approve_render, self.btn_open_final, stretch_end=False))

        self.preview_strip = QWidget()
        self.preview_grid = QGridLayout(self.preview_strip)
        self.preview_grid.setContentsMargins(0, 4, 0, 4)
        self.preview_grid.setSpacing(8)
        l3.addWidget(self.preview_strip)
        bl.addWidget(c3)
        bl.addStretch(1)

        close_btn = button("Đóng", slot=self.accept)
        outer.addWidget(row(label("File xuất ra không bao giờ ghi đè (_v01, _v02…).", "small"), None, close_btn, stretch_end=False))

        self._load_defaults()

    def _fit_screen(self):
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else None
        if area and area.width() > 0 and area.height() > 0:
            self.setMinimumSize(min(860, area.width() - 32), min(600, area.height() - 64))
            self.resize(min(980, area.width() - 32), min(760, area.height() - 64))

    def _add_picker_row(self, grid: QGridLayout, row_idx: int, caption: str, placeholder: str, *, is_file: bool, filt: str = "") -> QLineEdit:
        grid.addWidget(label(caption, "fieldLabel", wrap=False), row_idx, 0)
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        grid.addWidget(edit, row_idx, 1)
        btn = button(
            "Chọn file" if is_file else "Chọn thư mục",
            icon="file" if is_file else "folder",
            slot=lambda _=False, e=edit, f=is_file, fl=filt: self._pick(e, is_file=f, filt=fl),
        )
        grid.addWidget(btn, row_idx, 2)
        return edit

    def _pick(self, edit: QLineEdit, *, is_file: bool, filt: str):
        start = edit.text().strip() or str(Path.home())
        if is_file:
            path, _ = QFileDialog.getOpenFileName(self, "Chọn tệp", start, filt or "Tất cả (*.*)")
        else:
            path = QFileDialog.getExistingDirectory(self, "Chọn thư mục", start)
        if path:
            edit.setText(path)

    def _load_defaults(self):
        def done(res):
            if not isinstance(res, dict):
                return
            if res.get("work_root") and not self.ed_root.text().strip():
                self.ed_root.setText(str(res["work_root"]))
            if res.get("hana_output") and not self.ed_hana.text().strip():
                self.ed_hana.setPlaceholderText(f"Gợi ý: {res['hana_output']}")
            if res.get("studio_output") and not self.ed_clips.text().strip():
                self.ed_clips.setPlaceholderText(f"Gợi ý: {res['studio_output']} (hoặc trống = tìm trong dự án Hana)")
        run_async(lambda: self.api.get("/api/style-remake/defaults"), done, lambda _e: None)

    def _set_busy(self, busy: bool, status_text: str = "", kind: str = "accent"):
        self._busy = busy
        if status_text:
            self.status_pill.set(status_text, kind)
        self.btn_setup.setEnabled(not busy)
        self.btn_preview.setEnabled((not busy) and bool(self.job_path))
        self.btn_claude.setEnabled((not busy) and bool(self.project_name))
        self.btn_copy_claude.setEnabled(bool(self.claude_box.toPlainText().strip()))

    def _open_folder(self, folder: str):
        if folder and Path(folder).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(folder))))

    def do_setup(self):
        sample = self.ed_sample.text().strip()
        hana = self.ed_hana.text().strip()
        if not sample or not hana:
            self.window.toast("Cần chọn ít nhất Video mẫu (.mp4) và Thư mục dự án Hana (output\\<dự án>).", True)
            return
        payload = {
            "sample": sample,
            "hana_dir": hana,
            "clips_dir": self.ed_clips.text().strip(),
            "voice_dir": self.ed_voice.text().strip(),
            "music_dir": self.ed_music.text().strip(),
            "style_dna": self.ed_dna.text().strip(),
            "work_root": self.ed_root.text().strip(),
            "overlay_label": self.ed_label.text().strip(),
            "overlay_cta": self.ed_cta.text().strip(),
        }
        self._set_busy(True, "Đang tạo hana_job.json…", "accent")
        could_render = self.btn_approve_render.isEnabled()
        self.btn_approve_render.setEnabled(False)  # không xuất Final khi hana_job.json đang được ghi lại

        def done(res):
            try:
                self.job_path = str(res.get("job_path") or "")
                self.project_name = str(res.get("project") or "")
                self.work_root = str(res.get("work_root") or "")
                self.claude_box.setPlainText(str(res.get("claude_prompt") or ""))
                self._render_match_table(res)
                self.btn_approve_render.setEnabled(False)  # bắt buộc tạo & duyệt preview trước khi xuất
                self._set_busy(False, f"Khớp {res.get('matched_scenes', 0)}/{res.get('total_scenes', 0)} cảnh", "ok")
            except RuntimeError:  # hộp thoại đã đóng: vẫn báo kết quả ở cửa sổ chính
                pass
            self.window.toast(f"Đã tạo {self.job_path}")

        def fail(err):
            try:
                self.btn_approve_render.setEnabled(could_render)
                self._set_busy(False, "Lỗi tạo job", "danger")
            except RuntimeError:
                pass
            self.window.toast(str(err), True)

        run_async(lambda: self.api.post("/api/style-remake/setup", payload, timeout=600), done, fail)

    def _render_match_table(self, res: dict):
        job = res.get("job") or {}
        scenes = job.get("scenes") or []
        missing = res.get("missing_scenes") or []
        dna_txt = res.get("style_dna") or "chưa có style_dna.json (sẽ tự đo nhịp cắt FFmpeg khi preview)"
        self.match_summary.setText(
            f"Dự án: {res.get('project')} · Khớp {res.get('matched_scenes')}/{res.get('total_scenes')} cảnh · "
            f"Thoại: {res.get('voice_count', 0)} file · Nhạc: {res.get('music_count', 0)} file · Style DNA: {dna_txt}"
            + (f" · THIẾU cảnh: {missing}" if missing else "")
        )
        rows = []
        for sc in scenes:
            clip_name = Path(sc["clip"]).name if sc.get("clip") else "⚠ CHƯA KHỚP CLIP"
            by = {
                "name": "Theo tên file",
                "name_latest": "Theo tên (bản mới nhất)",
                "order": "Theo thứ tự",
                "NONE": "Thiếu clip",
            }.get(str(sc.get("matched_by")), str(sc.get("matched_by") or ""))
            dur = f"{sc['clip_s']}s" if sc.get("clip_s") else (f"{sc['planned_s']}s" if sc.get("planned_s") else "—")
            rows.append([f"Cảnh {sc.get('scene')}", dur, clip_name, by])
        fill(self.match_table, rows)

    def copy_claude_prompt(self):
        txt = self.claude_box.toPlainText().strip()
        if not txt:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(txt)
        self.window.toast("Đã sao chép câu lệnh Claude Code.")

    def do_launch_claude(self):
        if not self.project_name:
            return
        payload = {"work_root": self.work_root, "project": self.project_name}

        def done(res):
            if res.get("opened"):
                self.window.toast("Đã mở Claude Code tại thư mục làm việc.")
            else:
                self.copy_claude_prompt()
                self.window.toast(str(res.get("note") or "Đã sao chép câu lệnh để dán vào Claude Code."))

        run_async(lambda: self.api.post("/api/style-remake/launch-claude", payload), done, lambda e: self.window.toast(str(e), True))

    def _clear_previews(self):
        while self.preview_grid.count():
            item = self.preview_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def do_preview(self):
        if not self.job_path:
            return
        self._set_busy(True, "Đang xuất ảnh xem trước…", "accent")
        self.btn_approve_render.setEnabled(False)
        payload = {
            "job_path": self.job_path,
            "work_root": self.work_root,
            "style_dna": self.ed_dna.text().strip(),
        }

        def done(res):
            try:
                self.preview_dir = str(res.get("preview_dir") or "")
                self.final_dir = str(res.get("final_dir") or "")
                previews = list(res.get("previews") or [])
                self._clear_previews()
                cols = 3
                for idx, p_str in enumerate(previews):
                    card_w = QFrame()
                    card_w.setObjectName("sceneRow")
                    vl = QVBoxLayout(card_w)
                    vl.setContentsMargins(6, 6, 6, 6)
                    vl.setSpacing(4)
                    img_lbl = QLabel()
                    img_lbl.setAlignment(Qt.AlignCenter)
                    px = QPixmap(p_str)
                    if not px.isNull():
                        img_lbl.setPixmap(px.scaled(260, 150, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    else:
                        img_lbl.setText(Path(p_str).name)
                    vl.addWidget(img_lbl)
                    vl.addWidget(label(Path(p_str).name, "small", wrap=False))
                    r_i, c_i = divmod(idx, cols)
                    self.preview_grid.addWidget(card_w, r_i, c_i)

                plan = res.get("plan") or {}
                self.preview_info.setText(
                    f"Đã xuất {len(previews)} ảnh xem trước ({plan.get('width')}×{plan.get('height')}, {plan.get('fps')} fps, "
                    f"tổng {plan.get('duration_s')}s · overlay: {res.get('overlay_renderer')}). "
                    "Hãy kiểm tra ảnh bên dưới rồi mới bấm «3. Duyệt ảnh & Xuất Final»."
                )
                self.btn_open_preview.setEnabled(bool(self.preview_dir))
                self.btn_approve_render.setEnabled(bool(previews))
                self._set_busy(False, "Đang chờ bạn duyệt ảnh", "warn")
            except RuntimeError:  # hộp thoại đã đóng: vẫn báo kết quả ở cửa sổ chính
                pass
            self.window.toast("Đã xuất ảnh xem trước. Kiểm tra ảnh rồi bấm Duyệt & Xuất Final.")

        def fail(err):
            try:
                self._set_busy(False, "Lỗi xuất preview", "danger")
            except RuntimeError:
                pass
            self.window.toast(str(err), True)

        run_async(lambda: self.api.post("/api/style-remake/preview", payload, timeout=1800), done, fail)

    def do_approve_and_render(self):
        if not self.job_path:
            return
        self._set_busy(True, "Đang ghép video & trộn âm -14 LUFS…", "accent")
        self.btn_approve_render.setEnabled(False)
        payload = {
            "job_path": self.job_path,
            "work_root": self.work_root,
            "style_dna": self.ed_dna.text().strip(),
            "approve": True,
        }

        def done(res):
            self.final_dir = str(res.get("final_dir") or self.final_dir)
            out_path = str(res.get("output") or "")
            try:
                self.btn_open_final.setEnabled(bool(self.final_dir))
                self.btn_approve_render.setEnabled(True)
                self.preview_info.setText(
                    f"✓ Đã xuất thành công: {out_path} ({res.get('width')}×{res.get('height')}, "
                    f"{res.get('duration_s')}s, loudnorm -14 LUFS). Bấm tiếp để xuất phiên bản _vNN mới mà không ghi đè."
                )
                self._set_busy(False, "Đã xuất Final thành công", "ok")
            except RuntimeError:  # hộp thoại đã đóng: vẫn báo kết quả ở cửa sổ chính
                pass
            self.window.toast(f"Đã xuất video: {Path(out_path).name}")

        def fail(err):
            try:
                self.btn_approve_render.setEnabled(True)
                self._set_busy(False, "Lỗi xuất video", "danger")
            except RuntimeError:
                pass
            self.window.toast(str(err), True)

        run_async(lambda: self.api.post("/api/style-remake/render", payload, timeout=7200), done, fail)
