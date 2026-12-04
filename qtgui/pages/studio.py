"""Studio · Video Queue (studioView + jobView của bản web): hàng đợi Muse / Veo và khung tạo video."""
import re
import time
import uuid

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QVBoxLayout, QWidget)

from ..api import run_async
from ..base import Page
from ..settings_store import prefs
from ..widgets import button, card, confirm, fill, label, row, table

STATUS = {"waiting": "Chờ", "running": "Đang chạy", "done": "Xong", "error": "Lỗi"}
VEO_STAGES = {"waiting": "Đang chờ", "preparing": "Đang chuẩn bị", "submitted": "Đang tạo", "done": "Đã tải",
              "error": "Lỗi", "uncertain": "Chưa rõ kết quả"}
ASPECTS = [("16:9", "16:9 Ngang"), ("9:16", "9:16 Dọc"), ("1:1", "1:1 Vuông"), ("4:3", "4:3"), ("3:4", "3:4"), ("", "Để Muse tự chọn")]
DURATIONS = [("10", "10 giây"), ("8", "8 giây"), ("6", "6 giây"), ("5", "5 giây"), ("4", "4 giây"), ("3", "3 giây"),
             ("2", "2 giây"), ("", "Để Muse tự chọn")]
RESOLUTIONS = [("4K", "4K Ultra HD"), ("1080p", "1080p Full HD"), ("720p", "720p HD"), ("", "Giữ nguyên của Muse")]


def combo(items, current=None):
    c = QComboBox()
    for value, text in items:
        c.addItem(text, value)
    if current is not None:
        i = c.findData(current)
        if i >= 0:
            c.setCurrentIndex(i)
    return c


def post_label(p):
    if not p:
        return ""
    if p == "running":
        return "⏳ đang nâng"
    if p.startswith("upscaled:"):
        return "✓ đã nâng " + p[9:]
    if p.startswith("ok:"):
        return "✓ đủ " + p[3:]
    if p.startswith("error:"):
        return "⚠ lỗi nâng"
    return ""


def job_progress(job, now=None):
    """Cùng công thức với jobProgress() của web/app.js."""
    now = now or time.time()
    if job.get("status") == "done":
        return 100
    progress = int(float(job.get("progress") or 0))
    if job.get("status") != "running":
        return progress
    if job.get("phase") == "Muse đang tạo video":
        elapsed = max(0, now - float(job.get("updated") or now))
        return min(90, max(progress, 20 + int(elapsed * .2)))
    return min(99, progress)


def split_prompts(text, mode):
    if mode == "blank":
        parts = re.split(r"\r?\n\s*\r?\n", text)
    elif mode == "custom":
        parts = re.split(r"^\s*---\s*$", text, flags=re.M)
    else:
        parts = re.split(r"\r?\n", text)
    return [p.strip() for p in parts if p.strip()]


def ordered_prompts(jobs):
    first = {}
    for j in jobs:
        t = float(j.get("created") or 0)
        if j.get("batch") not in first or t < first[j.get("batch")]:
            first[j.get("batch")] = t
    jobs = sorted(jobs, key=lambda j: (first.get(j.get("batch"), 0), str(j.get("batch")), float(j.get("ordinal") or 0),
                                       float(j.get("created") or 0)))
    return [str(j.get("prompt") or "").strip() for j in jobs if str(j.get("prompt") or "").strip()]


class StudioPage(Page):
    key = "studio"
    title = "Studio · Video Queue"

    def __init__(self, window):
        super().__init__(window)
        self.provider = "muse"
        self.filter = "all"
        self.veo = {"jobs": [], "running": False}
        self.visible = []
        self.selected = set()
        self.busy = False
        self.parallel_max = 0
        self.pending_batch = prefs.get_json("huy-runner-pending")
        self._signature = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        # thanh trên: Muse/Veo, thư mục lưu, số liệu
        self.provider_group = QButtonGroup(self)
        self.btn_muse = QPushButton("Muse")
        self.btn_veo = QPushButton("Veo 3")
        for b, p in ((self.btn_muse, "muse"), (self.btn_veo, "veo")):
            b.setCheckable(True)
            b.setProperty("tab", True)
            b.clicked.connect(lambda _=False, p=p: self.set_provider(p))
            self.provider_group.addButton(b)
        self.btn_muse.setChecked(True)
        self.folder = label("Chưa chọn thư mục lưu", "muted", wrap=False)
        self.stats = label("", "muted", wrap=False)
        outer.addWidget(row(self.btn_muse, self.btn_veo, button("📁 Chọn thư mục lưu", slot=self.pick_folder),
                            button("↗ Mở thư mục", slot=lambda: self.post("/api/open-folder", refresh=False)),
                            self.folder, None, self.stats, stretch_end=False))

        split = QSplitter(Qt.Horizontal)
        outer.addWidget(split, 1)

        # ---- hàng đợi ----
        queue, ql = card()
        self.heading = label("Hàng đợi", "h1", wrap=False)
        self.hint = label("", "muted")
        self.run_btn = button("▶ Chạy", primary=True, slot=self.run)
        self.pause_btn = button("■ Dừng", slot=self.pause)
        ql.addWidget(row(self.heading, None, button("⧉ Copy tất cả prompt", slot=self.copy_all), self.run_btn, self.pause_btn,
                         stretch_end=False))
        ql.addWidget(self.hint)
        self.filter_group = QButtonGroup(self)
        self.filter_buttons = {}
        filters = []
        for key, text in (("all", "Tất cả"), ("waiting", "Chờ"), ("running", "Đang chạy"), ("done", "Xong"), ("error", "Lỗi")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setProperty("tab", True)
            b.clicked.connect(lambda _=False, k=key: self.set_filter(k))
            self.filter_group.addButton(b)
            self.filter_buttons[key] = b
            filters.append(b)
        self.filter_buttons["all"].setChecked(True)
        self.search = QLineEdit()
        self.search.setPlaceholderText("⌕ Tìm tên, prompt…")
        self.search.textChanged.connect(self.render)
        ql.addWidget(row(*filters, None, self.search, stretch_end=False))
        self.select_all = QCheckBox("Chọn tất cả")
        self.select_all.clicked.connect(self.toggle_all)
        self.delete_btn = button("▤ Xóa 0", danger=True, slot=self.delete_selected)
        ql.addWidget(row(self.select_all, self.delete_btn))
        self.table = table(["", "#", "Trạng thái", "Tiến độ", "Prompt", "Tài khoản", "Thao tác"], stretch_col=4)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.open_job(r))
        ql.addWidget(self.table, 1)
        self.shown = label("", "muted")
        ql.addWidget(self.shown)
        split.addWidget(queue)

        # ---- khung tạo ----
        comp, cl = card()
        comp.setMinimumWidth(300)
        comp.setMaximumWidth(420)
        cl.addWidget(label("Tạo video", "h2"))
        self.veo_box = QWidget()
        vf = QFormLayout(self.veo_box)
        vf.setContentsMargins(0, 0, 0, 0)
        self.veo_model = combo([(m, m) for m in ("Veo 3.1 - Fast", "Veo 3.1 - Quality", "Veo 3.1 - Lite")])
        self.veo_aspect = combo([("16:9", "16:9"), ("9:16", "9:16")])
        vf.addRow("Mô hình Veo", self.veo_model)
        vf.addRow("Tỉ lệ", self.veo_aspect)
        vf.addRow(label("Mỗi video dài 8 giây.", "muted"))
        self.veo_box.hide()
        cl.addWidget(self.veo_box)
        self.count = label("0 tác vụ", "muted")
        cl.addWidget(row(QLabel("Prompt"), None, self.count, stretch_end=False))
        self.prompts = QPlainTextEdit()
        self.prompts.setPlaceholderText("Mỗi dòng là một prompt. Viết mô tả video bạn muốn tạo…")
        self.prompts.setPlainText(prefs.get("huy-runner-draft", ""))
        self.prompts.textChanged.connect(self.count_prompts)
        cl.addWidget(self.prompts, 1)

        self.muse_box = QWidget()
        mf = QFormLayout(self.muse_box)
        mf.setContentsMargins(0, 0, 0, 0)
        saved = prefs.get_json("hana-video-settings") or {}
        self.separator = combo([("line", "Mỗi dòng một prompt"), ("blank", "Dòng trống"), ("custom", "---")])
        self.separator.currentIndexChanged.connect(self.count_prompts)
        self.v_aspect = combo(ASPECTS, saved.get("aspect", "16:9"))
        self.v_duration = combo(DURATIONS, str(saved.get("duration") or "10") if saved.get("duration") != 0 else "")
        self.v_resolution = combo(RESOLUTIONS, saved.get("resolution", "1080p"))
        self.v_project = QLineEdit(saved.get("folder", ""))
        self.v_project.setMaxLength(80)
        self.v_project.setPlaceholderText("Trống = tự đặt theo ngày giờ")
        self.v_account = QComboBox()
        self.v_account.addItem("Xoay vòng nick", None)
        self.v_stitch = QCheckBox("Tự ghép thành một video dài")
        self.v_stitch.setChecked(bool(saved.get("stitch")))
        self.parallel = QComboBox()
        self.machine = label("", "muted")
        self.cost = QDoubleSpinBox()
        self.cost.setRange(0.01, 100000)
        self.cost.setValue(1)
        self.operation = combo([("auto", "Tự gửi prompt & tải video"), ("assisted", "Điền sẵn prompt để tôi gửi & tải")])
        self.headless = QCheckBox("Chạy ẩn cửa sổ Chrome")
        mf.addRow("Ký tự ngăn cách", self.separator)
        mf.addRow("Tỉ lệ khung", self.v_aspect)
        mf.addRow("Thời lượng mỗi cảnh", self.v_duration)
        mf.addRow("Độ phân giải", self.v_resolution)
        mf.addRow("Tên dự án", self.v_project)
        mf.addRow("Nick Muse xử lý", self.v_account)
        mf.addRow(self.v_stitch)
        mf.addRow("Số luồng", self.parallel)
        mf.addRow(self.machine)
        mf.addRow("Credit dự kiến / video", self.cost)
        mf.addRow("Cách chạy", self.operation)
        mf.addRow(self.headless)
        for w in (self.v_aspect, self.v_duration, self.v_resolution, self.v_account):
            w.currentIndexChanged.connect(self.save_video_settings)
        self.v_stitch.toggled.connect(self.save_video_settings)
        self.v_project.editingFinished.connect(self.save_video_settings)
        cl.addWidget(self.muse_box)
        self.create_btn = button("▶ Chạy ngay các luồng", primary=True, slot=lambda: self.add_jobs(True))
        self.add_btn = button("Chỉ thêm vào hàng đợi", slot=lambda: self.add_jobs(False))
        cl.addWidget(self.create_btn)
        cl.addWidget(self.add_btn)
        split.addWidget(comp)
        split.setStretchFactor(0, 1)

        self.veo_timer = QTimer(self, interval=2500, timeout=self.load_veo)
        self.count_prompts()

    # ---- trạng thái ----
    def on_state(self, state):
        super().on_state(state)
        engine = state.get("engine") or {}
        self.folder.setText(engine.get("output_folder") or "Chưa chọn thư mục lưu")
        self._hardware(engine)
        self._accounts(state.get("accounts") or [])
        if self.provider == "muse":
            self.render()

    def _hardware(self, engine):
        hw = engine.get("hardware")
        if not hw:
            return
        mx = int(engine.get("max_parallel") or 1)
        if mx != self.parallel_max:
            prev = self.parallel.currentData() or 0
            first = not self.parallel_max
            self.parallel_max = mx
            self.parallel.clear()
            for i in range(1, mx + 1):
                self.parallel.addItem(f"{i} tài khoản", i)
            self.parallel.setCurrentIndex((mx if first else min(prev or mx, mx)) - 1)
        ram = f"RAM {hw.get('ram_gb')} GB" if hw.get("ram_gb") else "RAM ?"
        gpu = f", GPU {hw['gpu']}" if hw.get("gpu") else ""
        self.machine.setText(f"Máy này: {ram}, CPU {hw.get('cores')} nhân{gpu} → tối đa {mx} luồng.")

    def _accounts(self, accounts):
        current = self.v_account.currentData()
        wanted = [(None, "Xoay vòng nick")] + [(a["id"], f"Tài khoản {i + 1} · {a.get('email', '')}") for i, a in enumerate(accounts)]
        if [self.v_account.itemData(i) for i in range(self.v_account.count())] != [w[0] for w in wanted]:
            self.v_account.blockSignals(True)
            self.v_account.clear()
            for value, text in wanted:
                self.v_account.addItem(text, value)
            saved = (prefs.get_json("hana-video-settings") or {}).get("account_id")
            i = self.v_account.findData(current or saved)
            self.v_account.setCurrentIndex(max(0, i))
            self.v_account.blockSignals(False)

    def on_show(self):
        super().on_show()
        if self.provider == "veo":
            self.load_veo()
            self.veo_timer.start()

    def on_hide(self):
        super().on_hide()
        self.veo_timer.stop()

    # ---- điều khiển ----
    def set_provider(self, provider):
        self.provider = provider
        self.selected.clear()
        self.set_filter("all")
        self.veo_box.setVisible(provider == "veo")
        self.muse_box.setVisible(provider == "muse")
        if provider == "veo":
            self.load_veo()
            self.veo_timer.start()
        else:
            self.veo_timer.stop()
            self.render()

    def set_filter(self, key):
        self.filter = key
        self.filter_buttons[key].setChecked(True)
        self.render()

    def count_prompts(self):
        n = len(split_prompts(self.prompts.toPlainText(), self.separator.currentData()))
        self.count.setText(f"{n} tác vụ")
        prefs.set("huy-runner-draft", self.prompts.toPlainText())

    def video_options(self):
        return {"aspect": self.v_aspect.currentData(), "duration": int(self.v_duration.currentData() or 0),
                "resolution": self.v_resolution.currentData(), "stitch": self.v_stitch.isChecked(), "characters": [],
                "account_id": self.v_account.currentData(), "folder": self.v_project.text().strip()}

    def save_video_settings(self, *_):
        options = self.video_options()
        prefs.set_json("hana-video-settings", {**options, "fixed": []})

    def start_body(self):
        return {"parallel": int(self.parallel.currentData() or 1), "headless": self.headless.isChecked(),
                "automatic": self.operation.currentData() == "auto"}

    def run(self):
        if self.provider == "veo":
            return self.call(lambda: self.api.post("/api/veo/start", {"provider": self.veo.get("method") or "chrome"}),
                             lambda _r: self.load_veo())
        self.post("/api/start", self.start_body(), ok_message="Đã bật bộ chạy.")

    def pause(self):
        if self.provider == "veo":
            return self.call(lambda: self.api.post("/api/veo/pause", {}), lambda _r: self.load_veo())
        self.post("/api/pause", {}, ok_message="Đã dừng nhận thêm. Tác vụ đang chạy vẫn tiếp tục tải video.")

    def pick_folder(self):
        self.toast("Chọn thư mục trong cửa sổ vừa mở.")
        self.post("/api/folder", {})

    def add_jobs(self, run):
        if self.busy:
            return
        prompts = split_prompts(self.prompts.toPlainText(), self.separator.currentData() if self.provider == "muse" else "line")
        if self.provider == "veo":
            if not 1 <= len(prompts) <= 200:
                return self.toast("Nhập từ 1 đến 200 prompt.", True)
            method = self.veo.get("method") or "chrome"
            body = {"text": "\n".join(prompts), "model": self.veo_model.currentData(), "aspect": self.veo_aspect.currentData(),
                    "provider": method}

            def work():
                self.api.post("/api/veo/enqueue", body)
                if run:
                    self.api.post("/api/veo/start", {"provider": method})
            return self._submit(work, lambda _r: (self.prompts.clear(), self.load_veo()))
        if not prompts:
            return self.toast("Hãy nhập ít nhất một prompt.", True)
        if len(prompts) > 200:
            return self.toast("Mỗi lần thêm tối đa 200 prompt.", True)
        cost = self.cost.value()
        state = self.state or {}
        if run and (not (state.get("engine") or {}).get("output_folder") or not state.get("accounts")):
            return self.toast("Thêm tài khoản và chọn thư mục lưu trước khi chạy.", True)
        options = self.video_options()
        signature = repr([prompts, cost, "text", options])
        # Cùng nội dung → cùng mã batch: backend bỏ qua lần gửi trùng (không tạo job hai lần).
        if not self.pending_batch or self.pending_batch.get("signature") != signature:
            self.pending_batch = {"signature": signature, "id": str(uuid.uuid4())}
        prefs.set_json("huy-runner-pending", self.pending_batch)
        body = {"prompts": prompts, "cost": cost, "mode": "text", "batch": self.pending_batch["id"],
                "images": [[] for _ in prompts], "sources": ["" for _ in prompts], "scene_ids": [None for _ in prompts],
                "options": options}
        start = self.start_body()

        def work():
            self.api.post("/api/jobs", body)
            self.pending_batch = None
            prefs.remove("huy-runner-pending")
            if run:
                self.api.post("/api/start", start)
            return len(prompts)

        def done(n):
            self.prompts.clear()
            self.toast(f"Đã thêm {n} tác vụ{' và bật bộ chạy' if run else ''}.")
        self._submit(work, done)

    def _submit(self, work, done):
        self.busy = True
        self.create_btn.setEnabled(False)
        self.add_btn.setEnabled(False)

        def finish(*_):
            self.busy = False
            self.create_btn.setEnabled(True)
            self.add_btn.setEnabled(True)

        def ok(result):
            finish()
            done(result)
            self.window.refresh()

        def fail(error):
            finish()
            self.toast(error, True)
        run_async(work, ok, fail)

    # ---- Veo ----
    def load_veo(self):
        run_async(lambda: self.api.get("/api/veo"), self._got_veo, lambda e: self.hint.setText(str(e)))

    def _got_veo(self, data):
        self.veo = data or {"jobs": []}
        if self.provider == "veo":
            self.render()

    # ---- vẽ hàng đợi ----
    def _jobs(self):
        if self.provider == "veo":
            method = self.veo.get("method") or "chrome"
            group = lambda j: "running" if j.get("status") in ("preparing", "submitted") else (
                "error" if j.get("status") == "uncertain" else j.get("status"))
            return [dict(j, _group=group(j)) for j in self.veo.get("jobs") or [] if (j.get("provider") or "chrome") == method]
        return [dict(j, _group=j.get("status")) for j in (self.state or {}).get("jobs") or []]

    def render(self):
        if self.provider == "muse" and not self.state:
            return
        jobs = self._jobs()
        counts = {k: 0 for k in STATUS}
        for j in jobs:
            counts[j["_group"]] = counts.get(j["_group"], 0) + 1
        total = len(jobs) if self.provider == "veo" else sum(((self.state or {}).get("totals") or {}).values())
        if self.provider == "muse":
            counts.update((self.state or {}).get("totals") or {})
        labels = {"all": "Tất cả", **STATUS}
        for key, b in self.filter_buttons.items():
            b.setText(f"{labels[key]} {total if key == 'all' else counts.get(key, 0)}")
        self.heading.setText(f"Hàng đợi · {total}")
        query = self.search.text().lower()
        self.visible = [j for j in jobs if (self.filter == "all" or j["_group"] == self.filter)
                        and query in str(j.get("prompt", "")).lower()]
        runnable = ("waiting", "error", "uncertain") if self.provider == "veo" else ("waiting", "done", "error")
        live = {j["id"] for j in jobs if j.get("status") in runnable}
        self.selected &= live
        if self.provider == "veo":
            self.run_btn.setEnabled(not self.veo.get("running"))
            self.pause_btn.setEnabled(bool(self.veo.get("running")) and not self.veo.get("pausing"))
            self.hint.setText(self.veo.get("flow_status") or "Hàng đợi Google Flow")
            self.stats.setText(f"{len(jobs)} tác vụ · {counts.get('done', 0)} file · {counts.get('running', 0)} đang chạy")
        else:
            engine = self.state.get("engine") or {}
            self.run_btn.setEnabled(not engine.get("enabled"))
            self.pause_btn.setEnabled(bool(engine.get("enabled")))
            t = self.state.get("totals") or {}
            if engine.get("enabled"):
                hint = (f"{t.get('running')} tài khoản đang xử lý · {t.get('waiting')} tác vụ đang chờ" if t.get("running") else
                        "Đợi tài khoản sẵn sàng và đủ ngân sách. Kiểm tra mục Tài khoản." if t.get("waiting") else
                        "Đã hết hàng đợi · sẵn sàng nhận prompt mới")
            else:
                hint = ("Đang hoàn tất tác vụ hiện tại; đã dừng nhận thêm" if t.get("running") else
                        "Đã dừng nhận thêm · hàng đợi được giữ lại")
            self.hint.setText(hint + (f" · ⚠ {self.state['assign_hint']}" if self.state.get("assign_hint") else ""))
            running = sum(int(a.get("jobs_running") or (1 if a.get("state") == "busy" else 0)) for a in self.state.get("accounts") or [])
            self.stats.setText(f"{total} tác vụ · {t.get('done', 0)} file · {running} đang chạy")
        accounts = {a["id"]: f"Tài khoản {i + 1}" for i, a in enumerate((self.state or {}).get("accounts") or [])}
        rows = []
        for index, j in enumerate(self.visible):
            box = QCheckBox()
            box.setChecked(j["id"] in self.selected)
            box.setEnabled(j["id"] in live)
            box.toggled.connect(lambda on, i=j["id"]: self._select(i, on))
            bar = QProgressBar()
            bar.setRange(0, 100)
            if self.provider == "veo":
                status = VEO_STAGES.get(j.get("status"), j.get("status"))
                bar.setValue(100 if j.get("status") == "done" else 0)
                bar.setFormat(status)
                account = ""
                name = f"#{len(jobs) - jobs.index(j)} · {j.get('aspect', '')} · 8s"
            else:
                status = STATUS.get(j.get("status"), j.get("status"))
                p = job_progress(j)
                bar.setValue(p)
                caption = "Hoàn thành" if j.get("status") == "done" else (j.get("error") or "Dừng khi gặp lỗi") if j.get("status") == "error" else (j.get("phase") or "")
                bar.setFormat(f"{'~' if j.get('status') == 'running' and j.get('phase') == 'Muse đang tạo video' else ''}{p}% {caption}")
                bar.setToolTip(caption)
                assigned = j.get("account_id") or j.get("assigned_account_id")
                account = accounts.get(assigned) or ("TK đã xóa" if assigned and j.get("status") != "waiting" else
                                                     "⚠ Chưa có TK" if self.state.get("assign_hint") else "Chờ tài khoản")
                spec = " · ".join(x for x in (j.get("aspect"), f"{j['duration']}s" if j.get("duration") else "", j.get("resolution")) if x)
                post = post_label(j.get("post_status")) if j.get("status") == "done" and j.get("resolution") else ""
                name = " · ".join(x for x in (j.get("name", ""), spec, post) if x)
            rows.append([box, name, status, bar, j.get("prompt", ""), account, self._actions(j)])
        fill(self.table, rows)
        self.table.setColumnWidth(3, 220)
        self.delete_btn.setText(f"▤ Xóa {len(self.selected)}")
        self.delete_btn.setEnabled(bool(self.selected))
        selectable = [j for j in self.visible if j["id"] in live]
        self.select_all.setChecked(bool(selectable) and all(j["id"] in self.selected for j in selectable))
        self.shown.setText(f"Hiển thị {len(self.visible)}/{total} tác vụ" + (" · 2.000 tác vụ gần nhất" if total > 2000 else ""))

    def _actions(self, j):
        buttons = [button("⧉", slot=lambda: self._copy(j.get("prompt", "")), tip="Chép prompt")]
        if self.provider == "veo":
            if j.get("status") == "done":
                buttons.append(button("▶ Xem", slot=lambda: self._open(f"/api/veo/file/{j['id']}")))
            if j.get("status") == "error":
                buttons.append(button("↻ Thử lại", slot=lambda: self._veo("/api/veo/retry", {"id": j["id"]})))
        else:
            if j.get("status") == "done" and j.get("output"):
                buttons.append(button("▶ Xem", slot=lambda: self._open(f"/api/media/{j['id']}")))
            if j.get("status") == "error" and not j.get("submitted"):
                buttons.append(button("↻ Chạy lại", slot=lambda: self.post("/api/retry", {"id": j["id"]})))
            if j.get("status") == "done" or (j.get("status") == "error" and j.get("submitted")):
                buttons.append(button("⟳ Tạo lại", slot=lambda: self.rerun(j)))
            if j.get("status") == "error" and j.get("submitted"):
                buttons.append(button("⇩ Lấy video", slot=lambda: self.post(
                    "/api/jobs/fetch", {"id": j["id"]}, ok_message="Đang mở lại cuộc trò chuyện Muse để lấy video…")))
            buttons.append(button("Chi tiết", slot=lambda: self.open_job_id(j["id"])))
        return row(*buttons)

    def _veo(self, path, body):
        self.call(lambda: self.api.post(path, body), lambda _r: self.load_veo(), refresh=False)

    def _select(self, job_id, on):
        (self.selected.add if on else self.selected.discard)(job_id)
        self.delete_btn.setText(f"▤ Xóa {len(self.selected)}")
        self.delete_btn.setEnabled(bool(self.selected))

    def toggle_all(self, on):
        live = ("waiting", "error", "uncertain") if self.provider == "veo" else ("waiting", "done", "error")
        for j in self.visible:
            if j.get("status") in live:
                (self.selected.add if on else self.selected.discard)(j["id"])
        self.render()

    def delete_selected(self):
        ids = list(self.selected)
        if not ids:
            return self.toast("Chọn ít nhất một prompt không chạy để xóa.", True)
        if self.provider == "veo":
            def work():
                for i in ids:
                    self.api.post("/api/veo/delete", {"id": i})
            return self.call(work, lambda _r: (self.selected.clear(), self.load_veo()), refresh=False)
        if not confirm(self, f"Xóa {len(ids)} prompt đã chọn khỏi hàng đợi? File video đã tải sẽ được giữ nguyên trong thư mục lưu."):
            return
        self.post("/api/jobs/delete", {"ids": ids}, done=lambda _r: self.selected.clear(),
                  ok_message=f"Đã xóa {len(ids)} prompt khỏi hàng đợi.")

    def rerun(self, j):
        sent = j.get("status") == "error"
        text = ("Prompt này có thể đã được gửi lên Muse (có thể đã tốn credit). Kiểm tra Muse trước. Vẫn chạy lại?" if sent else
                "Chạy lại prompt này để tạo video mới? Tốn thêm credit Muse; video cũ vẫn giữ trong thư mục lưu.")
        if confirm(self, text):
            self.post("/api/jobs/rerun", {"id": j["id"], "confirmed": sent},
                      ok_message="Đã đưa prompt về hàng Chờ để tạo lại video. Bấm Chạy nếu bộ chạy đang tắt.")

    def copy_all(self):
        prompts = [j.get("prompt") for j in reversed(self.visible)] if self.provider == "veo" else ordered_prompts(self.visible)
        if not prompts:
            return self.toast("Hàng đợi chưa có prompt để chép.", True)
        self._copy(("\n\n" if any("\n" in p for p in prompts) else "\n").join(prompts), f"Đã chép {len(prompts)} prompt theo thứ tự.")

    def _copy(self, text, message="Đã chép prompt."):
        QApplication.clipboard().setText(text)
        self.toast(message)

    def _open(self, path):
        QDesktopServices.openUrl(QUrl(self.api.origin + path))

    def open_job(self, row_index):
        if self.provider == "muse" and 0 <= row_index < len(self.visible):
            self.open_job_id(self.visible[row_index]["id"])

    def open_job_id(self, job_id):
        run_async(lambda: self.api.get(f"/api/job/{job_id}"), lambda job: JobDialog(self, job).exec(), lambda e: self.toast(e, True))


class JobDialog(QDialog):
    """Chi tiết một prompt (jobView): xem, sửa khi đang chờ/lỗi, chạy lại có xác nhận."""

    def __init__(self, page, job):
        super().__init__(page)
        self.page, self.job = page, job
        self.setWindowTitle(f"{job.get('name')} · {STATUS.get(job.get('status'), job.get('status'))}")
        self.resize(720, 560)
        lay = QVBoxLayout(self)
        editable = job.get("status") in ("waiting", "error")
        info = ("Prompt đang chạy: chỉ xem, chưa sửa được." if job.get("status") == "running" else
                "Đã có video. Bấm Tạo lại để tạo video mới; video cũ vẫn giữ trong thư mục lưu." if job.get("status") == "done" else
                "Lỗi sau khi đã gửi lên Muse: kiểm tra Muse trước khi chạy lại." if job.get("status") == "error" and job.get("submitted") else
                "Có thể sửa prompt rồi lưu.")
        lay.addWidget(label(info, "muted"))
        if job.get("error"):
            lay.addWidget(label(job["error"], "error"))
        self.prompt = QPlainTextEdit(job.get("prompt", ""))
        self.prompt.setReadOnly(not editable)
        lay.addWidget(self.prompt, 1)
        form = QFormLayout()
        self.duration = combo(DURATIONS, str(job.get("duration") or "") if job.get("duration") else "")
        if job.get("duration") and self.duration.findData(str(job["duration"])) < 0:
            self.duration.addItem(f"{job['duration']} giây (theo prompt)", str(job["duration"]))
            self.duration.setCurrentIndex(self.duration.count() - 1)
        self.resolution = combo(RESOLUTIONS, job.get("resolution") or "")
        self.aspect = combo(ASPECTS, job.get("aspect") or "")
        self.account = QComboBox()
        self.account.addItem("Chờ tài khoản (tool tự chia)", "")
        for i, a in enumerate((page.state or {}).get("accounts") or []):
            self.account.addItem(f"Tài khoản {i + 1} · {a.get('email')}{'' if a.get('enabled') else ' (đang tắt)'}", a["id"])
        self.account.setCurrentIndex(max(0, self.account.findData(job.get("assigned_account_id") or "")))
        for w in (self.aspect, self.duration, self.resolution, self.account):
            w.setEnabled(editable)
        form.addRow("Tỉ lệ khung", self.aspect)
        form.addRow("Thời lượng", self.duration)
        form.addRow("Độ phân giải", self.resolution)
        form.addRow("Tài khoản", self.account)
        lay.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        if editable:
            save = buttons.addButton("Lưu", QDialogButtonBox.AcceptRole)
            save.clicked.connect(self.save)
        if job.get("status") == "done" and job.get("output"):
            b = buttons.addButton("▶ Xem video", QDialogButtonBox.ActionRole)
            b.clicked.connect(lambda: page._open(f"/api/media/{job['id']}"))
        lay.addWidget(buttons)

    def save(self):
        if not self.prompt.toPlainText().strip():
            return self.page.toast("Prompt không được để trống.", True)
        # Cùng payload với jobPayload() của web/app.js; giữ nguyên details/ảnh đang có.
        body = {"id": self.job["id"], "prompt": self.prompt.toPlainText(), "details": self.job.get("details") or {},
                "images": self.job.get("images") or [],
                "mode": "image" if self.job.get("generation_mode") == "image" else "text",
                "account_id": self.account.currentData() or None,
                "video": {"aspect": self.aspect.currentData(), "duration": float(self.duration.currentData() or 0),
                          "resolution": self.resolution.currentData()}}
        self.page.post("/api/jobs/update", body, done=lambda _r: self.accept(), ok_message="Đã lưu prompt.")
