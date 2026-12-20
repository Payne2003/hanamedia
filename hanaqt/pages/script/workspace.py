"""Không gian «Viết kịch bản»: MỘT trang, thanh bước ngang 01–05, chuyển bước tự do không mất dữ liệu.

01 Sườn kịch bản · 02 Viết kịch bản · 03 Viết Prompt · 04 Kiểm duyệt · 05 Xuất kết quả.
Mọi thao tác sản xuất nằm ngay trong trang này — không bước nào mở AI Skill Center. Dữ liệu dự án (bước đang mở, khóa cảnh,
Skill đã chọn…) do `ProjectState` giữ và tự lưu (debounce); nội dung kịch bản là các phiên bản duyệt của backend.
Trang giữ key «agents» để mọi liên kết cũ (Trang chủ, Lịch sử, Thoại phim) vẫn mở đúng nơi.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QInputDialog, QStackedWidget, QVBoxLayout, QWidget

from ...api import run_async
from ...base import Page
from ...components.workflow_stepper import WorkflowStepper
from ...services.project_state import STEP_NAMES, STEPS, PrefsStore, ProjectState
from ...widgets import Pill, button, card, label
from ..agents import AgentsPage
from .export import ExportPanel
from .outline import OutlinePanel
from .prompts import PromptsPanel
from .review import ReviewPanel

FOOTER = {"outline": ("Tiếp tục viết kịch bản  →", "script"), "script": ("Tiếp tục viết Prompt  →", "prompts")}


class ScriptWorkspace(Page):
    key = "agents"
    title = "Viết kịch bản"

    def __init__(self, window):
        super().__init__(window)
        self.project = ProjectState(PrefsStore(), scheduler=lambda delay, fn: QTimer.singleShot(int(delay * 1000), fn))
        self.step = "outline"
        self.task_id = ""
        self.files = []
        self._ai_busy = False
        self._loading_projects = False

        self.outline = OutlinePanel(window)
        self.script = AgentsPage(window)
        self.prompts = PromptsPanel(window, self.project)
        self.review = ReviewPanel(window)
        self.review.state = self.project
        self.review.fixed_project = True
        self.export = ExportPanel(window, self.project)
        self.export.selection = lambda: set(self.prompts.sel)
        self.panels = {"outline": self.outline, "script": self.script, "prompts": self.prompts,
                       "review": self.review, "export": self.export}

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(10)
        root.addWidget(self._header())
        self.stepper = WorkflowStepper([(k, STEP_NAMES[k]) for k in STEPS])
        self.stepper.step_clicked.connect(self.go)
        root.addWidget(self.stepper)
        self.stack = QStackedWidget()
        for k in STEPS:
            self.stack.addWidget(self.panels[k])
        root.addWidget(self.stack, 1)
        self.footer = self._footer()
        root.addWidget(self.footer)

        for panel in (self.outline, self.prompts, self.review, self.export):
            panel.task_started.connect(self.track_task)
            panel.data_changed.connect(self.refresh_status)
        self.outline.data_changed.connect(self.refresh_projects)
        self.prompts.continue_requested.connect(lambda: self.go("review"))
        self.prompts.scene_changed.connect(self.refresh_status)
        self.review.continue_requested.connect(lambda: self.go("export"))
        self.review.sent_to_studio.connect(self._sent)
        self.export.sent_to_studio.connect(self._sent)

        self.tick = QTimer(self)
        self.tick.setInterval(1500)
        self.tick.timeout.connect(self._tick)
        self.go(self.step, remember=False)

    # ------------------------------------------------------------------ dựng giao diện
    def _header(self):
        box, lay = card()
        lay.setSpacing(8)
        self.picker = QComboBox()
        self.picker.setMinimumWidth(260)
        self.picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.picker.setMinimumContentsLength(24)
        self.picker.setToolTip("Dự án (kết quả trong output/). Đổi dự án không làm mất bản đang sửa — mọi thay đổi đã là phiên bản.")
        self.picker.activated.connect(self._picked)
        self.btn_new = button("Dự án mới", icon="plus", slot=self.new_project)
        self.btn_new.setToolTip("Bắt đầu dự án mới: chọn sườn ở bước 01 hoặc gửi video / ý tưởng ở bước 02.")
        self.btn_save = button("Lưu", icon="check", slot=self.save_now)
        self.btn_save.setToolTip("Lưu ngay trạng thái dự án (Ctrl+S). Phiên bản kịch bản được lưu mỗi lần bấm Lưu ở bước Prompt / Kiểm duyệt.")
        self.btn_dup = button("Nhân bản", icon="copy", slot=self.duplicate_project)
        self.btn_dup.setToolTip("Tạo dự án mới từ bản mới nhất của dự án này (bản mới chưa duyệt).")
        self.save_pill = Pill("Chưa có dự án", "muted")
        self.ai_pill = Pill("AI rảnh", "muted")
        self.stop_btn = button("Dừng", icon="pause", slot=self.stop_ai)
        self.stop_btn.setToolTip("Dừng tác vụ Agent đang chạy.")
        self.stop_btn.hide()
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label("Viết kịch bản", "h2", wrap=False))
        top.addWidget(self.picker, 1)
        for b in (self.btn_new, self.btn_save, self.btn_dup):
            top.addWidget(b)
        lay.addLayout(top)
        status = QHBoxLayout()
        status.setSpacing(8)
        self.progress = label("", "muted", wrap=False)
        status.addWidget(self.progress, 1)
        status.addWidget(self.save_pill)
        status.addWidget(self.ai_pill)
        status.addWidget(self.stop_btn)
        lay.addLayout(status)
        return box

    def _footer(self):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addStretch(1)
        self.next_btn = button("", primary=True, slot=self._next)
        lay.addWidget(self.next_btn)
        w.hide()
        return w

    # ------------------------------------------------------------------ tương thích trang cũ
    def __getattr__(self, name):
        script = self.__dict__.get("script")
        if script is None or name.startswith("__"):
            raise AttributeError(name)
        return getattr(script, name)

    @property
    def script_key(self):
        return self.script.script_key

    @script_key.setter
    def script_key(self, value):
        # Thoại phim đặt lại khóa kịch bản rồi mở trang này để chạy workflow → hiện đúng bước Viết kịch bản.
        self.script.script_key = value
        self.go("script", remember=False)

    # ------------------------------------------------------------------ vòng đời
    def on_state(self, state):
        super().on_state(state)
        self.script.on_state(state)

    def on_show(self):
        super().on_show()
        self.refresh_projects()
        self.panels[self.step].on_show()
        self.tick.start()
        self._tick()

    def on_hide(self):
        super().on_hide()
        self.panels[self.step].on_hide()
        self.tick.stop()
        self.project.flush(force=True)

    # ------------------------------------------------------------------ bước
    def go(self, step, remember=True):
        if step not in self.panels:
            return
        if step != self.step and self.visible_now:
            self.panels[self.step].on_hide()
        self.step = step
        self.stack.setCurrentWidget(self.panels[step])
        self.stepper.set_current(step)
        text, _target = FOOTER.get(step, ("", ""))
        self.footer.setVisible(bool(text))
        self.next_btn.setText(text)
        if remember and self.project.project() is not None:
            self.project.set_step(step)
        if self.visible_now:
            self.panels[step].on_show()

    def _next(self):
        _text, target = FOOTER.get(self.step, ("", ""))
        if not target:
            return
        if target == "prompts" and self.project.project() is None:
            return self.toast("Chưa có kịch bản để viết Prompt. Chọn dự án ở ô trên cùng, hoặc viết kịch bản ở bước này trước.", True)
        self.go(target)

    # ------------------------------------------------------------------ dự án
    def refresh_projects(self, *_):
        if self._loading_projects:
            return
        self._loading_projects = True

        def ok(r):
            self._loading_projects = False
            self.files = list((r or {}).get("items") or [])
            self._fill_picker()

        def fail(_e):
            self._loading_projects = False
        run_async(lambda: self.review.c("reviews"), ok, fail)

    def _fill_picker(self):
        self.picker.blockSignals(True)
        self.picker.clear()
        self.picker.addItem("— Chưa chọn dự án —", "")
        for it in self.files:
            self.picker.addItem(str(it.get("name") or it.get("file")), it.get("file"))
        cur = self.project.current
        self.picker.setCurrentIndex(max(0, self.picker.findData(cur)))
        self.picker.blockSignals(False)
        if cur and self.picker.currentIndex() > 0:
            self._bind(cur)
        self.refresh_status()

    def _picked(self, _index):
        file = self.picker.currentData()
        if file:
            self.open_project(file)
        else:
            self.project.close()
            self._bind("")
            self.refresh_status()

    def open_project(self, file, step=None):
        name = next((str(i.get("name") or "") for i in self.files if i.get("file") == file), "")
        p = self.project.open(file, name)
        self._bind(file)
        idx = self.picker.findData(file)
        if idx >= 0:
            self.picker.blockSignals(True)
            self.picker.setCurrentIndex(idx)
            self.picker.blockSignals(False)
        self.go(step or p.get("step") or "prompts", remember=bool(step))
        self.refresh_status()

    def _bind(self, file):
        self.prompts.set_project(file)
        self.export.set_project(file)
        self.review.ui.update(review=file, scene=0)
        if self.review.visible_now and self.review.info is not None:
            self.review.render()

    def new_project(self):
        self.project.close()
        self._bind("")
        self.picker.setCurrentIndex(0)
        self.go("outline", remember=False)
        self.refresh_status()
        self.toast("Dự án mới: chọn hoặc tạo sườn ở bước 01, rồi viết kịch bản ở bước 02.")

    def save_now(self):
        if self.project.project() is None:
            return self.toast("Chưa mở dự án nào để lưu.")
        self.project.flush(force=True)
        self._tick()
        self.toast("Đã lưu trạng thái dự án (bước, khóa cảnh, Skill). Nội dung cảnh được lưu thành phiên bản ở bước Prompt / Kiểm duyệt.")

    def duplicate_project(self):
        src = self.project.current
        if not src:
            return self.toast("Chọn một dự án để nhân bản.", True)
        cur = self.project.project() or {}
        name, ok = QInputDialog.getText(self, "Nhân bản dự án", "Tên dự án mới:", text=f"{cur.get('name') or 'kich-ban'} copy")
        if not ok or not name.strip():
            return

        def work():
            return self.review.c("review-duplicate", {"file": src, "name": name.strip()})

        def done(v):
            file = v.get("file") or ""
            if not file:
                return self.toast("Backend không trả đường dẫn dự án mới.", True)
            self.project.duplicate(src, file, name.strip())
            self.refresh_projects()
            self.open_project(file, step="prompts")
            self.toast(f"Đã nhân bản thành «{name.strip()}» (chưa duyệt).")
        run_async(work, done, lambda e: self.toast(str(e), True))

    # ------------------------------------------------------------------ trạng thái bước
    def refresh_status(self, *_):
        file = self.project.current
        outline_ok = bool(self.outline.ui.get("outline")) and self.outline.ui["outline"] != "__new" \
            and not str(self.outline.ui["outline"]).startswith("draft:")
        self.stepper.set_state("outline", "done" if outline_ok else "pending", "Đã chọn sườn" if outline_ok else "Chưa chọn sườn")
        if not file:
            for k in ("script", "prompts", "review", "export"):
                self.stepper.set_state(k, "pending", "Chưa có dự án")
            self.progress.setText("Chưa mở dự án")
            return

        def got(v):
            self._apply_status(v)

        def fail(e):
            self.stepper.set_state("review", "pending", str(e))
            self.stepper.set_state("prompts", "pending", "Chưa mở bản duyệt")
            self.stepper.set_state("script", "done", "Đã có kết quả Agent")
            self.progress.setText("Kết quả chưa mở bản duyệt")
        run_async(lambda: self.review.c("review", {"file": file}), got, fail)

    def _apply_status(self, v):
        scenes = list(v.get("scenes") or [])
        missing = sum(1 for s in scenes if not str((s or {}).get("prompt") or "").strip())
        state = v.get("state")
        p = self.project.project() or {}
        busy = bool(self.task_id)
        self.stepper.set_state("script", "running" if busy else "done", "Agent đang chạy" if busy else f"{len(scenes)} cảnh")
        if not scenes:
            self.stepper.set_state("prompts", "pending", "Chưa có cảnh")
        elif missing:
            self.stepper.set_state("prompts", "error", f"{missing} cảnh thiếu prompt")
        else:
            self.stepper.set_state("prompts", "done", f"{len(scenes)} prompt")
        if state == "Approved":
            self.stepper.set_state("review", "done", "Đã duyệt")
        elif state:
            self.stepper.set_state("review", "review", "Cần duyệt")
        else:
            self.stepper.set_state("review", "pending", "Chưa mở bản duyệt")
        self.stepper.set_state("export", "done" if p.get("exported") else "pending", "Đã chuyển / xuất" if p.get("exported") else "Chưa xuất")
        self.progress.setText(f"{len(scenes)} cảnh · {len(scenes) - missing} có prompt · {'đã duyệt' if state == 'Approved' else 'chưa duyệt'}")

    def _sent(self, file):
        if self.project.project(file) is not None:
            self.project.set("exported", time.time(), file=file)
        self.refresh_status()

    # ------------------------------------------------------------------ AI đang chạy / tự lưu
    def track_task(self, tid):
        self.task_id = str(tid or "")
        self._tick()

    def _tick(self):
        pr = self.project
        if pr.project() is None:
            self.save_pill.set("Chưa có dự án", "muted")
        elif pr.pending:
            self.save_pill.set("Đang lưu…", "warn")
        elif pr.saved_at:
            self.save_pill.set("Đã lưu " + time.strftime("%H:%M:%S", time.localtime(pr.saved_at)), "ok")
        else:
            self.save_pill.set("Đã lưu", "ok")
        if self.task_id:
            tid = self.task_id

            def got(t):
                if tid != self.task_id:
                    return
                if t.get("state") != "Running":
                    self.task_id = ""
                    self._set_ai(bool(self._script_busy()))
                    self.refresh_status()
                else:
                    self._set_ai(True)
            run_async(lambda: self.review.c("task", {"id": tid}), got, lambda _e: None)
        else:
            self._set_ai(self._script_busy())

    def _script_busy(self):
        return bool(getattr(self.script, "claude_busy", False) or getattr(self.script, "script_busy", False))

    def _set_ai(self, on):
        if on != self._ai_busy:
            self._ai_busy = on
        self.ai_pill.set("AI đang chạy" if on else "AI rảnh", "accent" if on else "muted")
        self.stop_btn.setVisible(bool(self.task_id))

    def stop_ai(self):
        if not self.task_id:
            return
        tid = self.task_id
        run_async(lambda: self.review.c("task-stop", {"id": tid}), lambda _r: (self.toast("Đã dừng tác vụ."), self._tick()),
                  lambda e: self.toast(str(e), True))

