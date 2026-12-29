"""Claim Studio: chọn một dự án kịch bản, tạo ảnh hoặc video hàng loạt trên Google Flow.

Trang chỉ nhận dự án đã duyệt (có `du_an.json`). Viết kịch bản và prompt làm bằng plugin trong Claude.
Nút Chạy gửi lệnh tới server, server điều khiển Chrome/Flow (chỉ ảnh).
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QFileDialog, QLineEdit, QSpinBox, QTextEdit

from ..base import Page, scroll_page
from ..widgets import button, field, fill, label, note, page_header, row, section, table
from urllib.parse import quote

from runner.claim_studio import jobs as J
from runner.claim_studio import prompts as P
from runner.claim_studio.project import ProjectError
from runner.claim_studio.runner import MAX_PARALLEL

QUALITY = {
    "image": [("1k", "1K (gốc)"), ("2k", "2K"), ("4k", "4K")],
    "video": [("720p", "720p"), ("1080p", "1080p")],
}
STATE_TEXT = {
    J.WAITING: "Chờ", J.SENDING: "Đang gửi", J.RUNNING: "Đang tạo", J.DOWNLOADED: "Đã tải",
    J.DONE: "Xong", J.ERROR: "Lỗi", J.UNCERTAIN: "Cần kiểm tra", J.REVIEW: "Cần kiểm tra",
}


def load_project_data(folder: Path) -> dict:
    """Đọc `du_an.json` trong thư mục dự án. Không có thì báo rõ."""
    data_file = folder / "du_an.json"
    if not data_file.is_file():
        raise ProjectError(f"Thư mục này chưa có du_an.json: {folder}")
    return json.loads(data_file.read_text(encoding="utf-8-sig"))


class ClaimStudioPage(Page):
    key = "claim_studio"
    title = "Claim Studio"

    def __init__(self, window):
        super().__init__(window)
        self.project_path: Path | None = None
        self.project: Project | None = None
        self.scene_prompts: dict[int, str] = {}
        self.total_seconds = 0.0
        self.video_prompts: dict[int, str] = {}
        self.lines: dict[int, str] = {}
        self._running = False

        lay = scroll_page(self)
        lay.addWidget(page_header("Claim Studio", "Claim Studio",
                                  "Mở một dự án đã duyệt rồi tạo ảnh hoặc video hàng loạt. Viết kịch bản làm bằng plugin trong Claude."))

        # 0. Claude viết kịch bản và đề xuất ý
        write_frame, write = section("0. Viết kịch bản bằng Claude")
        self.sample_box = QTextEdit()
        self.sample_box.setPlaceholderText("Dán kịch bản mẫu vào đây (cả kịch bản, không chỉ một đoạn)…")
        self.sample_box.setMinimumHeight(110)
        write.addWidget(self.sample_box)
        self.propose_btn = button("Đề xuất 10 ý", primary=True, icon="zap", slot=self.propose_ideas)
        self.write_status = label("", "muted")
        write.addWidget(row(self.propose_btn, self.write_status, None, stretch_end=False))
        self.ideas_box = QTextEdit()
        self.ideas_box.setReadOnly(True)
        self.ideas_box.setPlaceholderText("10 ý sẽ hiện ở đây. Duyệt bằng cách nhập mã ý, ví dụ 03.")
        self.ideas_box.setMinimumHeight(160)
        write.addWidget(self.ideas_box)
        self.idea_no = QLineEdit()
        self.idea_no.setPlaceholderText("Mã ý, ví dụ 03")
        self.idea_no.setMaximumWidth(140)
        self.draft_btn = button("Duyệt và viết kịch bản", primary=True, icon="check", slot=self.draft_project)
        write.addWidget(row(field("Ý đã duyệt", self.idea_no), self.draft_btn, None, stretch_end=False))
        self.export_btn = button("Xuất prompt cho dự án đang mở", icon="folder", slot=self.export_prompts)
        write.addWidget(row(self.export_btn, None, stretch_end=False))
        self._ideas_text = ""
        lay.addWidget(write_frame)

        # 1. Dự án
        proj_frame, proj = section("1. Dự án")
        self.project_label = label("Chưa mở dự án.", "muted")
        self.open_btn = button("Mở dự án…", primary=True, icon="folder", slot=self.choose_project)
        proj.addWidget(row(self.open_btn, self.project_label, None, stretch_end=False))
        self.project_note = note("Chọn thư mục kịch bản có du_an.json (cấu trúc giống examples/mau.json).", "accent")
        proj.addWidget(self.project_note)
        lay.addWidget(proj_frame)

        # 2. Tạo
        make_frame, make = section("2. Tạo hàng loạt")
        self.kind = QComboBox()
        self.kind.addItem("Ảnh", "image")
        self.kind.addItem("Video", "video")
        self.kind.currentIndexChanged.connect(self._on_kind_changed)
        self.quality = QComboBox()
        self.parallel = QSpinBox()
        self.parallel.setRange(1, MAX_PARALLEL)
        self.parallel.setValue(12)  # đúng số prompt mỗi đợt: gửi liên tục, tải từng cảnh khi xong
        self.parallel.setToolTip(f"Số cảnh gửi cùng lúc, từ 1 đến {MAX_PARALLEL}. Flow báo quá nhiều lượt thì tự giảm.")
        make.addWidget(row(field("Loại", self.kind), field("Chất lượng", self.quality),
                           field("Số luồng", self.parallel), None, stretch_end=False))
        self.run_btn = button("Chạy", primary=True, icon="zap", slot=self.toggle_run)
        self.status_label = label("", "muted")
        make.addWidget(row(self.run_btn, self.status_label, None, stretch_end=False))
        self.cost_note = note("", "accent")
        make.addWidget(self.cost_note)
        lay.addWidget(make_frame)
        self._on_kind_changed()

        # 3. Cảnh
        scene_frame, scenes = section("3. Cảnh")
        self.table = table(["Cảnh", "Lời thoại", "Trạng thái"], stretch_col=1)
        self.table.setMinimumHeight(260)
        scenes.addWidget(self.table)
        lay.addWidget(scene_frame)

        self.timer = QTimer(self, interval=1500, timeout=self._poll)

    # ---- Claude viết kịch bản ----
    def propose_ideas(self):
        sample = self.sample_box.toPlainText().strip()
        if len(sample) < 40:
            self.toast("Dán kịch bản mẫu đủ dài trước khi đề xuất.", error=True)
            return
        self.write_status.setText("Claude đang đọc kịch bản và đề xuất 10 ý…")
        self.post("/api/claim-studio/propose", {"sample": sample}, refresh=False, timeout=900,
                  done=self._on_ideas)

    def _on_ideas(self, result):
        self._ideas_text = str((result or {}).get("ideas") or "")
        self.ideas_box.setPlainText(self._ideas_text)
        self.write_status.setText("Đã có 10 ý. Nhập mã ý muốn duyệt rồi bấm Duyệt và viết kịch bản.")

    def draft_project(self):
        number = self.idea_no.text().strip()
        if not self._ideas_text:
            self.toast("Chưa có ý nào. Bấm Đề xuất 10 ý trước.", error=True)
            return
        if not number:
            self.toast("Nhập mã ý đã duyệt, ví dụ 03.", error=True)
            return
        base = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu dự án")
        if not base:
            return
        self.write_status.setText(f"Claude đang viết dự án theo ý {number}…")
        body = {"sample": self.sample_box.toPlainText().strip(), "ideas": self._ideas_text,
                "idea_no": number, "base": base}
        self.post("/api/claim-studio/draft", body, refresh=False, timeout=900, done=self._on_drafted)

    def _on_drafted(self, result):
        folder = Path((result or {}).get("folder") or "")
        self.write_status.setText(f"Đã tạo dự án {folder.name} với {(result or {}).get('scenes', 0)} cảnh.")
        if folder.is_dir():
            self.open_project(folder)

    def export_prompts(self):
        if not self.project_path:
            self.toast("Hãy mở một dự án trước.", error=True)
            return
        self.post("/api/claim-studio/export", {"project": str(self.project_path)}, refresh=False,
                  ok_message="Đã xuất prompt vào thư mục Prompt của dự án.")

    # ---- dự án ----
    def choose_project(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục kịch bản")
        if not folder:
            return
        self.open_project(Path(folder))

    def open_project(self, folder: Path):
        try:
            data = load_project_data(folder)
            scenes, total = P.build_scenes(data)
        except (ProjectError, ValueError, KeyError, json.JSONDecodeError) as error:
            self.toast(f"Không mở được dự án: {error}", error=True)
            return
        self.project_path = folder
        self.scene_prompts = {int(s.number): s.image_prompt for s in scenes}
        self.video_prompts = {int(s.number): s.video_prompt for s in scenes}
        self.lines = {int(s.number): s.line for s in scenes}
        self.total_seconds = total
        self.project_label.setText(f"{folder.name} · {len(scenes)} cảnh · {total:g} giây")
        self._fill_rows_waiting()
        self._poll()

    # ---- tạo ----
    def _on_kind_changed(self, *_args):
        kind = self.kind.currentData() or "image"
        self.quality.clear()
        for value, text in QUALITY[kind]:
            self.quality.addItem(text, value)
        if kind == "video":
            self.cost_note.text.setText("Trước khi tạo video, trang sẽ báo số clip và credit dự kiến rồi chờ bạn đồng ý.")
        else:
            self.cost_note.text.setText("Ảnh được tạo trên Google Flow. Trước khi chạy, trang sẽ kiểm tra dòng tín dụng phải là 0.")
        self.cost_note.setVisible(True)

    def toggle_run(self):
        if self._running:
            self.post("/api/claim-studio/stop", {}, refresh=False,
                      done=lambda _r: self.status_label.setText("Đang dừng sau cảnh hiện tại…"))
            return
        if not self.project_path:
            self.toast("Hãy mở một dự án trước.", error=True)
            return
        body = {"project": str(self.project_path), "kind": self.kind.currentData() or "image",
                "quality": self.quality.currentData() or "1k", "parallel": self.parallel.value()}
        self.post("/api/claim-studio/start", body, refresh=False, done=self._started)

    def _started(self, _result):
        self._running = True
        self.run_btn.setText("Dừng")
        self.status_label.setText(f"Đang chạy, tối đa {self.parallel.value()} luồng.")
        self.timer.start()
        self._poll()

    def _poll(self):
        if not self.project_path:
            return
        path = f"/api/claim-studio/state?project={quote(str(self.project_path))}"
        self.call(lambda: self.api.get(path), done=self._render, quiet=True, refresh=False)

    def _fill_rows_waiting(self):
        fill(self.table, [[str(n), self.lines.get(n, ""), STATE_TEXT[J.WAITING]] for n in sorted(self.scene_prompts)])

    def _render(self, state):
        rows = state.get("rows") or []
        fill(self.table, [[str(r["scene"]), self.lines.get(r["scene"], ""), STATE_TEXT.get(r["state"], r["state"])] for r in rows])
        if state.get("error"):
            self.status_label.setText(f"Lỗi: {state['error']}")
        if not state.get("running") and self._running:
            self._running = False
            self.timer.stop()
            self.run_btn.setText("Chạy")
            report = state.get("report") or {}
            text = f"Xong: {len(report.get('done', []))} cảnh, lỗi {len(report.get('errors', {}))}, cần kiểm tra {len(report.get('uncertain', []))}"
            if report.get("blocked"):
                text += f". Dừng: {report['blocked']}"
            self.status_label.setText(text)
