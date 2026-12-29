"""Claim Studio: chọn một dự án kịch bản, tạo ảnh hoặc video hàng loạt trên Google Flow.

Trang chỉ nhận dự án đã duyệt (có `du_an.json`). Viết kịch bản và prompt làm bằng plugin trong Claude.
Bộ điều khiển Google Flow thật chưa được nối ở bước này: nút Chạy báo rõ điều đó thay vì giả vờ chạy.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QFileDialog, QSpinBox

from ..base import Page, scroll_page
from ..widgets import button, field, fill, label, note, page_header, row, section, table
from runner.claim_studio import jobs as J
from runner.claim_studio import prompts as P
from runner.claim_studio.project import Project, ProjectError
from runner.claim_studio.runner import MAX_PARALLEL, ClaimRunner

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
        self.store: J.JobStore | None = None
        self.video_prompts: dict[int, str] = {}
        self.lines: dict[int, str] = {}
        self.runner: ClaimRunner | None = None
        self.worker: threading.Thread | None = None

        lay = scroll_page(self)
        lay.addWidget(page_header("Claim Studio", "Claim Studio",
                                  "Mở một dự án đã duyệt rồi tạo ảnh hoặc video hàng loạt. Viết kịch bản làm bằng plugin trong Claude."))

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
        self.parallel.setValue(1)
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

        self.timer = QTimer(self, interval=1500, timeout=self.refresh_table)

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
        self.project = Project.open_or_create(folder.parent, folder.name)
        self.scene_prompts = {int(s.number): s.image_prompt for s in scenes}
        self.video_prompts = {int(s.number): s.video_prompt for s in scenes}
        self.lines = {int(s.number): s.line for s in scenes}
        self.total_seconds = total
        self.store = J.JobStore(folder / "claim_jobs.sqlite3")
        self.project_label.setText(f"{folder.name} · {len(scenes)} cảnh · {total:g} giây")
        self.refresh_table()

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
        if self.runner and self.worker and self.worker.is_alive():
            self.runner.stop_event.set()
            self.status_label.setText("Đang dừng sau cảnh hiện tại…")
            return
        if not self.project:
            self.toast("Hãy mở một dự án trước.", error=True)
            return
        driver = self.make_driver()
        if driver is None:
            self.status_label.setText("Chưa nối bộ điều khiển Google Flow.")
            self.toast("Bộ điều khiển Google Flow chưa được nối. Đây là bước sau.", error=True)
            return
        kind = self.kind.currentData()
        prompts = self.scene_prompts if kind == "image" else self.video_prompts
        self.runner = ClaimRunner(self.project, self.store, driver)
        self.worker = threading.Thread(target=self._work, args=(kind, prompts), daemon=True)
        self.run_btn.setText("Dừng")
        self.status_label.setText(f"Đang chạy, tối đa {self.parallel.value()} luồng.")
        self.timer.start()
        self.worker.start()

    def make_driver(self):
        """Điểm nối bộ điều khiển Flow thật. Chưa có nên trả về None."""
        return None

    def _work(self, kind: str, prompts: dict):
        report = self.runner.run(kind, prompts, parallel=self.parallel.value())
        self._finished_report = report

    # ---- hiển thị ----
    def refresh_table(self):
        if not self.store or not self.project:
            return
        kind = self.kind.currentData() or "image"
        known = {j.scene: j for j in self.store.list(kind)}
        rows = []
        for scene in sorted(self.scene_prompts):
            job = known.get(scene)
            state = job.state if job else J.WAITING
            if kind == "image" and self.project.has_image(scene):
                state = J.DONE
            if kind == "video" and self.project.has_video(scene):
                state = J.DONE
            rows.append([str(scene), self.lines.get(scene, ""), STATE_TEXT.get(state, state)])
        fill(self.table, rows)
        if self.worker and not self.worker.is_alive():
            self.timer.stop()
            self.run_btn.setText("Chạy")
            report = getattr(self, "_finished_report", None)
            if report:
                self.status_label.setText(
                    f"Xong: {len(report.done)} cảnh, lỗi {len(report.errors)}, cần kiểm tra {len(report.uncertain)}"
                    + (f". Dừng: {report.blocked}" if report.blocked else ""))
                self._finished_report = None
