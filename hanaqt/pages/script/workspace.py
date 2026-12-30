"""Không gian «Viết kịch bản»: MỘT trang, thanh bước ngang 01–05, chuyển bước tự do không mất dữ liệu.

01 Sườn kịch bản · 02 Viết kịch bản · 03 Viết Prompt · 04 Kiểm duyệt · 05 Xuất kết quả.
Mọi thao tác sản xuất nằm ngay trong trang này — không bước nào mở AI Skill Center. Dữ liệu dự án (bước đang mở, khóa cảnh,
Skill đã chọn…) do `ProjectState` giữ và tự lưu (debounce); nội dung kịch bản là các phiên bản duyệt của backend.
Trang giữ key «agents» để mọi liên kết cũ (Trang chủ, Lịch sử, Thoại phim) vẫn mở đúng nơi.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QInputDialog, QProgressBar, QStackedWidget, QVBoxLayout, QWidget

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
        self.auto = None          # lần «Chạy tự động» đang theo dõi: {"project": tên dự án, "tries": số lần tìm bản duyệt}
        self._ticks = 0

        self.outline = OutlinePanel(window)
        self.script = AgentsPage(window)
        self.script.set_embedded()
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

        for panel in (self.outline, self.prompts, self.review, self.export):
            panel.task_started.connect(self.track_task)
            panel.data_changed.connect(self.refresh_status)
        self.outline.data_changed.connect(self.refresh_projects)
        self.outline.auto_requested.connect(self.start_auto)
        self.outline.engine_hint = self._engine_hint
        self.outline.engine_options = self._engine_options
        self.script.run_finished.connect(self._script_done)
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
        self.btn_new.setToolTip("Bắt đầu dự án mới: chọn sườn và bấm «Chạy tự động» ở bước 01.")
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
        for b in (self.btn_new, self.btn_dup):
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
        # tiến độ lần chạy Agent: đang ở phần nào + bao nhiêu % (chỉ hiện khi có lần chạy)
        self.run_box = QWidget()
        rl = QVBoxLayout(self.run_box)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(4)
        self.run_text = label("", "strong", wrap=False)
        rl.addWidget(self.run_text)
        self.run_bar = QProgressBar()
        self.run_bar.setRange(0, 100)
        self.run_bar.setTextVisible(False)
        self.run_bar.setFixedHeight(8)
        rl.addWidget(self.run_bar)
        self.run_box.hide()
        lay.addWidget(self.run_box)
        return box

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
        self.script.load_workflows()   # biết Agent nào đã cài để «Chạy tự động» chọn engine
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
        if remember and self.project.project() is not None:
            self.project.set_step(step)
        if self.visible_now:
            self.panels[step].on_show()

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
        self.toast("Dự án mới: chọn sườn, nhập chủ đề rồi bấm «Chạy tự động».")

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
            if file == self.project.current:     # đã đổi dự án trong lúc chờ: bỏ kết quả của dự án cũ
                self._apply_status(v)

        def fail(e):
            if file != self.project.current:
                return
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
        busy = bool(self.task_id) or bool((self.script.wf["status"] or {}).get("running"))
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

    # ------------------------------------------------------------------ chạy tự động: sườn → kịch bản + prompt → kiểm duyệt
    def _engine_hint(self):
        engine = self.script.engine_auto()
        return {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}.get(engine, "chưa cài Claude Code / Codex / Gemini CLI")

    def _sync_engines(self):
        have = tuple(k for _n, k in self._engine_options())
        if have != getattr(self, "_engines_seen", None):
            self._engines_seen = have
            self.outline.refresh_engines()

    def _engine_options(self):
        eng = self.script.wf["engines"] or {}
        names = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}
        return [(n, k) for k, n in names.items() if eng.get(k)]

    def start_auto(self, req):
        """Giao Agent viết kịch bản + prompt theo sườn đã chọn. Xong thì tự mở bước Kiểm duyệt (không tự duyệt, không tự chạy video)."""
        if self.auto is not None or (self.script.wf["status"] or {}).get("running"):
            return self.toast("Đang có một lần viết kịch bản chạy. Chờ xong hoặc bấm Dừng.", True)
        engine = req.get("engine") or ""
        if not (self.script.wf["engines"] or {}).get(engine):
            engine = self.script.engine_auto()
        if not engine:
            self.script.load_workflows()
            return self.toast("Chưa thấy Claude Code / Codex / Gemini CLI trên máy. Cài một trong ba rồi thử lại.", True)

        def started(r):
            self.auto = {"project": str(r.get("project") or ""), "tries": 0}
            self.go("script", remember=False)
            self.toast(f"Đã bắt đầu viết «{self.auto['project']}» bằng {({"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}).get(engine, engine)}. Xong sẽ tự mở bước Kiểm duyệt.")
            self._tick()
        self.script.start_outline(engine, req.get("slug"), req.get("topic"), req.get("characters") or "", req.get("seconds") or 120,
                                  started, lambda e: self.toast(str(e), True))

    def _script_done(self, code):
        if self.auto is None:
            return
        if code != 0:
            self.toast("Agent dừng giữa chừng. Xem nhật ký ở bước 02; sửa chủ đề / sườn rồi chạy lại.", True)
            self.auto = None
            return
        self._open_written()

    def _open_written(self):
        """Tìm bản duyệt vừa được backend mở (output/<dự án>/hanamedia_<dự án>.json) rồi chuyển tới bước Kiểm duyệt."""
        auto = self.auto
        if auto is None:
            return
        project = auto["project"]

        def got(r):
            items = list((r or {}).get("items") or [])
            hit = next((i for i in items if str(i.get("file") or "").replace("\\", "/").endswith(f"hanamedia_{project}.json")), None)
            if hit:
                self.auto = None
                self.files = items
                self._fill_picker()
                self.open_project(hit["file"], step="review")
                self.toast("Kịch bản + prompt đã viết xong và kiểm theo sườn. Xem lại rồi bấm «Duyệt & chuyển sang Tạo video hàng loạt».")
            else:
                self._retry_open()

        run_async(lambda: self.review.c("reviews"), got, lambda _e: self._retry_open())

    def _retry_open(self):
        auto = self.auto
        if auto is None:
            return
        auto["tries"] += 1
        if auto["tries"] > 8:
            self.auto = None
            return self.toast("Agent đã xong nhưng chưa thấy kết quả trong output/. Mở dự án ở ô trên cùng hoặc xem nhật ký bước 02.", True)
        QTimer.singleShot(1500, self._open_written)

    # ------------------------------------------------------------------ AI đang chạy / tự lưu
    def track_task(self, tid):
        self.task_id = str(tid or "")
        self._tick()

    def _tick(self):
        self._ticks += 1
        self._update_run()
        self._sync_engines()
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
        return bool(getattr(self.script, "claude_busy", False) or getattr(self.script, "script_busy", False)
                    or (self.script.wf["status"] or {}).get("running"))

    def _update_run(self):
        """Đầu không gian: «Bước i/n: <phần> · %» của lần Agent đang chạy (kể cả khi đang ở bước khác)."""
        running = bool((self.script.wf["status"] or {}).get("running"))
        if (self.auto is not None or running) and self._ticks % 2 == 0:
            self.script.poll_agents(force=True)   # 3 giây một lần, kể cả khi bước 02 không hiện
        text, pct, live = self.script.progress_line()
        show = bool(text) and (live or self.auto is not None)
        self.run_box.setVisible(show)
        if show:
            self.run_text.setText(text)
            self.run_bar.setValue(pct)

    def _set_ai(self, on):
        if on != self._ai_busy:
            self._ai_busy = on
        self.ai_pill.set("AI đang chạy" if on else "AI rảnh", "accent" if on else "muted")
        self.stop_btn.setVisible(bool(self.task_id) or bool((self.script.wf["status"] or {}).get("running")))

    def stop_ai(self):
        if (self.script.wf["status"] or {}).get("running"):
            self.auto = None
            return self.script.wf_stop_run()
        if not self.task_id:
            return
        tid = self.task_id
        run_async(lambda: self.review.c("task-stop", {"id": tid}), lambda _r: (self.toast("Đã dừng tác vụ."), self._tick()),
                  lambda e: self.toast(str(e), True))

