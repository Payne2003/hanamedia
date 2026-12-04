"""Không gian Agent (agentsView của bản web).

Gồm: tiến độ kịch bản đang chạy, khung Workflow (chỉ máy được quyền workflow), tóm tắt kịch bản,
Thoại phim (workflow thoai-phim) và phần cài đặt Claude / Codex + danh sách kết quả.
Payload các endpoint lấy đúng theo web/app.js (renderClaude, claudeImport, loadWorkflows, wf*, nr*).
"""
import html
import time
import uuid

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout, QInputDialog, QLineEdit, QPlainTextEdit,
                               QProgressBar, QWidget, QVBoxLayout, QLabel)

from ..api import run_async
from ..base import Page, scroll_page
from ..settings_store import prefs
from ..widgets import button, card, confirm, label, row

DEFAULT_COMMAND = "Chạy hanamedia-wildlife-workflow"
NR_SLUG = "thoai-phim"
VA_DEFAULT = {"speed": 1, "nfe": 32, "gap": .28, "format": "mp3"}
SLOTS = [("conductor", "Master Agent"), ("analyst", "Agent 1"), ("writer", "Agent 2"), ("studio", "Agent 3")]
HQ_FLOW = [("tool", "Nhận video"), ("analyst", "Phân tích cảnh"), ("writer", "Viết prompt"), ("conductor", "Xuất file cho tool"),
           ("studio", "Tạo video Muse"), ("done", "Hoàn tất")]
WF_UI = {
    "wildlife": {"order": ["tool", "analyst", "writer", "conductor", "studio"], "flow": HQ_FLOW, "item": "video",
                 "intro": "Master Agent điều phối 3 robot agent: Phân tích video → Viết prompt → Studio · Muse. "
                          "Theo dõi tiến độ từng video ngay tại đây."},
    "thoai-phim": {"order": ["tool", "analyst", "writer", "studio", "conductor"], "item": "bài thoại",
                   "flow": [("tool", "Nhận video đã dựng"), ("analyst", "Phân tích cảnh"), ("writer", "Viết thoại theo thể loại"),
                            ("studio", "Kiểm duyệt thoại"), ("conductor", "Xuất file thoại"), ("done", "Sang AI Voice")],
                   "intro": "Phòng thu: Master Agent điều phối Phân tích cảnh → Biên kịch thoại → Kiểm duyệt, rồi chuyển bài thoại "
                            "sang AI Voice và ghép vào video."},
}
STAGE_MARK = {"done": "✓", "active": "●", "error": "✕", "waiting": "○"}


def esc(value):
    return html.escape(str(value if value is not None else ""))


def va_settings():
    s = dict(VA_DEFAULT)
    s.update({k: v for k, v in (prefs.get_json("va-settings", {}) or {}).items() if k in VA_DEFAULT})
    return s


def fmt_time(t, with_date=True):
    try:
        return time.strftime("%d/%m/%y %H:%M" if with_date else "%H:%M:%S", time.localtime(float(t)))
    except (TypeError, ValueError):
        return ""


def copy_text(text):
    QGuiApplication.clipboard().setText(text)


class AgentsPage(Page):
    key = "agents"
    title = "Không gian Agent"

    def __init__(self, window):
        super().__init__(window)
        self.claude = None
        self.claude_busy = False
        self.importing = set()
        self.board = []
        self.focus_name = ""
        self.wf = {"owner": False, "limited": False, "list": [], "engines": {}, "status": None,
                   "slug": prefs.get("hq-workflow", "wildlife") or "wildlife"}
        self.nr = None
        self.nr_busy = False
        self.script_key = ("", 0)
        self.script_busy = False
        self.notice_id = None
        self._lists = {}

        lay = scroll_page(self)
        # ---- đầu trang ----
        top, tl = card()
        tl.addWidget(label("Không gian Agent", "h1"))
        self.intro = label(WF_UI["wildlife"]["intro"], "muted")
        tl.addWidget(self.intro)
        self.wf_select = QComboBox()
        self.wf_select.currentIndexChanged.connect(self.select_workflow)
        self.wf_pick_label = label("Workflow", wrap=False)
        self.wf_new = button("＋ Workflow mới", slot=self.new_workflow)
        self.send_btn = button("Gửi video cho agent", primary=True, slot=self.send_video)
        tl.addWidget(row(self.wf_pick_label, self.wf_select, self.wf_new, None, self.send_btn,
                         button("Chép lệnh chạy workflow", slot=self.copy_command), stretch_end=False))
        lay.addWidget(top)

        # ---- cắt cảnh xong ----
        self.notice, nl = card()
        self.notice.setObjectName("banner")
        self.notice_text = label("")
        nl.addWidget(self.notice_text)
        self.notice_open = button("▶ Mở Claude / Codex phân tích", primary=True, slot=lambda: self.notice_action("open"))
        self.notice_copy = button("Chép lệnh", slot=lambda: self.notice_action("copy"))
        self.notice_later = button("Để sau", slot=lambda: self.notice_action("later"))
        nl.addWidget(row(self.notice_open, self.notice_copy, self.notice_later))
        self.notice.hide()
        lay.addWidget(self.notice)

        # ---- tiến độ ----
        prog, pl = card()
        self.ap_name = label("Chưa có kịch bản đang chạy", "h2")
        self.ap_pct = label("0%", "h2", wrap=False)
        pl.addWidget(row(self.ap_name, None, self.ap_pct, stretch_end=False))
        self.ap_step = label("", "muted")
        pl.addWidget(self.ap_step)
        self.ap_bar = QProgressBar()
        self.ap_bar.setRange(0, 100)
        self.ap_bar.setTextVisible(False)
        pl.addWidget(self.ap_bar)
        self.ap_steps = label("", "muted")
        self.ap_steps.setTextFormat(Qt.RichText)
        pl.addWidget(self.ap_steps)
        lay.addWidget(prog)

        # ---- khung workflow (yêu cầu thay đổi & chạy) ----
        self.wf_panel, wl = card()
        self.wf_title = label("🧩 Workflow", "h2")
        wl.addWidget(self.wf_title)
        wl.addWidget(label("Yêu cầu thay đổi", "h2"))
        self.wf_target = QComboBox()
        wl.addWidget(self.wf_target)
        self.wf_request = QPlainTextEdit()
        self.wf_request.setPlaceholderText("Ví dụ: Phần kiểm duyệt bỏ sót cảnh trùng nhân vật — thêm bước kiểm tra số con vật mỗi cảnh.")
        self.wf_request.setMinimumHeight(150)
        wl.addWidget(self.wf_request)
        wl.addWidget(row(button("Thêm yêu cầu", primary=True, slot=self.add_request),
                         button("Xóa hết yêu cầu", slot=self.clear_requests)))
        self.wf_requests = label("", "muted")
        self.wf_requests.setTextFormat(Qt.RichText)
        wl.addWidget(self.wf_requests)
        self.wf_engines = label("", "h2")
        wl.addWidget(self.wf_engines)
        self.run_claude = button("▶ Chạy bằng Claude Code", primary=True, slot=lambda: self.wf_run("claude", "run"))
        self.run_codex = button("▶ Chạy bằng Codex", primary=True, slot=lambda: self.wf_run("codex", "run"))
        self.wf_apply = button("✎ Chỉ áp dụng yêu cầu (không chạy)",
                               slot=lambda: self.wf_run("claude" if self.wf["engines"].get("claude") else "codex", "apply"))
        self.wf_stop = button("■ Dừng", danger=True, slot=self.wf_stop_run)
        wl.addWidget(row(self.run_claude, self.run_codex))
        wl.addWidget(row(self.wf_apply, self.wf_stop, button("Chép lệnh cho Claude desktop", slot=self.wf_copy)))
        self.wf_run_info = label("", "muted")
        wl.addWidget(self.wf_run_info)
        self.wf_log = QPlainTextEdit()
        self.wf_log.setReadOnly(True)
        self.wf_log.setMinimumHeight(220)
        wl.addWidget(self.wf_log)
        wl.addWidget(label("Nhật ký thay đổi kỹ năng (CHANGELOG)", "muted"))
        self.wf_changelog = QPlainTextEdit()
        self.wf_changelog.setReadOnly(True)
        self.wf_changelog.setMaximumHeight(140)
        wl.addWidget(self.wf_changelog)
        self.wf_panel.hide()
        lay.addWidget(self.wf_panel)

        # ---- tóm tắt kịch bản ----
        sc, sl = card()
        self.as_info = label("", "muted", wrap=False)
        self.as_open = button("Mở Duyệt kịch bản", slot=self.open_review)
        self.as_open.hide()
        sl.addWidget(row(label("Tóm tắt kịch bản", "h2", wrap=False), self.as_info, None, self.as_open, stretch_end=False))
        self.as_body = label("Chưa có kịch bản nào. Khi Claude Code / Codex viết xong kịch bản vào output/, tóm tắt hiện ở đây.", "muted")
        self.as_body.setTextFormat(Qt.RichText)
        sl.addWidget(self.as_body)
        self.as_file = ""
        lay.addWidget(sc)

        # ---- thoại phim ----
        self.nr_panel = self._build_narration()
        self.nr_panel.hide()
        lay.addWidget(self.nr_panel)

        # ---- cài đặt workflow + Claude / Codex ----
        self.wf_settings = self._build_wf_settings()
        self.wf_settings.hide()
        lay.addWidget(self.wf_settings)
        lay.addWidget(self._build_claude())
        lay.addStretch(1)

        self.board_timer = QTimer(self, interval=3000, timeout=self.poll_agents)
        self.nr_timer = QTimer(self, interval=5000, timeout=self.load_narration)
        # Bản web chạy pollClaude mọi lúc (kể cả khi đang ở trang khác) để tự đưa kết quả vào Studio.
        self.claude_timer = QTimer(self, interval=6000, timeout=self.poll_claude)
        self.claude_timer.start()
        QTimer.singleShot(1500, self.poll_claude)

    # ------------------------------------------------------------------ dựng giao diện
    def _build_narration(self):
        frame, l = card()
        l.addWidget(label("🎬 Thoại phim · thể loại, bài thoại & ghép giọng", "h2"))
        grid = QGridLayout()
        l.addLayout(grid)
        a = QVBoxLayout()
        a.addWidget(label("Thiết lập lần chạy", "h2"))
        f = QFormLayout()
        self.nr_genre = QComboBox()
        self.nr_genre.currentIndexChanged.connect(self._nr_genre_info)
        self.nr_language = QComboBox()
        self.nr_note = QPlainTextEdit()
        self.nr_note.setMaximumHeight(60)
        self.nr_note.setPlaceholderText("Ví dụ: nhân vật chính là báo mẹ tên Sara, kết bằng câu hỏi mở.")
        f.addRow("Thể loại", self.nr_genre)
        f.addRow("Ngôn ngữ thoại", self.nr_language)
        f.addRow("Ghi chú", self.nr_note)
        a.addLayout(f)
        a.addWidget(row(button("Lưu thiết lập", primary=True, slot=self.nr_save_brief),
                        button("Mở thư mục thể loại", slot=self.nr_open_genre)))
        a.addWidget(label("Cách dùng: ① Gửi video đã dựng cho agent ② Lưu thiết lập ③ Bấm Chạy ở khung Workflow ④ Bài thoại hiện ở cột bên phải.", "muted"))
        b = QVBoxLayout()
        self.nr_genre_info = label("", "muted")
        b.addWidget(label("Huấn luyện thể loại", "h2"))
        b.addWidget(self.nr_genre_info)
        self.nr_sample = QPlainTextEdit()
        self.nr_sample.setPlaceholderText("Dán nguyên một bài thoại của thể loại đang chọn… (AI bắt chước nhịp và cách kể, không chép câu)")
        self.nr_sample.setMinimumHeight(110)
        b.addWidget(self.nr_sample)
        self.nr_sample_title = QLineEdit()
        self.nr_sample_title.setMaxLength(60)
        self.nr_sample_title.setPlaceholderText("Tên mẫu (không bắt buộc)")
        b.addWidget(row(self.nr_sample_title, button("＋ Lưu mẫu vào thể loại", primary=True, slot=self.nr_add_sample), stretch_end=False))
        self.nr_new_genre = QLineEdit()
        self.nr_new_genre.setMaxLength(60)
        self.nr_new_genre.setPlaceholderText("Tên thể loại mới (vd: Hài hước động vật)")
        b.addWidget(row(self.nr_new_genre, button("＋ Thêm thể loại", slot=self.nr_add_genre), stretch_end=False))
        c = QVBoxLayout()
        self.nr_count = label("Bài thoại", "h2")
        c.addWidget(self.nr_count)
        self.nr_profile = QComboBox()
        self.nr_profile.activated.connect(self.nr_profile_changed)
        c.addWidget(row(label("Giọng đọc", wrap=False), self.nr_profile, stretch_end=False))
        self.nr_auto = QCheckBox("Tự động hoàn toàn: có bài thoại là AI Voice đọc ngay, đọc xong tự ghép vào video")
        self.nr_auto.clicked.connect(self.nr_auto_toggled)
        c.addWidget(self.nr_auto)
        self.nr_auto_info = label("", "muted")
        c.addWidget(self.nr_auto_info)
        self.nr_results = QVBoxLayout()
        c.addLayout(self.nr_results)
        c.addStretch(1)
        for col, box in enumerate((a, b, c)):
            holder = QWidget()
            holder.setLayout(box)
            grid.addWidget(holder, 0, col)
        return frame

    def _build_wf_settings(self):
        frame, l = card()
        l.addWidget(label("⚙ Cài đặt workflow & kỹ năng", "h2"))
        f = QFormLayout()
        self.wf_name = QLineEdit()
        self.wf_name.setMaxLength(60)
        self.wf_command = QLineEdit()
        self.wf_command.setMaxLength(300)
        self.wf_command.setPlaceholderText("Chạy <tên kỹ năng điều phối>")
        self.wf_desc = QLineEdit()
        self.wf_desc.setMaxLength(400)
        f.addRow("Tên workflow", self.wf_name)
        f.addRow("Câu lệnh chạy", self.wf_command)
        f.addRow("Mô tả", self.wf_desc)
        l.addLayout(f)
        self.slot_widgets = {}
        grid = QGridLayout()
        for r, (slot, text) in enumerate(SLOTS):
            name, role, skill = QLineEdit(), QLineEdit(), QComboBox()
            name.setMaxLength(40)
            name.setPlaceholderText("Tên hiển thị")
            role.setMaxLength(60)
            role.setPlaceholderText("Vai trò")
            grid.addWidget(QLabel(text), r, 0)
            grid.addWidget(name, r, 1)
            grid.addWidget(role, r, 2)
            grid.addWidget(skill, r, 3)
            self.slot_widgets[slot] = (name, role, skill)
        l.addLayout(grid)
        self.wf_save_btn = button("Lưu", primary=True, slot=self.wf_save)
        self.wf_delete_btn = button("Xóa workflow", danger=True, slot=self.wf_delete)
        l.addWidget(row(self.wf_save_btn, self.wf_delete_btn))
        self.wf_skill_count = label("Kỹ năng", "h2")
        l.addWidget(self.wf_skill_count)
        self.wf_skills = QVBoxLayout()
        l.addLayout(self.wf_skills)
        self.wf_import_btn = button("＋ Nạp kỹ năng (thư mục / zip)", slot=self.wf_import)
        l.addWidget(row(self.wf_import_btn, button("Mở thư mục", slot=lambda: self.wf_call("/api/workflows/open")),
                        button("⟳ Đồng bộ", slot=self.wf_sync,
                               tip="Chép kỹ năng sang Claude Code, Codex và đóng gói zip cho Claude desktop")))
        return frame

    def _build_claude(self):
        frame, l = card()
        self.claude_summary = label("Workflow Claude / Codex", "h2")
        l.addWidget(self.claude_summary)
        l.addWidget(label("hanamedia-wildlife-workflow · không dùng Gemini / ChatGPT", "muted"))
        self.claude_folder_info = label("Thư mục chung: …", "muted")
        l.addWidget(self.claude_folder_info)
        l.addWidget(row(button("Chọn video gửi đi", primary=True, slot=self.send_video),
                        button("Mở thư mục", slot=lambda: self.claude_call("/api/claude/folder", {"action": "open"})),
                        button("Đổi thư mục", slot=self.change_folder)))
        l.addWidget(label("① Chọn video gửi đi: tool chép video vào input/ kèm điểm cắt cảnh, tờ ảnh và độ chuyển động. "
                          "② Mở từng đoạn chat Claude desktop hoặc Codex trong thư mục này, dán lệnh của từng dự án (nút Chép lệnh). "
                          f"Lệnh chung: {DEFAULT_COMMAND}. ③ Kết quả ghi vào output/ → tool đưa prompt vào hàng đợi Studio đúng thứ tự cảnh.", "muted"))
        self.c_auto = QCheckBox("Có kết quả là tự đưa vào Studio")
        self.c_cuts = QCheckBox("Gửi kèm điểm cắt cảnh của tool")
        self.c_pack = QCheckBox("Làm sẵn tờ ảnh + đo chuyển động (Codex cần)")
        for box, name in ((self.c_auto, "auto"), (self.c_cuts, "cuts"), (self.c_pack, "pack")):
            box.clicked.connect(lambda on, n=name: self.claude_call("/api/claude/settings", {n: bool(on)}))
        l.addWidget(row(self.c_auto, self.c_cuts, self.c_pack))
        l.addWidget(row(button("🔎 Kiểm tra máy", slot=self.check_machine)))
        self.machine_box = QVBoxLayout()
        l.addLayout(self.machine_box)
        self.queue_box = QVBoxLayout()
        l.addLayout(self.queue_box)
        self.list_box = QVBoxLayout()
        l.addLayout(self.list_box)
        return frame

    # ------------------------------------------------------------------ vòng đời trang
    def on_show(self):
        super().on_show()
        self.load_workflows()
        self.render_agents()
        self.poll_agents()
        self.board_timer.start()
        self.nr_timer.start()

    def on_hide(self):
        super().on_hide()
        self.board_timer.stop()
        self.nr_timer.stop()

    def _async(self, fn, done=None, fail=None):
        return run_async(fn, done or (lambda _r: None), fail or (lambda e: self.toast(e, True)))

    # ------------------------------------------------------------------ Claude / Codex
    def command(self):
        w = self.current_wf()
        return (self.wf["owner"] and w and w.get("command")) or DEFAULT_COMMAND

    def claude_call(self, path, body=None, done=None, fail=None):
        def ok(r):
            self.claude = r
            self.render_claude()
            if done:
                done(r)
        return self._async(lambda: self.api.post(path, body or {}), ok, fail)

    def blocked(self, r):
        c = self.claude or {}
        return r.get("script_review") == "Reviewing" or (
            bool(c.get("review_required")) and r.get("script_review") != "Approved" and str(r.get("file") or "").lower().endswith(".json"))

    def poll_claude(self):
        if self.claude_busy or not self.api.ready:
            return

        def ok(r):
            self.claude = r
            self.render_claude()
            self.show_notice(r.get("notices") or [])
            if r.get("auto"):
                now = time.time()
                for item in r.get("results") or []:
                    if (not item.get("imported") and not item.get("folder_imported") and not item.get("error")
                            and not item.get("review_pending") and not self.blocked(item) and now - float(item.get("updated") or 0) > 40):
                        self.claude_import(item["path"], item.get("signature"), auto=True)
        self._async(lambda: self.api.post("/api/claude/status", {}), ok, lambda _e: None)

    def render_claude(self):
        c = self.claude
        if not c:
            return
        self.claude_folder_info.setText(f"Thư mục chung: {c.get('folder')}{'' if c.get('exists') else ' (chưa tạo — bấm Mở thư mục để tạo)'}"
                                        " · Claude desktop / Codex phải mở đúng thư mục này.")
        for box, value, enabled in ((self.c_auto, c.get("auto"), True), (self.c_cuts, c.get("cuts"), True),
                                    (self.c_pack, c.get("pack") and c.get("cuts"), bool(c.get("cuts")))):
            box.blockSignals(True)
            box.setChecked(bool(value))
            box.setEnabled(enabled)
            box.blockSignals(False)
        results, pending = c.get("results") or [], c.get("pending") or []
        self.claude_summary.setText(f"Workflow Claude / Codex · {len(results)} kết quả"
                                    + (f" · {len(pending)} video đang chờ Claude/Codex" if pending else ""))
        # hàng đợi tự chạy
        q = c.get("queue") or {"queue": [], "history": []}
        engines = c.get("engines") or {}
        items = []
        if engines and not engines.get("claude") and not engines.get("codex") and c.get("autorun") is not False:
            items.append((label("Máy này chưa có Claude Code hay Codex nên chưa tự chạy được — bấm Kiểm tra máy để cài / đăng nhập. "
                                "Video gửi đi vẫn được chép vào input/.", "error"),))
        cur = q.get("current")
        if cur:
            eng = {"claude": "Claude Code", "codex": "Codex"}.get(cur.get("engine"), "")
            what = ("đang chép video, đo điểm cắt, làm tờ ảnh…" if cur.get("phase") == "prepare" else
                    f"{eng} {'đang làm trong cửa sổ trò chuyện' if cur.get('chat') else 'đang chạy workflow'}"
                    + (f" «{cur.get('slug')}»" if cur.get("slug") != "wildlife" else ""))
            items.append((label(f"⚙️ {cur.get('name')} · {what}"),))
        for i, x in enumerate(q.get("queue") or []):
            items.append((label(f"🕒 {x.get('name')} · chờ lượt {i + 1}" + (f" · {x.get('slug')}" if x.get("slug") != "wildlife" else "")),
                          button("Bỏ", slot=lambda _=False, i=i: self.claude_call("/api/claude/unqueue", {"index": i}))))
        for h in (q.get("history") or [])[:4]:
            items.append((label(f"{'✓' if h.get('ok') else '✕'} {h.get('name')} · {h.get('message') or ''}", "ok" if h.get("ok") else "error"),))
        self._fill("queue", self.queue_box, items)
        # danh sách chờ / kết quả
        items = []
        for p in pending:
            items.append((label(f"⏳ {p.get('video')} · chờ bạn mở đoạn chat chạy workflow" + (" · có điểm cắt của tool" if p.get("cuts") else "")),
                          button("Chép lệnh", slot=lambda _=False, p=p: self.copy_project_command(p),
                                 tip="Chép lệnh chạy riêng dự án này, dán vào một đoạn chat Claude / Codex")))
        for r in results:
            items.append(self._result_row(r))
        self._fill("list", self.list_box, items)
        self.render_script_summary()

    def _result_row(self, r):
        if r.get("error"):
            return (label(f"✕ {r.get('name')} · {r.get('error')}", "error"),)
        mark = "✓" if (r.get("imported") or r.get("folder_imported")) else "🆕"
        parts = [f"{r.get('scenes')} cảnh"]
        if r.get("duration"):
            parts.append(f"{float(r['duration']):,.0f} giây".replace(",", "."))
        if r.get("cut_source") == "hanamedia":
            parts.append("điểm cắt của tool")
        elif r.get("cut_source") == "auto":
            parts.append("Claude tự dò điểm cắt")
        parts.append(str(r.get("file") or ""))
        if r.get("imported"):
            parts.append("đã vào Studio")
        if r.get("review_pending"):
            parts.append(f"còn {r['review_pending']} cảnh xem kỹ chưa có kết luận")
        widgets = []
        blocked = self.blocked(r)
        if blocked:
            parts.append("kịch bản đang chờ duyệt" if r.get("script_review") == "Reviewing" else "cần duyệt kịch bản trước")
            widgets.append(button("Mở Duyệt kịch bản", slot=lambda _=False, f=r.get("path"): self.open_review(f)))
        elif r.get("script_review") == "Approved":
            parts.append("kịch bản đã duyệt")
        if not blocked:
            again = bool(r.get("imported"))
            widgets.append(button("Đưa lại vào Studio" if again else "→ Đưa vào Studio",
                                  slot=lambda _=False, r=r, a=again: self.claude_import(r["path"], r.get("signature"), again=a)))
        return (label(f"{mark} {r.get('name')} · " + " · ".join(parts), "error" if blocked or r.get("review_pending") else None), *widgets)

    def _fill(self, name, box, items):
        sig = repr([[w.text() for w in item] for item in items])
        if self._lists.get(name) == sig:
            return
        self._lists[name] = sig
        while box.count():
            w = box.takeAt(0).widget()
            if w:
                w.deleteLater()
        for item in items:
            if len(item) == 1:
                box.addWidget(item[0])
            else:
                box.addWidget(row(item[0], None, *item[1:], stretch_end=False))

    def copy_project_command(self, p):
        copy_text(f"{self.command()} cho dự án \"{p.get('name')}\" — chỉ làm video input/{p.get('video')}, "
                  f"ghi kết quả vào output/{p.get('name')}/, không đụng các video khác trong input/.")
        self.toast(f"Đã chép lệnh của dự án \"{p.get('name')}\". Mở một đoạn chat Claude / Codex mới rồi dán vào.")

    def copy_command(self):
        copy_text(self.command())
        self.toast("Đã chép lệnh. Dán vào Claude desktop hoặc Codex (mở thư mục HanaMedia).")

    def send_video(self):
        if self.claude_busy:
            return
        self.claude_busy = True
        self.send_btn.setEnabled(False)
        self.send_btn.setText("Đang chép video, đo điểm cắt, làm tờ ảnh…")
        owner = self.wf["owner"]
        body = {"workflow": self.wf["slug"] if owner else "wildlife", "multi": bool(owner and self.wf["slug"] == "universal")}

        def finish():
            self.claude_busy = False
            self.send_btn.setEnabled(True)
            self.send_btn.setText("Gửi video cho agent")

        def ok(r):
            finish()
            if r.get("sent_many"):
                q = r["sent_many"]
                failed = q.get("failed") or []
                self.toast(f"Đã chép {len(q.get('items') or [])} video vào input/. Mở từng đoạn chat Claude / Codex và dán lệnh của từng dự án "
                           f"(nút “Chép lệnh”)." + (f" Bỏ qua {len(failed)} video lỗi: {failed[0]}" if failed else ""),
                           bool(failed) and not q.get("items"))
            elif r.get("queued"):
                qd = r["queued"]
                self.toast(f"Đã nhận \"{qd.get('name')}\". " + (f"Đang xếp hàng thứ {qd['position']}. " if (qd.get("position") or 0) > 1 else "")
                           + f"Tool tự chạy workflow bằng {'Codex' if qd.get('engine') == 'codex' else 'Claude Code'}.")
            elif r.get("sent") and r.get("autorun") and r.get("engines") and not r["engines"].get("claude") and not r["engines"].get("codex"):
                self.toast(f"Đã chép \"{r['sent'].get('name')}\" vào input nhưng CHƯA tự chạy: tool không tìm thấy Claude Code (bản dòng lệnh) "
                           "hay Codex trên máy này. Bấm Kiểm tra máy để cài và đăng nhập.", True)
                self.check_machine()
            elif r.get("sent"):
                s = r["sent"]
                self.toast(f"Đã gửi \"{s.get('name')}\" vào thư mục input" + (f" (kèm {s['cuts']} điểm cắt)" if s.get("cuts") is not None else "")
                           + (f" · {s['pack'].get('sheets')} tờ ảnh" if s.get("pack") else "")
                           + f". Mở Claude desktop hoặc Codex và gõ: {DEFAULT_COMMAND}")

        def fail(e):
            finish()
            self.toast(e, True)
        self.claude_call("/api/claude/send", body, ok, fail)

    def change_folder(self):
        def fail(_e):
            path, ok = QInputDialog.getText(self, "Đổi thư mục", "Không mở được hộp chọn thư mục.\n"
                                            "Dán đường dẫn thư mục HanaMedia (thư mục chứa input và output):")
            if ok and path.strip():
                self.claude_call("/api/claude/folder", {"action": "path", "path": path.strip()})
        self.claude_call("/api/claude/folder", {"action": "pick"},
                         lambda _r: self.toast("Đã đổi thư mục chung. Nhớ mở đúng thư mục này trong Claude desktop / Codex."), fail)

    def claude_import(self, path, sig, auto=False, again=False):
        """Đưa kết quả workflow vào hàng đợi Studio (chỉ xếp hàng, không bấm Chạy)."""
        sig = sig or path
        if sig in self.importing:
            return
        studio = self.window.pages.get("studio")
        if studio is None:
            return self.toast("Không tìm thấy trang Studio.", True)
        self.importing.add(sig)
        options = dict(studio.video_options())
        cost = float(studio.cost.value() or 1)

        def work():
            r = self.api.post("/api/claude/read", {"path": path})
            prompts = r.get("prompts") or []
            batch = str(uuid.uuid4()) if again else r.get("batch")
            opts = dict(options, duration=0, folder=r.get("name"))
            scene_ids, chars, note = None, 0, ""
            if r.get("has_characters"):
                try:
                    c = self.api.post("/api/claude/characters", {"path": path})
                    scene_ids, chars = c.get("scene_ids"), c.get("characters") or 0
                    imported = ((c.get("images") or {}).get("imported")) or []
                    if imported:
                        note = f" Workflow đã tạo ảnh tham chiếu cho {len(imported)} nhân vật ({', '.join(imported)})."
                except Exception as error:  # noqa: BLE001 - giống bản web: báo lỗi rồi vẫn đưa prompt vào
                    note = f" Chưa tạo được danh sách nhân vật: {error}"
            for start in range(0, len(prompts), 200):
                group = prompts[start:start + 200]
                self.api.post("/api/jobs", {"prompts": group, "cost": cost, "mode": "text", "batch": batch, "append": start,
                                            "more": start + 200 < len(prompts), "images": [[] for _ in group],
                                            "sources": ["claude:" + str(r.get("name")) for _ in group],
                                            "scene_ids": [(scene_ids[start + i] if scene_ids and start + i < len(scene_ids) else None)
                                                          for i in range(len(group))],
                                            "options": opts})
            self.api.post("/api/claude/mark", {"signature": r.get("signature"), "folder_key": r.get("folder_key")})
            return len(prompts), r.get("name"), chars, note

        def ok(res):
            self.importing.discard(sig)
            n, name, chars, note = res
            self.toast(f"{'Workflow xong · đã tự ' if auto else 'Đã '}đưa {n} prompt của \"{name}\" vào hàng đợi Studio, đúng thứ tự cảnh. "
                       "Bấm ▶ Chạy để tạo video." + (f" Có {chars} nhân vật cần ảnh tham chiếu." if chars else "") + note)
            self.claude_call("/api/claude/status")
            self.window.refresh()

        def fail(e):
            self.importing.discard(sig)
            self.toast(f"Chưa đưa được kết quả workflow vào Studio: {e}", True)
            if "duyệt" in str(e).lower():
                self.claude_call("/api/claude/status", fail=lambda _e: None)
        self._async(work, ok, fail)

    def show_notice(self, notices):
        n = notices[-1] if notices else None
        if not n:
            self.notice.hide()
            self.notice_id = None
            return
        if n.get("id") == self.notice_id and self.notice.isVisible():
            return
        self.notice_id = n.get("id")
        facts = " · ".join(x for x in (f"{n['cuts']} điểm cắt" if n.get("cuts") is not None else "",
                                       f"{n['scenes']} cảnh" if n.get("scenes") else "",
                                       f"{n['sheets']} tờ ảnh" if n.get("sheets") else "") if x)
        auto = bool(n.get("auto"))
        self.notice_text.setText(f"✂️ Đã cắt cảnh xong: {n.get('name')} · {facts or n.get('video') or ''}\n"
                                 + ("Tool đang mở cửa sổ Claude / Codex để phân tích — xem và trò chuyện trong cửa sổ đó." if auto else
                                    "Video đã sẵn sàng trong input/. Mở Claude / Codex để phân tích và viết prompt."))
        self.notice_open.setVisible(not auto)
        self.notice_copy.setVisible(not auto)
        self.notice_later.setText("Đã hiểu" if auto else "Để sau")
        self.notice.show()
        QGuiApplication.beep()

    def notice_action(self, act):
        nid = self.notice_id
        owner = self.wf["owner"]

        def work():
            msg = None
            if act == "open":
                r = self.api.post("/api/claude/open-chat", {"workflow": self.wf["slug"] if owner else "wildlife"})
                msg = f"Đã mở {'Codex' if r.get('engine') == 'codex' else 'Claude Code'} với lệnh chạy workflow. Theo dõi trong cửa sổ đó."
            self.api.post("/api/claude/notice-seen", {"id": nid})
            return msg

        if act == "copy":
            self.copy_command()

        def ok(msg):
            self.notice.hide()
            if msg:
                self.toast(msg)
        self._async(work, ok)

    def check_machine(self):
        self._clear(self.machine_box)
        self.machine_box.addWidget(label("Đang kiểm tra máy…", "muted"))

        def login(x):
            return "đã đăng nhập" if x.get("login") is True else "chưa đăng nhập" if x.get("login") is False else "không kiểm tra được đăng nhập"

        def ok(m):
            self._clear(self.machine_box)
            e = m.get("engines") or {}
            cl, cx = e.get("claude") or {}, e.get("codex") or {}
            rows = [(bool(m.get("python")), "Python", "có" if m.get("python") else "chưa cài — workflow dùng Python để tạo file JSON",
                     [] if m.get("python") else [("Cài Python", "install", "python")])]
            for name, x, what in (("Claude Code", cl, "claude"), ("Codex", cx, "codex")):
                found = bool(x.get("found"))
                rows.append((found and x.get("login") is not False, name,
                             f"{x.get('path')} · {login(x)}" if found else ("chưa cài" if what == "claude" else "chưa cài (cài app Codex hoặc bấm Cài)"),
                             [("Đăng nhập", "login", what)] if found else [(f"Cài {name}", "install", what)]))
            for good, name, detail, actions in rows:
                btns = [button(t, slot=lambda _=False, k=k, v=v: self.machine_action(k, v)) for t, k, v in actions]
                self.machine_box.addWidget(row(label(f"{'✓' if good else '✕'} {name} · {detail}", "ok" if good else "error"), None, *btns,
                                               stretch_end=False))
            self.machine_box.addWidget(label("Chỉ cần một trong hai: Claude Code hoặc Codex. Cài / đăng nhập mở một cửa sổ dòng lệnh — "
                                             "chủ máy tự đăng nhập tài khoản của mình. Cài xong bấm Kiểm tra máy lại.", "muted"))

        def fail(e):
            self._clear(self.machine_box)
            self.machine_box.addWidget(label(str(e), "error"))
        self._async(lambda: self.api.post("/api/claude/machine", {}), ok, fail)

    def machine_action(self, kind, what):
        path, body = ("/api/claude/install", {"what": what}) if kind == "install" else ("/api/claude/login", {"engine": what})
        self._async(lambda: self.api.post(path, body),
                    lambda _r: self.toast("Đã mở cửa sổ dòng lệnh. Làm theo hướng dẫn trong đó rồi bấm Kiểm tra máy lại."))

    @staticmethod
    def _clear(box):
        while box.count():
            w = box.takeAt(0).widget()
            if w:
                w.deleteLater()

    # ------------------------------------------------------------------ bảng tiến độ + tóm tắt kịch bản
    def ui(self):
        slug = self.wf["slug"] if self.wf["owner"] else "wildlife"
        if slug in WF_UI:
            return WF_UI[slug]
        w = self.current_wf() or {}
        n = lambda k: ((w.get("agents") or {}).get(k) or {}).get("role") or ((w.get("agents") or {}).get(k) or {}).get("name") or k
        return dict(WF_UI["wildlife"], item="việc", intro=w.get("description") or "Workflow riêng của bạn.",
                    flow=[("tool", "Nhận dữ liệu"), ("analyst", n("analyst")), ("writer", n("writer")),
                          ("conductor", n("conductor")), ("studio", n("studio")), ("done", "Hoàn tất")])

    def poll_agents(self):
        if not self.visible_now or not self.api.ready:
            return

        def ok(r):
            self.board = r.get("board") or []
            self.render_agents()
        self._async(lambda: self.api.post("/api/claude/board", {"workflow": self.wf["slug"]}), ok, lambda _e: None)
        if self.wf["owner"]:
            self.poll_workflow()

    def render_agents(self):
        ui = self.ui()
        self.intro.setText(ui["intro"])
        stage = lambda item: next((s for s in ui["order"] if (item.get("stages") or {}).get(s) != "done"), "done")
        focus = next((b for b in self.board if stage(b) != "done"), self.board[0] if self.board else None)
        active = stage(focus) if focus else None
        step = next((x for x in ui["flow"] if x[0] == active), None)
        try:
            pct = max(0, min(100, round(float(focus.get("percent") or 0)))) if focus else 0
        except (TypeError, ValueError):
            pct = 0
        failed = bool(focus) and "error" in (focus.get("stages") or {}).values()
        self.ap_name.setText(focus.get("name") if focus else f"Chưa có {ui['item']} đang chạy")
        self.ap_step.setText("" if not focus else "có bước bị lỗi — xem nhật ký" if failed else "hoàn tất" if active == "done"
                             else f"đang ở bước: {step[1]}" if step else "")
        self.ap_pct.setText(f"{pct}%")
        self.ap_bar.setValue(pct)
        parts = []
        for i, (sid, text) in enumerate(ui["flow"]):
            st = ("done" if active == "done" else "waiting") if sid == "done" else ((focus.get("stages") or {}).get(sid) or "waiting") if focus else "waiting"
            mark = STAGE_MARK.get(st, "○")
            item = f"{mark} {i + 1}. {esc(text)}"
            parts.append(f"<b>{item}</b>" if sid == active else item)
        self.ap_steps.setText(" &nbsp;→&nbsp; ".join(parts))
        self.focus_name = (focus or {}).get("name") or ""
        self.render_script_summary()

    def pick_script(self):
        items = [r for r in ((self.claude or {}).get("results") or []) if not r.get("error") and str(r.get("file") or "").lower().endswith(".json")]
        if not items:
            return None
        n = self.focus_name.strip().lower()
        return next((r for r in items if n and str(r.get("name") or "").lower() == n), items[0])

    def render_script_summary(self):
        if not self.visible_now or self.script_busy:
            return
        r = self.pick_script()
        if not r:
            self.script_key = ("", 0)
            self.as_info.setText("")
            self.as_open.hide()
            self.as_body.setText("Chưa có kịch bản nào. Khi Claude Code / Codex viết xong kịch bản vào output/, tóm tắt hiện ở đây.")
            return
        k = f"{r.get('path')}|{r.get('updated')}|{r.get('script_review')}"
        if k == self.script_key[0] and time.time() - self.script_key[1] < 10:
            return
        self.script_busy = True

        def ok(s):
            self.script_busy = False
            self.script_key = (k, time.time())
            self.as_body.setText(self.summary_html(s))
            name = str(s.get("name") or "")
            self.as_info.setText(f"· {name}" + (" (kịch bản mới nhất)" if self.focus_name and name.lower() != self.focus_name.lower() else ""))
            self.as_file = s.get("file") or ""
            self.as_open.show()

        def fail(e):
            self.script_busy = False
            self.script_key = (k, time.time())
            self.as_body.setText(f"<span style='color:#e66'>{esc(e)}</span>")
            self.as_open.hide()
        self._async(lambda: self.api.post("/api/skills/script-summary", {"file": r.get("path")}), ok, fail)

    @staticmethod
    def summary_html(s):
        scenes = s.get("scenes") or []
        acts = s.get("acts") or {}
        total = acts.get("seconds") if acts.get("seconds") is not None else sum(float(x.get("duration") or 0) for x in scenes)
        state = {"Approved": "<b>đã duyệt</b>", "Reviewing": "<b>đang chờ duyệt</b>"}.get(s.get("state"), "chưa mở duyệt")
        out = [f"<p><b>{len(scenes)}</b> cảnh · <b>{float(total or 0):,.0f}</b> giây".replace(",", ".")
               + (f" · mục tiêu {esc(acts['target'])} giây" if acts.get("target") else "")
               + f" · <b>{len(acts.get('rows') or [])}</b> hồi · Phiên bản v{esc(s.get('version'))} · {state}"
               + f" · Cập nhật {fmt_time(s.get('updated'))}</p>"]
        if s.get("reply"):
            out.append(f"<p><b>Agent trả lời:</b> {esc(s['reply'])}</p>")
        rows = acts.get("rows") or []
        if rows:
            out.append("<table cellspacing='0' cellpadding='3' border='1'><tr>"
                       + "".join(f"<th>{esc(h)}</th>" for h in ("Hồi", "Tên", "Cảnh", "Giây")) + "</tr>")
            for a in rows:
                out.append("<tr>" + "".join(f"<td>{esc(a.get(k, ''))}</td>" for k in ("act", "title", "scenes", "seconds")) + "</tr>")
            out.append("</table>")
        out.append("<h3>Các cảnh</h3><ol>")
        for x in scenes:
            act = f" · Hồi {esc(x.get('act'))}" if x.get("act") not in (None, "") else ""
            dur = x.get("duration") if x.get("duration") is not None else "?"
            out.append(f"<li><b>Cảnh {esc(x.get('scene'))}</b>{act} · {esc(dur)} giây — <b>{esc(x.get('title') or '')}</b><br>"
                       f"<small>{esc(x.get('text'))}</small></li>")
        out.append("</ol>")
        return "".join(out)

    def open_review(self, file=None):
        file = file or self.as_file
        skills = self.window.pages.get("skills")
        if not file or skills is None:
            return
        self.window.show_page("skills")
        if hasattr(skills, "open_review"):
            skills.open_review(file)

    # ------------------------------------------------------------------ workflow (máy được quyền)
    def current_wf(self):
        return next((w for w in self.wf["list"] if w.get("slug") == self.wf["slug"]), self.wf["list"][0] if self.wf["list"] else None)

    def load_workflows(self):
        def ok(r):
            self.wf.update(owner=True, limited=bool(r.get("limited")), list=r.get("workflows") or [], engines=r.get("engines") or {})
            self._apply_owner()

        def fail(_e):
            self.wf.update(owner=False, list=[])
            self._apply_owner()
        self._async(lambda: self.api.post("/api/workflows/list", {}), ok, fail)

    def _apply_owner(self):
        owner = self.wf["owner"]
        for w in (self.wf_pick_label, self.wf_select, self.wf_new, self.wf_panel, self.wf_settings):
            w.setVisible(owner)
        if not owner:
            self.wf["slug"] = "wildlife"
            self.nr_panel.hide()
            return
        if not any(w.get("slug") == self.wf["slug"] for w in self.wf["list"]):
            self.wf["slug"] = "wildlife"
        self.wf_select.blockSignals(True)
        self.wf_select.clear()
        for w in self.wf["list"]:
            self.wf_select.addItem(w.get("name") or w.get("slug"), w.get("slug"))
        self.wf_select.setCurrentIndex(max(0, self.wf_select.findData(self.wf["slug"])))
        self.wf_select.blockSignals(False)
        self.render_workflow()
        self.load_narration()

    def select_workflow(self, _index):
        slug = self.wf_select.currentData()
        if not slug or slug == self.wf["slug"]:
            return
        self.wf["slug"] = slug
        self.script_key = ("", 0)
        prefs.set("hq-workflow", slug)
        self.wf["status"] = None
        self.render_workflow()
        self.poll_agents()
        self.load_narration()

    def render_workflow(self):
        w = self.current_wf()
        if not w:
            return
        limited = self.wf["limited"]
        self.wf_title.setText(f"🧩 Workflow {w.get('name')} · yêu cầu thay đổi & chạy")
        self.wf_name.setText(w.get("name") or "")
        self.wf_command.setText(w.get("command") or "")
        self.wf_desc.setText(w.get("description") or "")
        skills = w.get("skills") or []
        names = [k.get("name") for k in skills]
        for slot, (name, role, skill) in self.slot_widgets.items():
            a = (w.get("agents") or {}).get(slot) or {}
            name.setText(a.get("name") or "")
            role.setText(a.get("role") or "")
            skill.clear()
            skill.addItem("— chưa gắn —", "")
            for n in names:
                skill.addItem(n, n)
            v = a.get("skill") or ""
            if v and v not in names:
                skill.addItem(f"{v} (chưa nạp)", v)
            skill.setCurrentIndex(max(0, skill.findData(v)))
            for x in (name, role, skill):
                x.setEnabled(not limited)
        for x in (self.wf_name, self.wf_command, self.wf_desc):
            x.setEnabled(not limited)
        self.wf_skill_count.setText(f"Kỹ năng · {len(skills)} kỹ năng")
        self._clear(self.wf_skills)
        if not skills:
            self.wf_skills.addWidget(label("Chưa nạp kỹ năng nào. Bấm “Nạp kỹ năng” và chọn thư mục có SKILL.md (hoặc file .zip).", "muted"))
        for k in skills:
            text = label(f"{k.get('name')} · {k.get('description') or ''} · {int(k.get('chars') or 0):,} ký tự · sửa {fmt_time(k.get('updated'))}"
                         .replace(",", "."))
            widgets = [text, None]
            if not limited:
                widgets.append(button("Gỡ", slot=lambda _=False, n=k.get("name"): self.remove_skill(n)))
            self.wf_skills.addWidget(row(*widgets, stretch_end=False))
        target = self.wf_target.currentData()
        self.wf_target.clear()
        self.wf_target.addItem("Kỹ năng nào cũng được (AI tự tìm)", "")
        for n in names:
            self.wf_target.addItem(n, n)
        self.wf_target.setCurrentIndex(max(0, self.wf_target.findData(target)))
        reqs = w.get("requests") or []
        if reqs:
            self.wf_requests.setText("".join(f"<p>{self._req_html(r)}</p>" for r in reqs))
        else:
            self.wf_requests.setText("Chưa có yêu cầu nào. Lần chạy tới, AI sẽ sửa kỹ năng theo các yêu cầu ở đây trước rồi mới chạy.")
        self.wf_changelog.setPlainText(w.get("changelog") or "(chưa có)")
        eng = self.wf["engines"]
        self.wf_engines.setText(f"Chạy · Claude Code: {'có ✓' if eng.get('claude') else 'chưa cài'} · Codex: {'có ✓' if eng.get('codex') else 'chưa cài'}")
        self.run_claude.setEnabled(bool(eng.get("claude")))
        self.run_codex.setEnabled(bool(eng.get("codex")))
        self.wf_apply.setEnabled(bool(eng.get("claude") or eng.get("codex")))
        self.wf_delete_btn.setVisible(w.get("slug") not in ("wildlife", "thoai-phim") and not limited)
        self.wf_new.setVisible(not limited)
        self.wf_save_btn.setVisible(not limited)
        self.wf_import_btn.setVisible(not limited)
        self.wf_panel.setVisible(not (limited and w.get("slug") == "wildlife"))
        self.render_wf_status()

    @staticmethod
    def _req_html(text):
        lines = esc(text).split("\n")
        return "<br>".join(f"<b>{line[3:]}</b>" if line.startswith("## ") else line for line in lines)

    def render_wf_status(self):
        st = self.wf["status"] or {}
        self.wf_stop.setVisible(bool(st.get("running")))
        eng = "Claude Code" if st.get("engine") == "claude" else "Codex"
        if st.get("running"):
            self.wf_run_info.setText(f"Đang chạy bằng {eng} ({'chỉ sửa kỹ năng' if st.get('mode') == 'apply' else 'chạy workflow'}) · "
                                     f"từ {fmt_time(st.get('started'), False)}")
        elif st.get("engine"):
            self.wf_run_info.setText(f"Lần chạy gần nhất: {eng} · kết thúc mã {st.get('code')}{' (thành công)' if st.get('code') == 0 else ''}")
        else:
            self.wf_run_info.setText("Chưa chạy lần nào trong phiên này.")
        if "log" in st:
            bar = self.wf_log.verticalScrollBar()
            at_end = bar.value() >= bar.maximum() - 20
            if self.wf_log.toPlainText() != (st.get("log") or ""):
                self.wf_log.setPlainText(st.get("log") or "")
                if at_end:
                    bar.setValue(bar.maximum())

    def poll_workflow(self):
        slug = self.wf["slug"]

        def ok(r):
            was = (self.wf["status"] or {}).get("running")
            self.wf["status"] = r.get("status") or {}
            self._store_wf(r.get("workflow"))
            if was and not self.wf["status"].get("running"):
                code = self.wf["status"].get("code")
                self.toast("Workflow đã chạy xong." if code == 0 else f"Workflow dừng (mã {code}). Xem nhật ký.", code != 0)
                self.render_workflow()
            else:
                self.render_wf_status()
        self._async(lambda: self.api.post("/api/workflows/status", {"slug": slug}), ok, lambda _e: None)

    def _store_wf(self, w):
        if not w:
            return
        for i, x in enumerate(self.wf["list"]):
            if x.get("slug") == w.get("slug"):
                self.wf["list"][i] = w
                return
        self.wf["list"].append(w)

    def wf_call(self, path, body=None, done=None, fail=None):
        payload = dict({"slug": self.wf["slug"]}, **(body or {}))

        def ok(r):
            self._store_wf(r.get("workflow"))
            if done:
                done(r)
        return self._async(lambda: self.api.post(path, payload), ok, fail)

    def new_workflow(self):
        name, ok = QInputDialog.getText(self, "Workflow mới", "Tên workflow mới (ví dụ: Phim hoạt hình, Review sản phẩm…)")
        if not ok or not name.strip():
            return

        def done(r):
            self.wf["list"].append(r["workflow"])
            self.wf["slug"] = r["workflow"]["slug"]
            prefs.set("hq-workflow", self.wf["slug"])
            self._apply_owner()
            self.toast("Đã tạo workflow. Nạp kỹ năng rồi gắn kỹ năng cho từng agent.")
        self._async(lambda: self.api.post("/api/workflows/save", {"name": name.strip(), "command": "", "agents": {}}), done)

    def wf_save(self):
        agents = {slot: {"name": n.text(), "role": r.text(), "skill": s.currentData() or ""} for slot, (n, r, s) in self.slot_widgets.items()}

        def done(_r):
            self.wf_select.setItemText(self.wf_select.currentIndex(), self.wf_name.text())
            self.render_workflow()
            self.toast("Đã lưu workflow.")
        self.wf_call("/api/workflows/save", {"name": self.wf_name.text(), "command": self.wf_command.text(),
                                             "description": self.wf_desc.text(), "agents": agents}, done)

    def wf_delete(self):
        if not confirm(self, "Xóa workflow này? (Thư mục được chuyển sang workflows-deleted, không mất hẳn.)"):
            return
        slug = self.wf["slug"]

        def done(_r):
            self.wf["slug"] = "wildlife"
            self.load_workflows()
            self.toast("Đã xóa workflow.")
        self._async(lambda: self.api.post("/api/workflows/delete", {"slug": slug}), done)

    def wf_import(self):
        def done(r):
            self.render_workflow()
            if r.get("imported"):
                self.toast(f"Đã nạp {len(r['imported'])} kỹ năng: {', '.join(r['imported'])}.")

        def fail(_e):
            path, ok = QInputDialog.getText(self, "Nạp kỹ năng", "Không mở được hộp chọn thư mục.\n"
                                            "Dán đường dẫn thư mục kỹ năng (có SKILL.md) hoặc file .zip:")
            if ok and path.strip():
                self.wf_call("/api/workflows/import", {"path": path.strip()},
                             lambda r: (self.render_workflow(), self.toast(f"Đã nạp {len(r.get('imported') or [])} kỹ năng.")))
        self.wf_call("/api/workflows/import", {}, done, fail)

    def remove_skill(self, name):
        if confirm(self, f"Gỡ kỹ năng {name} khỏi workflow này?"):
            self.wf_call("/api/workflows/remove-skill", {"name": name}, lambda _r: self.render_workflow())

    def wf_sync(self):
        self.wf_call("/api/workflows/sync", {}, lambda r: self.toast(
            f"Đã đồng bộ: {r['sync'].get('claude')} kỹ năng cho Claude Code, {r['sync'].get('codex')} cho Codex, "
            f"{r['sync'].get('zip')} file zip cho Claude desktop (thư mục dist của workflow)."))

    def add_request(self):
        def done(r):
            w = self.current_wf()
            if w is not None and "requests" in r:
                w["requests"] = r["requests"]
            self.wf_request.clear()
            self.render_workflow()
            self.toast("Đã thêm yêu cầu. Bấm Chạy (hoặc Chỉ áp dụng yêu cầu) để AI sửa kỹ năng.")
        self.wf_call("/api/workflows/request", {"text": self.wf_request.toPlainText()[:6000], "target": self.wf_target.currentData() or ""}, done)

    def clear_requests(self):
        if not confirm(self, "Xóa hết yêu cầu chưa xử lý?"):
            return

        def done(_r):
            w = self.current_wf()
            if w is not None:
                w["requests"] = []
            self.render_workflow()
        self.wf_call("/api/workflows/clear-requests", {}, done)

    def wf_run(self, engine, mode):
        def done(r):
            self.wf["status"] = r.get("status") or {}
            self.render_wf_status()
            self.toast("Đang để AI sửa kỹ năng theo yêu cầu…" if mode == "apply" else
                       "Đã bắt đầu chạy workflow. Theo dõi thanh tiến độ và nhật ký.")
        self.wf_call("/api/workflows/run", {"engine": engine, "mode": mode}, done)

    def wf_stop_run(self):
        def done(r):
            self.wf["status"] = r.get("status") or {}
            self.render_wf_status()
        self.wf_call("/api/workflows/stop", {}, done)

    def wf_copy(self):
        def done(r):
            copy_text(r.get("prompt") or "")
            self.toast("Đã chép lệnh. Mở Claude desktop với thư mục HanaMedia rồi dán vào.")
        self.wf_call("/api/workflows/prompt", {"mode": "run"}, done)

    # ------------------------------------------------------------------ thoại phim
    def nr_visible(self):
        return self.wf["owner"] and self.wf["slug"] == NR_SLUG

    def load_narration(self):
        self.nr_panel.setVisible(self.nr_visible())
        if not self.nr_visible() or self.nr_busy:
            return

        def ok(r):
            self.nr = r
            self.render_narration()
        self._async(lambda: self.api.post("/api/narration/status", {}), ok, lambda _e: None)

    def nr_call(self, path, body, done=None):
        if self.nr_busy:
            return
        self.nr_busy = True

        def ok(r):
            self.nr_busy = False
            self.nr = r
            self.render_narration()
            if done:
                done(r)

        def fail(e):
            self.nr_busy = False
            self.toast(e, True)
        self._async(lambda: self.api.post(path, body), ok, fail)

    def render_narration(self):
        nr = self.nr
        if not nr:
            return
        brief = nr.get("brief") or {}
        focus = self.focusWidget()
        if focus is not self.nr_genre:
            v = self.nr_genre.currentData() or brief.get("genre") or ""
            self.nr_genre.blockSignals(True)
            self.nr_genre.clear()
            for g in nr.get("genres") or []:
                self.nr_genre.addItem(f"{g.get('name')} · {g.get('samples')} mẫu", g.get("slug"))
            i = self.nr_genre.findData(v)
            self.nr_genre.setCurrentIndex(i if i >= 0 else 0)
            self.nr_genre.blockSignals(False)
        if not self.nr_language.count():
            for k, v in (nr.get("languages") or {}).items():
                self.nr_language.addItem(v, k)
            self.nr_language.setCurrentIndex(max(0, self.nr_language.findData(brief.get("language") or "vi")))
            self.nr_note.setPlainText(brief.get("note") or "")
        self._nr_genre_info()
        auto = nr.get("auto") or {}
        if focus is not self.nr_profile:
            v = self.nr_profile.currentData() or ""
            self.nr_profile.clear()
            for p in nr.get("profiles") or []:
                self.nr_profile.addItem(p.get("name"), p.get("id"))
            if not self.nr_profile.count():
                self.nr_profile.addItem("(chưa có giọng — vào AI Voice để nhân bản)", "")
            if auto.get("enabled") and auto.get("profile") and self.nr_profile.findData(auto["profile"]) >= 0:
                v = auto["profile"]
            if self.nr_profile.findData(v) >= 0:
                self.nr_profile.setCurrentIndex(self.nr_profile.findData(v))
        results = nr.get("results") or []
        self.nr_count.setText(f"Bài thoại · {len(results)} bài" if results else "Bài thoại")
        if focus is not self.nr_auto:
            self.nr_auto.setChecked(bool(auto.get("enabled")))
        self.nr_auto_info.setText("" if not auto.get("enabled") else
                                  "Chưa cài AI Engine trong AI Voice — cài xong tool mới tự đọc được." if not nr.get("voice_installed") else
                                  f"Đang bật: bài thoại mới từ {fmt_time(auto.get('since') or 0)} sẽ tự đọc và tự ghép. Bài cũ hơn vẫn bấm tay như trước.")
        sig = repr(results)
        if self._lists.get("nr") == sig:
            return
        self._lists["nr"] = sig
        self._clear(self.nr_results)
        if not results:
            self.nr_results.addWidget(label("Chưa có bài thoại nào. Gửi video, lưu thiết lập rồi bấm Chạy workflow.", "muted"))
        for r in results:
            self.nr_results.addWidget(self._nr_item(r))

    def _nr_item(self, r):
        frame, l = card()
        l.addWidget(label(str(r.get("name")), "h2"))
        if r.get("error"):
            l.addWidget(label(str(r["error"]), "error"))
            return frame
        meta = f"{r.get('lines')} đoạn · {r.get('spoken')}s có thoại" + (f" / {r.get('duration')}s" if r.get("duration") else "") \
            + (f" · {r.get('genre')}" if r.get("genre") else "")
        l.addWidget(label(meta, "muted"))
        l.addWidget(label(" ".join(r.get("preview") or []), "muted"))
        if r.get("group"):
            done_all = r.get("voice_done") == r.get("voice_total")
            l.addWidget(label(f"{'🤖 Tự động · ' if r.get('auto') else ''}AI Voice: {r.get('voice_done')}/{r.get('voice_total')} dòng đã có giọng"
                              + (" · đang ghép vào video…" if r.get("auto") and done_all and not r.get("muxed") and not r.get("mux_error") else ""),
                              "ok" if done_all else None))
        if r.get("auto_error"):
            l.addWidget(label(f"Không tự tạo giọng được: {r['auto_error']}", "error"))
        if r.get("mux_error"):
            l.addWidget(label(f"Ghép tự động lỗi: {r['mux_error']} — bấm Ghép vào video để thử lại.", "error"))
        path = r.get("path")
        btns = [button("Đưa lại sang AI Voice" if r.get("group") else "→ Đưa sang AI Voice",
                       slot=lambda _=False: self.nr_to_voice(path, bool(r.get("group"))))]
        if r.get("group"):
            btns.append(button("Mở dự án giọng", slot=lambda _=False, g=r["group"]: self.open_voice_group(g)))
            mux = button("🎬 Ghép vào video", primary=True, slot=lambda _=False: self.nr_mux(path),
                         tip="Ghép giọng vào video đúng mốc giây, giữ nhạc nền (hạ nhỏ)" if r.get("has_video")
                         else "Không thấy video gốc trong input/ hoặc input-done/")
            mux.setEnabled(r.get("voice_done") == r.get("voice_total") and bool(r.get("has_video")))
            btns.append(mux)
        btns.append(button("Mở file", slot=lambda _=False: self._async(lambda: self.api.post("/api/narration/reveal", {"path": path}))))
        l.addWidget(row(*btns))
        if r.get("muxed"):
            l.addWidget(label(f"Đã ghép: {str(r['muxed']).replace(chr(92), '/').split('/')[-1]}", "ok"))
        return frame

    def _nr_genre_info(self, *_):
        nr = self.nr or {}
        cur = next((g for g in nr.get("genres") or [] if g.get("slug") == self.nr_genre.currentData()), None)
        self.nr_genre_info.setText(f"{cur.get('name')}: {cur.get('samples')} kịch bản mẫu" if cur else "")

    def nr_save_brief(self):
        self.nr_call("/api/narration/brief", {"genre": self.nr_genre.currentData() or "", "language": self.nr_language.currentData() or "vi",
                                              "note": self.nr_note.toPlainText()[:600]},
                     lambda _r: self.toast("Đã lưu thiết lập. Bấm Chạy workflow để viết thoại."))

    def nr_open_genre(self):
        genre = self.nr_genre.currentData() or ""
        self._async(lambda: self.api.post("/api/narration/open-genre", {"genre": genre}))

    def nr_add_sample(self):
        def done(r):
            self.nr_sample.clear()
            self.nr_sample_title.clear()
            self.toast(f"Đã lưu mẫu {r.get('saved')} vào thể loại. Lần chạy tới AI sẽ đọc mẫu này.")
        self.nr_call("/api/narration/sample", {"genre": self.nr_genre.currentData() or "", "text": self.nr_sample.toPlainText()[:60000],
                                               "title": self.nr_sample_title.text()}, done)

    def nr_add_genre(self):
        def done(r):
            self.nr_new_genre.clear()
            i = self.nr_genre.findData(r.get("created"))
            if i >= 0:
                self.nr_genre.setCurrentIndex(i)
            self.toast("Đã thêm thể loại. Dán vài kịch bản mẫu rồi mở thư mục để sửa phong-cach.md nếu muốn.")
        self.nr_call("/api/narration/genre", {"name": self.nr_new_genre.text()}, done)

    def _voice_settings(self):
        s = va_settings()
        return {"speed": s["speed"], "nfe": s["nfe"], "gap": s["gap"], "format": s["format"]}

    def nr_to_voice(self, path, again):
        profile = self.nr_profile.currentData()
        if not profile:
            return self.toast("Chưa có giọng đọc. Vào AI Voice để nhân bản giọng trước.", True)
        if again and not confirm(self, "Tạo lại dự án giọng mới từ bài thoại này? (Dự án cũ vẫn còn trong AI Voice.)"):
            return
        self.nr_call("/api/narration/to-voice", {"path": path, "profile": profile, "settings": self._voice_settings()},
                     lambda r: self.toast(f"Đã tạo dự án “{r['made'].get('title')}” ({r['made'].get('lines')} dòng) trong AI Voice. "
                                          "Sửa chữ nếu cần rồi bấm Tạo giọng nói."))

    def nr_mux(self, path):
        self.toast("Đang ghép giọng vào video…")

        def done(r):
            m = r.get("muxed") or {}
            late, over = m.get("late") or [], m.get("over")
            out = str(m.get("output") or "").replace("\\", "/").split("/")[-1]
            self.toast(f"Đã ghép xong: {out}" + (f" · đã nén nhẹ {len(m['fitted'])} câu cho vừa cảnh" if m.get("fitted") else "")
                       + (f" · dòng {', '.join(str(x) for x in late[:8])} vẫn trễ — nên viết ngắn lại" if late else "")
                       + (f" · giọng dài hơn video {over}s (phần cuối bị cắt)" if over else ""), bool(late or over))
        self.nr_call("/api/narration/mux", {"path": path}, done)

    def nr_auto_toggled(self, on):
        if on and not self.nr_profile.currentData():
            self.nr_auto.setChecked(False)
            return self.toast("Chọn giọng đọc trước (nhân bản giọng trong AI Voice).", True)
        self.nr_call("/api/narration/auto", {"enabled": bool(on), "profile": self.nr_profile.currentData() or "", "settings": self._voice_settings()},
                     lambda _r: self.toast("Đã bật tự động: bài thoại mới sẽ tự đọc và tự ghép vào video." if on else "Đã tắt tự động."))

    def nr_profile_changed(self, *_):
        if self.nr_auto.isChecked():
            self.nr_call("/api/narration/auto", {"enabled": True, "profile": self.nr_profile.currentData() or "", "settings": self._voice_settings()})

    def open_voice_group(self, group):
        voice = self.window.pages.get("voice")
        self.window.show_page("voice")
        if voice is not None and hasattr(voice, "open_group"):
            voice.open_group(group)
