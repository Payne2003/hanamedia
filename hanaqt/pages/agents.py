"""Không gian Agent (agentsView của bản web).

Gồm: tiến độ kịch bản đang chạy, khung Workflow (chỉ máy được quyền workflow), tóm tắt kịch bản,
Thoại phim (workflow thoai-phim) và phần cài đặt Claude / Codex + danh sách kết quả.
Payload các endpoint lấy đúng theo web/app.js (renderClaude, claudeImport, loadWorkflows, wf*, nr*).
"""
import html
import time
import uuid

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLineEdit, QMessageBox,
                               QPlainTextEdit, QProgressBar, QSpinBox, QVBoxLayout)

from ..api import run_async
from ..base import Page, scroll_page
from ..services.studio_transfer import PrefsResume, package_from_read, transfer
from ..settings_store import prefs
from ..widgets import Pill, Segmented, Stepper, button, card, label, note, page_header, row, section

DEFAULT_COMMAND = "Chạy hanamedia-wildlife-workflow"
NR_SLUG = "thoai-phim"
OUTLINE_SLUG = "kich-ban"  # «Kịch bản theo sườn»: chạy theo sườn trong thư viện, không gửi video
VA_DEFAULT = {"speed": 1, "nfe": 32, "gap": .28, "format": "mp3"}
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
WF_UI[OUTLINE_SLUG] = {"order": ["tool", "analyst", "writer", "conductor", "studio"], "item": "kịch bản",
                       "flow": [("tool", "Nhận sườn + chủ đề"), ("analyst", "Đọc sườn theo hồi"), ("writer", "Viết kịch bản theo sườn"),
                                ("conductor", "Kiểm theo sườn"), ("studio", "Chờ duyệt kịch bản"), ("done", "Hoàn tất")],
                       "intro": "Chọn một sườn trong thư viện, nhập chủ đề mới: Agent viết kịch bản bám đúng từng hồi của sườn, "
                                "tự kiểm rồi chờ bạn duyệt trước khi vào Studio."}


def duration_text(seconds):
    seconds = max(0, int(seconds or 0))
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return f"{h} giờ {m} phút" if h else f"{m} phút {s:02d} giây" if m else f"{s} giây"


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


def clean_line(text):
    return " ".join(str(text or "").split())[:200]


def copy_text(text):
    QGuiApplication.clipboard().setText(text)


class AgentsPage(Page):
    key = "agents"
    title = "Viết kịch bản"
    run_finished = Signal(int)   # workflow vừa chạy xong (mã thoát) — không gian Viết kịch bản dùng để tự sang bước Kiểm duyệt

    def __init__(self, window):
        super().__init__(window)
        self.claude = None
        self.claude_busy = False
        self.importing = set()
        self.auto_retry = {}  # chữ ký gói tự đưa bị lỗi → lúc được tự thử lại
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
        self._resume = None
        self.embedded = False

        lay = scroll_page(self)
        self._lay = lay

        # ---- đầu trang (CLI Workflow Runner) ----
        self.send_btn = button("Gửi video", primary=True, slot=self.send_video, icon="upload")
        self.remake_btn = button("Ghép theo Video Mẫu", icon="film", slot=self.window.open_style_remake)
        self.header = page_header("Script Writing & CLI Workflow", "Viết kịch bản & Workflow CLI",
                                  "Điều phối Claude Code / Codex từ video nguồn đến kịch bản và Tạo video hàng loạt.",
                                  [self.send_btn, self.remake_btn,
                                   button("Thư mục chung", icon="folder",
                                          slot=lambda: self.claude_call("/api/claude/folder", {"action": "open"}))])
        lay.addWidget(self.header)
        self.intro = label(WF_UI["wildlife"]["intro"], "muted")
        self.intro.hide()   # mô tả workflow hiện ở tooltip của tab
        self.wf_select = Segmented([("wildlife", "Wildlife")], "wildlife")
        self.wf_select.changed.connect(self.select_workflow)
        self.wf_pick_label = self.wf_select
        self.wf_new = button("Workflow", slot=self.new_workflow, icon="plus")
        self.wf_new.setObjectName("ghost")
        self.engine_pill = Pill("", "ok")
        self.wf_row = row(self.wf_select, self.wf_new, None, self.engine_pill, stretch_end=False)
        lay.addWidget(self.wf_row)

        # ---- cắt cảnh xong ----
        self.notice, nl = card()
        self.notice.setObjectName("banner")
        self.notice_text = label("")
        nl.addWidget(self.notice_text)
        self.notice_open = button("Mở Claude / Codex phân tích", primary=True, icon="play", slot=lambda: self.notice_action("open"))
        self.notice_copy = button("Chép lệnh", icon="copy", slot=lambda: self.notice_action("copy"))
        self.notice_later = button("Để sau", slot=lambda: self.notice_action("later"))
        nl.addWidget(row(self.notice_open, self.notice_copy, self.notice_later))
        self.notice.hide()
        lay.addWidget(self.notice)

        # ---- dự án đang xử lý ----
        prog, pl = card()
        prog.setObjectName("section")
        pl.setSpacing(6)
        head = QHBoxLayout()
        left = QVBoxLayout()
        left.setSpacing(3)
        left.addWidget(label("DỰ ÁN ĐANG XỬ LÝ", "groupLabel", wrap=False))
        self.ap_name = label("Chưa có kịch bản đang chạy", "h2")
        left.addWidget(self.ap_name)
        self.ap_sub = label("", "small", wrap=False)
        left.addWidget(self.ap_sub)
        head.addLayout(left, 1)
        right = QVBoxLayout()
        right.setSpacing(0)
        self.ap_pct = label("0%", "bigPct", wrap=False)
        self.ap_pct.setAlignment(Qt.AlignRight)
        self.ap_step = label("", "small", wrap=False)
        self.ap_step.setAlignment(Qt.AlignRight)
        right.addWidget(self.ap_pct)
        right.addWidget(self.ap_step)
        head.addLayout(right)
        pl.addLayout(head)
        self.ap_bar = QProgressBar()
        self.ap_bar.setRange(0, 100)
        self.ap_bar.setTextVisible(False)
        pl.addWidget(self.ap_bar)
        self.ap_steps = Stepper()
        pl.addWidget(self.ap_steps)
        self.prog_card = prog
        lay.addWidget(prog)

        # ---- kịch bản theo sườn: chọn sườn trong thư viện (không gửi video) ----
        self.ol_refresh = button("Tải lại", icon="refresh", slot=self.load_outlines)
        self.ol_refresh.setObjectName("ghost")
        self.ol_panel, ol = section("Viết kịch bản theo sườn", self.ol_refresh,
                                    button("Mở thư viện sườn", icon="chevron-right", slot=self.open_outline_library))
        ol.addWidget(label("Không cần gửi video. Chọn sườn đã có trong thư viện, nhập chủ đề mới rồi bấm Viết kịch bản: "
                           "Agent viết kịch bản bám đúng từng hồi của sườn, tự kiểm theo sườn rồi chờ bạn duyệt.", "small"))
        self.ol_pick = QComboBox()
        self.ol_pick.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.ol_pick.setMinimumContentsLength(20)
        self.ol_pick.currentIndexChanged.connect(self._outline_picked)
        ol.addWidget(label("Sườn trong thư viện", "fieldLabel", wrap=False))
        ol.addWidget(self.ol_pick)
        self.ol_info = label("", "small")
        ol.addWidget(self.ol_info)
        ol.addWidget(label("Chủ đề / ý tưởng câu chuyện mới", "fieldLabel", wrap=False))
        self.ol_topic = QPlainTextEdit()
        self.ol_topic.setPlaceholderText("Ví dụ: Chú hổ con lạc mẹ giữa mùa lũ, học cách tự săn mồi và tìm về đàn.")
        self.ol_topic.setFixedHeight(64)
        ol.addWidget(self.ol_topic)
        self.ol_chars = QLineEdit()
        self.ol_chars.setPlaceholderText("Để trống = Agent tự đặt nhân vật phù hợp chủ đề")
        self.ol_seconds = QSpinBox()
        self.ol_seconds.setRange(10, 7200)
        self.ol_seconds.setSingleStep(10)
        self.ol_seconds.setSuffix(" giây")
        self.ol_seconds.setValue(120)
        chars_col, secs_col = QVBoxLayout(), QVBoxLayout()
        chars_col.addWidget(label("Nhân vật (tùy chọn)", "fieldLabel", wrap=False))
        chars_col.addWidget(self.ol_chars)
        secs_col.addWidget(label("Thời lượng mục tiêu", "fieldLabel", wrap=False))
        secs_col.addWidget(self.ol_seconds)
        pair = QHBoxLayout()
        pair.addLayout(chars_col, 3)
        pair.addLayout(secs_col, 1)
        ol.addLayout(pair)
        self.ol_claude = button("Viết kịch bản bằng Claude Code", primary=True, icon="play", slot=lambda: self.outline_run("claude"))
        self.ol_codex = button("Viết kịch bản bằng Codex", icon="play", slot=lambda: self.outline_run("codex"))
        self.ol_gemini = button("Viết kịch bản bằng Gemini CLI", icon="play", slot=lambda: self.outline_run("gemini"))
        ol.addWidget(row(self.ol_claude, self.ol_codex, self.ol_gemini))
        self.outlines = []
        self.ol_panel.hide()
        lay.addWidget(self.ol_panel)

        # ---- chạy & nhật ký ----
        self.run_pill = Pill("Chưa chạy", "muted")
        copy_log = button("Sao chép", icon="copy", slot=lambda: (copy_text(self.wf_log.toPlainText()), self.toast("Đã chép nhật ký.")))
        self.wf_stop = button("Dừng", icon="pause", slot=self.wf_stop_run)
        self.wf_panel, wl = section("Chạy & nhật ký", self.run_pill, copy_log, self.wf_stop)
        # tóm tắt dễ hiểu: đang ở bước nào, bao nhiêu %, đang làm gì, chạy bao lâu
        self.wf_state = label("", "h3")
        self.wf_state.setTextFormat(Qt.RichText)
        wl.addWidget(self.wf_state)
        self.wf_bar = QProgressBar()
        self.wf_bar.setRange(0, 100)
        self.wf_bar.setTextVisible(False)
        self.wf_bar.setFixedHeight(8)
        wl.addWidget(self.wf_bar)
        self.wf_doing = label("", "small")
        wl.addWidget(self.wf_doing)
        wl.addWidget(label("Nhật ký chi tiết (Agent đang làm gì, từng bước)", "fieldLabel", wrap=False))
        self.wf_log = QPlainTextEdit()
        self.wf_log.setObjectName("log")
        self.wf_log.setReadOnly(True)
        self.wf_log.setPlaceholderText("Bấm Chạy: từng việc Agent làm hiện ở đây bằng chữ dễ hiểu "
                                       "(💬 Agent nói · • đang làm · ✕ lỗi · ✓ hoàn tất).")
        self.wf_log.setMinimumHeight(300)
        wl.addWidget(self.wf_log)
        self.wf_engines = label("", "small", wrap=False)
        self.run_claude = button("Chạy bằng Claude Code", primary=True, icon="play", slot=lambda: self.wf_run("claude", "run"))
        self.run_codex = button("Chạy bằng Codex", icon="play", slot=lambda: self.wf_run("codex", "run"))
        self.run_gemini = button("Chạy bằng Gemini CLI", icon="play", slot=lambda: self.wf_run("gemini", "run"))
        self.copy_cmd = button("Chép lệnh cho Claude desktop", icon="copy", slot=self.wf_copy)
        self.copy_log_btn = copy_log
        self.run_row = row(self.run_claude, self.run_codex, self.run_gemini, self.copy_cmd, None, self.wf_engines,
                           stretch_end=False)
        wl.addWidget(self.run_row)
        self.wf_run_info = label("", "small")
        wl.addWidget(self.wf_run_info)
        self.wf_panel.hide()
        lay.addWidget(self.wf_panel)

        # ---- tóm tắt kịch bản ----
        self.as_open = button("Mở bước Kiểm duyệt", primary=True, slot=self.open_review, icon="file")
        self.as_open.hide()
        sc, sl = section("Tóm tắt kịch bản", self.as_open)
        self.as_info = label("", "small")
        self.as_pills = [Pill("", "accent"), Pill("", "muted"), Pill("", "muted")]
        self.as_state = Pill("", "warn")
        sl.addWidget(row(*self.as_pills, None, self.as_state, stretch_end=False))
        self.as_body = label("Chưa có kịch bản nào. Khi Claude Code / Codex viết xong kịch bản vào output/, tóm tắt hiện ở đây.", "muted")
        self.as_body.setTextFormat(Qt.RichText)
        sl.addWidget(self.as_body)
        self.as_rows = QVBoxLayout()
        self.as_rows.setSpacing(6)
        sl.addLayout(self.as_rows)
        sl.addWidget(self.as_info)
        self.as_file = ""
        self.summary_card = sc
        lay.addWidget(sc)

        # ---- thoại phim: trang riêng ----
        self.nr_panel = note("Bài thoại, giọng đọc và ghép video của workflow Thoại phim nằm ở trang Thoại phim.", "accent", "film")
        go = button("Mở trang Thoại phim", icon="chevron-right", slot=lambda: self.window.show_page("narration"))
        go.setObjectName("small")
        self.nr_panel.layout().addWidget(go)
        self.nr_panel.hide()
        lay.insertWidget(lay.count(), self.nr_panel)

        # ---- Claude / Codex ----
        self.claude_card = self._build_claude()
        lay.addWidget(self.claude_card)
        lay.addStretch(1)

        self.board_timer = QTimer(self, interval=3000, timeout=self.poll_agents)
        # Bản web chạy pollClaude mọi lúc (kể cả khi đang ở trang khác) để tự đưa kết quả vào Studio.
        self.claude_timer = QTimer(self, interval=6000, timeout=self.poll_claude)
        self.claude_timer.start()
        self._prep_wait_seq = None
        self._prep_finish = None
        self._prep_timer = QTimer(self, interval=900, timeout=lambda: self.poll_claude(force=True))
        QTimer.singleShot(1500, self.poll_claude)

    # ------------------------------------------------------------------ dựng giao diện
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

    def set_embedded(self):
        """Chế độ trong không gian Viết kịch bản: trang chỉ còn việc theo dõi lần chạy (trạng thái + nhật ký).

        Chọn sườn + bấm chạy nằm ở bước 01; tiến độ % + «đang ở phần nào» nằm ở đầu không gian; tóm tắt kịch bản và duyệt
        nằm ở bước 04; chuyển / xuất nằm ở bước 05 — nên các khối trùng lặp được ẩn (đối tượng vẫn còn để vòng thăm dò chạy bình thường).
        """
        self.embedded = True
        for w in (self.header, self.prog_card, self.summary_card, self.claude_card, self.ol_panel, self.notice, self.copy_cmd,
                  self.copy_log_btn, self.wf_new):
            w.hide()
        self.bar = row(self.send_btn, self.remake_btn, None, stretch_end=False)
        self._lay.insertWidget(0, self.bar)

    def engine_auto(self):
        """Engine dùng khi người dùng không chọn: Claude Code → Codex → Gemini CLI, cái nào đã cài trước."""
        eng = self.wf["engines"] or {}
        return next((e for e in ("claude", "codex", "gemini") if eng.get(e)), "")

    # ------------------------------------------------------------------ vòng đời trang
    def on_show(self):
        super().on_show()
        self.load_workflows()
        self.render_agents()
        self.poll_agents()
        self.board_timer.start()

    def on_hide(self):
        super().on_hide()
        self.board_timer.stop()

    def _async(self, fn, done=None, fail=None):
        return run_async(fn, done or (lambda _r: None), fail or (lambda e: self.toast(e, True)))

    # ------------------------------------------------------------------ Claude / Codex
    def command(self):
        w = self.current_wf()
        return (self.wf["owner"] and w and w.get("command")) or DEFAULT_COMMAND

    def claude_call(self, path, body=None, done=None, fail=None, timeout=None):
        def ok(r):
            self.claude = r
            self.render_claude()
            if done:
                done(r)
        return self._async(lambda: self.api.post(path, body or {}, timeout=timeout), ok, fail)

    def blocked(self, r):
        c = self.claude or {}
        return r.get("script_review") == "Reviewing" or (
            bool(c.get("review_required")) and r.get("script_review") != "Approved" and str(r.get("file") or "").lower().endswith(".json"))

    def poll_claude(self, force=False):
        if (self.claude_busy and not force) or not self.api.ready or getattr(self, "_polling_claude", False):
            return
        self._polling_claude = True

        def ok(r):
            self._polling_claude = False
            self.claude = r
            self.render_claude()
            self.show_notice(r.get("notices") or [])
            self._check_prepare_done(r)
            if r.get("auto"):
                now = time.time()
                for item in r.get("results") or []:
                    if (not item.get("imported") and not item.get("folder_imported") and not item.get("error")
                            and not item.get("review_pending") and not self.blocked(item) and now - float(item.get("updated") or 0) > 40
                            and now >= self.auto_retry.get(item.get("signature") or item["path"], 0)):
                        self.claude_import(item["path"], item.get("signature"), auto=True)

        def fail(_e):
            self._polling_claude = False
        self._async(lambda: self.api.post("/api/claude/status", {}), ok, fail)

    def _check_prepare_done(self, r):
        prep = (r or {}).get("prepare") or {}
        active = bool(prep.get("active"))
        seq = int(prep.get("seq") or 0)
        if not hasattr(self, "_prep_timer"):
            return
        if active:
            if not self._prep_timer.isActive():
                self._prep_timer.start()
            return
        if self._prep_timer.isActive():
            self._prep_timer.stop()
        if getattr(self, "_prep_wait_seq", None) is not None and seq >= self._prep_wait_seq:
            self._prep_wait_seq = None
            cb = getattr(self, "_prep_finish", None)
            self._prep_finish = None
            if callable(cb):
                cb()
            err = str(prep.get("error") or "").strip()
            if err:
                self.toast(f"Cắt cảnh lỗi: {err}", True)
            elif prep.get("multi"):
                items = prep.get("items") or []
                failed = prep.get("failed") or []
                self.toast(
                    f"Đã chép {len(items)} video vào input/. Mở từng đoạn chat Claude / Codex và dán lệnh của từng dự án "
                    f"(nút “Chép lệnh”)." + (f" Bỏ qua {len(failed)} video lỗi: {failed[0]}" if failed else ""),
                    bool(failed) and not items,
                )
            elif prep.get("sent"):
                s = prep["sent"]
                self.toast(
                    f"Đã gửi \"{s.get('name')}\" vào thư mục input"
                    + (f" (kèm {s['cuts']} điểm cắt)" if s.get("cuts") is not None else "")
                    + (f" · {s['pack'].get('sheets')} tờ ảnh" if s.get("pack") else "")
                    + f". Mở Claude desktop hoặc Codex và gõ: {DEFAULT_COMMAND}"
                )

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
        # hàng đợi tự chạy + tiến độ cắt cảnh nền
        q = c.get("queue") or {"queue": [], "history": []}
        prep = c.get("prepare") or {}
        engines = c.get("engines") or {}
        items = []
        if prep.get("active"):
            count_txt = f" ({int(prep.get('done') or 0) + 1}/{prep.get('total')})" if (prep.get("total") or 0) > 1 else ""
            items.append((label(f"✂️ Đang cắt cảnh {prep.get('video') or ''}{count_txt} · {prep.get('phase') or 'Đang xử lý FFmpeg…'}"),))
        if engines and not any(engines.get(k) for k in ("claude", "codex", "gemini")) and c.get("autorun") is not False:
            items.append((label("Máy này chưa có Claude Code, Codex hay Gemini CLI nên chưa tự chạy được — bấm Kiểm tra máy để cài / đăng nhập. "
                                "Video gửi đi vẫn được chép vào input/.", "error"),))
        cur = q.get("current")
        if cur:
            eng = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}.get(cur.get("engine"), "")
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

    def send_video(self, workflow=None, btn=None):
        """Gửi video cho workflow đang chọn (hoặc workflow chỉ định, ví dụ thoai-phim từ trang Thoại phim)."""
        if self.claude_busy:
            return
        owner = self.wf["owner"]
        slug = workflow if isinstance(workflow, str) and workflow else (self.wf["slug"] if owner else "wildlife")
        multi = bool(owner and slug == "universal")
        start_dir = str((self.claude or {}).get("folder") or "")
        vid_filter = "Video (*.mp4 *.mov *.mkv *.webm *.m4v *.avi);;Tất cả (*.*)"
        if multi:
            paths, _ = QFileDialog.getOpenFileNames(
                self, "Chọn các video kịch bản (giữ Ctrl / Shift để chọn nhiều)", start_dir, vid_filter
            )
            paths = [p for p in paths if str(p).strip()]
            if not paths:
                return
            body = {"workflow": slug, "multi": True, "paths": paths[:100], "background": True}
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Chọn video gốc", start_dir, vid_filter)
            if not path or not str(path).strip():
                return
            body = {"workflow": slug, "multi": False, "path": str(path).strip(), "background": True}

        self.claude_busy = True
        btn = btn or self.send_btn
        old_text = btn.text()
        btn.setEnabled(False)
        btn.setText("  Đang cắt cảnh…")

        def finish():
            self.claude_busy = False
            btn.setEnabled(True)
            btn.setText(old_text)

        def ok(r):
            if r.get("accepted"):
                prep = r.get("prepare") or {}
                self._prep_wait_seq = int(prep.get("seq") or 0)
                self._prep_finish = finish
                if not self._prep_timer.isActive():
                    self._prep_timer.start()
                self.toast(f"Đã nhận \"{prep.get('video') or 'video'}\" — đang phân tích & cắt cảnh FFmpeg ở nền…")
                return
            finish()
            if r.get("sent_many"):
                q = r["sent_many"]
                failed = q.get("failed") or []
                self.toast(f"Đã chép {len(q.get('items') or [])} video vào input/. Mở từng đoạn chat Claude / Codex và dán lệnh của từng dự án "
                           f"(nút “Chép lệnh”)." + (f" Bỏ qua {len(failed)} video lỗi: {failed[0]}" if failed else ""),
                           bool(failed) and not q.get("items"))
            elif r.get("queued"):
                qd = r["queued"]
                en_name = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}.get(qd.get("engine"), "Claude Code")
                self.toast(f"Đã nhận \"{qd.get('name')}\". " + (f"Đang xếp hàng thứ {qd['position']}. " if (qd.get("position") or 0) > 1 else "")
                           + f"Tool tự chạy workflow bằng {en_name}.")
            elif r.get("sent") and r.get("autorun") and r.get("engines") and not any(r["engines"].get(k) for k in ("claude", "codex", "gemini")):
                self.toast(f"Đã chép \"{r['sent'].get('name')}\" vào input nhưng CHƯA tự chạy: tool không tìm thấy Claude Code, Codex "
                           "hay Gemini CLI trên máy này. Bấm Kiểm tra máy để cài và đăng nhập.", True)
                self.check_machine()
            elif r.get("sent"):
                s = r["sent"]
                self.toast(f"Đã gửi \"{s.get('name')}\" vào thư mục input" + (f" (kèm {s['cuts']} điểm cắt)" if s.get("cuts") is not None else "")
                           + (f" · {s['pack'].get('sheets')} tờ ảnh" if s.get("pack") else "")
                           + f". Mở Claude desktop hoặc Codex và gõ: {DEFAULT_COMMAND}")

        def fail(e):
            finish()
            self.toast(e, True)
        self.claude_call("/api/claude/send", body, ok, fail, timeout=60)

    def change_folder(self):
        def fail(_e):
            path, ok = QInputDialog.getText(self, "Đổi thư mục", "Không mở được hộp chọn thư mục.\n"
                                            "Dán đường dẫn thư mục HanaMedia (thư mục chứa input và output):")
            if ok and path.strip():
                self.claude_call("/api/claude/folder", {"action": "path", "path": path.strip()})
        self.claude_call("/api/claude/folder", {"action": "pick"},
                         lambda _r: self.toast("Đã đổi thư mục chung. Nhớ mở đúng thư mục này trong Claude desktop / Codex."), fail, timeout=320)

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

        state = self.window.state or {}
        valid_accounts = {a.get("id") for a in (state.get("accounts") or []) if a.get("id")}
        if self._resume is None:
            self._resume = PrefsResume()
        resume = self._resume

        def work():
            r = self.api.post("/api/claude/read", {
                "path": path,
                "aspect": options.get("aspect") or "16:9",
                "duration": options.get("duration") or 8,
            })
            pkg = package_from_read(r, path, options)
            mark = lambda: self.api.post("/api/claude/mark", {"signature": r.get("signature"), "folder_key": r.get("folder_key")})  # noqa: E731
            salt = str(uuid.uuid4()) if again else ""
            try:
                transfer(self.api, pkg, options=options, cost=cost, valid_accounts=valid_accounts, resume=resume, mark=mark, salt=salt)
            except Exception as error:  # noqa: BLE001
                if "Mã yêu cầu đã được dùng" not in str(error):
                    raise
                transfer(self.api, pkg, options=options, cost=cost, valid_accounts=valid_accounts, resume=resume, mark=mark,
                         salt=str(uuid.uuid4()))
            return len(pkg.scenes), r.get("name")

        def ok(res):
            self.importing.discard(sig)
            n, name = res
            self.toast(f"{'Workflow xong · đã tự ' if auto else 'Đã '}đưa {n} prompt của \"{name}\" vào hàng đợi Studio, đúng thứ tự cảnh. "
                       "Bấm ▶ Chạy để tạo video.")
            self.claude_call("/api/claude/status")
            self.window.refresh()

        def fail(e):
            self.importing.discard(sig)
            self.auto_retry[sig] = time.time() + 300  # lỗi lặp lại: 5 phút mới tự thử lại, không báo lỗi mỗi 6 giây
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
        if n.get("id") == self.notice_id and not self.notice.isHidden():  # isVisible() sai khi trang đang ẩn → kêu lại mỗi lượt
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
        QApplication.beep()

    def notice_action(self, act):
        nid = self.notice_id
        owner = self.wf["owner"]

        def work():
            msg = None
            if act == "open":
                r = self.api.post("/api/claude/open-chat", {"workflow": self.wf["slug"] if owner else "wildlife"})
                en_name = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}.get(r.get("engine"), "Claude Code")
                msg = f"Đã mở {en_name} với lệnh chạy workflow. Theo dõi trong cửa sổ đó."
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
            cl, cx, gm = e.get("claude") or {}, e.get("codex") or {}, e.get("gemini") or {}
            rows = [(bool(m.get("python")), "Python", "có" if m.get("python") else "chưa cài — workflow dùng Python để tạo file JSON",
                     [] if m.get("python") else [("Cài Python", "install", "python")])]
            for name, x, what in (("Claude Code", cl, "claude"), ("Codex", cx, "codex"), ("Gemini CLI", gm, "gemini")):
                found = bool(x.get("found"))
                hint = ("chưa cài" if what == "claude" else
                        "chưa cài (npm install -g @google/gemini-cli hoặc bấm Cài)" if what == "gemini" else
                        "chưa cài (cài app Codex hoặc bấm Cài)")
                rows.append((found and x.get("login") is not False, name,
                             f"{x.get('path')} · {login(x)}" if found else hint,
                             [("Đăng nhập", "login", what)] if found else [(f"Cài {name}", "install", what)]))
            for good, name, detail, actions in rows:
                btns = [button(t, slot=lambda _=False, k=k, v=v: self.machine_action(k, v)) for t, k, v in actions]
                self.machine_box.addWidget(row(label(f"{'✓' if good else '✕'} {name} · {detail}", "ok" if good else "error"), None, *btns,
                                               stretch_end=False))
            self.machine_box.addWidget(label("Chỉ cần một trong ba: Claude Code, Codex hoặc Gemini CLI. Cài / đăng nhập mở một cửa sổ dòng lệnh — "
                                             "chủ máy tự đăng nhập tài khoản của mình. Cài xong bấm Kiểm tra máy lại.", "muted"))

        def fail(e):
            self._clear(self.machine_box)
            self.machine_box.addWidget(label(str(e), "error"))
        self._async(lambda: self.api.post("/api/claude/machine", {}), ok, fail)

    def machine_action(self, kind, what):
        from ..services.install_watch import ui_lang, watch_install
        path, body = (("/api/claude/install", {"what": what, "lang": ui_lang()}) if kind == "install"
                      else ("/api/claude/login", {"engine": what}))

        def started(r):
            job = r.get("job")
            if not job:
                return self.toast("Đã mở cửa sổ dòng lệnh. Làm theo hướng dẫn trong đó rồi bấm Kiểm tra máy lại.")
            status = label(job.get("step") or "", "muted")
            self.machine_box.addWidget(status)

            def step(j):
                try:
                    status.setText(str(j.get("step") or ""))
                except RuntimeError:  # khung đã vẽ lại
                    pass

            def done(j):
                self.toast(str(j.get("message") or ""), j.get("state") == "error")
                if j.get("state") == "error" and j.get("log"):
                    QMessageBox.warning(self, str(j.get("name") or what), "\n".join(map(str, j["log"][-15:])))
                self.check_machine()
            watch_install(self, self.api, job, step, done)
        self._async(lambda: self.api.post(path, body), started)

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

    def poll_agents(self, force=False):
        if not (self.visible_now or force) or not self.api.ready or getattr(self, "_polling_agents", False):
            return
        self._polling_agents = True
        slug = self.wf["slug"]

        def ok(r):
            self._polling_agents = False
            if slug != self.wf["slug"]:
                return self.poll_agents(force)  # đã đổi workflow trong lúc chờ: hỏi lại bảng của workflow đang chọn
            self.board = r.get("board") or []
            self.render_agents()

        def fail(_e):
            self._polling_agents = False
        self._async(lambda: self.api.post("/api/claude/board", {"workflow": slug}), ok, fail)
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
        self.ap_step.setText("" if not focus else "Có bước bị lỗi — xem nhật ký" if failed else "Hoàn tất" if active == "done"
                             else f"Đang {step[1][0].lower()}{step[1][1:]}" if step else "")
        self.ap_pct.setText(f"{pct}%")
        self.ap_bar.setValue(pct)
        steps = []
        for sid, text in ui["flow"]:
            st = ("done" if active == "done" else "waiting") if sid == "done" else ((focus.get("stages") or {}).get(sid) or "waiting") if focus else "waiting"
            if sid == active and st not in ("error", "done"):
                st = "active"
            steps.append((text, st if st in ("done", "active", "error") else "waiting"))
        self.ap_steps.set_steps(steps)
        index = next((i for i, x in enumerate(ui["flow"]) if x[0] == active), None)
        self.step_info = {"index": index + 1 if index is not None else 0, "total": len(ui["flow"]),
                          "name": step[1] if step else "", "pct": pct, "failed": failed, "item": (focus or {}).get("name") or "",
                          "note": (focus or {}).get("video") or "", "done": active == "done"}
        if self.wf["owner"]:
            self.render_wf_status()
        w = self.current_wf() if self.wf["owner"] else None
        eng = (self.wf["status"] or {}).get("engine")
        eng_lbl = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}.get(eng, "")
        self.ap_sub.setText(" · ".join(x for x in ((w or {}).get("name") or "", eng_lbl) if x)
                            or "Master Agent")
        self.focus_name = (focus or {}).get("name") or ""
        self.render_script_summary()

    def pick_script(self):
        items = [r for r in ((self.claude or {}).get("results") or []) if not r.get("error") and str(r.get("file") or "").lower().endswith(".json")]
        if not items:
            return None
        n = self.focus_name.strip().lower()
        return next((r for r in items if n and str(r.get("name") or "").lower() == n), items[0])

    def render_script_summary(self):
        if not self.visible_now or self.script_busy or self.embedded:
            return
        r = self.pick_script()
        if not r:
            self.script_key = ("", 0)
            self.as_info.setText("")
            self.as_open.hide()
            self._render_scenes(None)
            self.as_body.show()
            self.as_body.setText("Chưa có kịch bản nào. Khi Claude Code / Codex viết xong kịch bản vào output/, tóm tắt hiện ở đây.")
            return
        k = f"{r.get('path')}|{r.get('updated')}|{r.get('script_review')}"
        if k == self.script_key[0] and time.time() - self.script_key[1] < 10:
            return
        self.script_busy = True

        def ok(s):
            self.script_busy = False
            self.script_key = (k, time.time())
            self._render_scenes(s)
            name = str(s.get("name") or "")
            self.as_info.setText(self.summary_info(s, name, self.focus_name))
            self.as_file = s.get("file") or ""
            self.as_open.show()

        def fail(e):
            self.script_busy = False
            self.script_key = (k, time.time())
            self._render_scenes(None)
            self.as_body.show()
            self.as_body.setText(f"<span style='color:#e66'>{esc(e)}</span>")
            self.as_open.hide()
        self._async(lambda: self.api.post("/api/skills/script-summary", {"file": r.get("path")}), ok, fail)

    @staticmethod
    def summary_info(s, name, focus):
        acts = s.get("acts") or {}
        parts = [name + (" (kịch bản mới nhất)" if focus and name.lower() != focus.lower() else ""),
                 f"Phiên bản v{s.get('version')}" if s.get("version") not in (None, "") else "",
                 f"mục tiêu {acts['target']} giây" if acts.get("target") else "",
                 f"Cập nhật {fmt_time(s.get('updated'))}" if s.get("updated") else ""]
        return " · ".join(p for p in parts if p)

    def _render_scenes(self, s, limit=12):
        self._clear(self.as_rows)
        if not s:
            for p in self.as_pills:
                p.set("")
            self.as_state.set("")
            return
        scenes = s.get("scenes") or []
        acts = s.get("acts") or {}
        total = acts.get("seconds") if acts.get("seconds") is not None else sum(float(x.get("duration") or 0) for x in scenes)
        self.as_pills[0].set(f"{len(scenes)} cảnh")
        self.as_pills[1].set(f"{float(total or 0):,.0f} giây".replace(",", "."))
        self.as_pills[2].set(f"{len(acts.get('rows') or [])} hồi")
        self.as_state.set(*{"Approved": ("Đã duyệt", "ok"), "Reviewing": ("Đang chờ duyệt", "warn")}.get(s.get("state"), ("Chưa mở duyệt", "muted")))
        self.as_body.setVisible(bool(s.get("reply")))
        if s.get("reply"):
            self.as_body.setText(f"<b>Agent trả lời:</b> {esc(s['reply'])}")
        for i, x in enumerate(scenes[:limit]):
            self.as_rows.addWidget(self._scene_row(i, x))
        if len(scenes) > limit:
            more = button(f"Xem cả {len(scenes)} cảnh trong Duyệt kịch bản", icon="chevron-right", slot=self.open_review)
            more.setObjectName("ghost")
            self.as_rows.addWidget(more)

    @staticmethod
    def _scene_row(i, x):
        fr = QFrame()
        fr.setObjectName("sceneRow")
        h = QHBoxLayout(fr)
        h.setContentsMargins(14, 8, 14, 8)
        h.setSpacing(14)
        no = label(f"{int(x['scene']):02d}" if str(x.get("scene") or "").isdigit() else str(x.get("scene") or i + 1), "sceneNo", wrap=False)
        no.setFixedWidth(36)
        h.addWidget(no)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label(x.get("title") or f"Cảnh {x.get('scene') or i + 1}", "h3", wrap=False))
        text = str(x.get("text") or "").replace("\n", " ")
        act = f"Hồi {x.get('act')}" if x.get("act") not in (None, "") else ""
        sub = label(" · ".join(p for p in (act, text[:140] + ("…" if len(text) > 140 else "")) if p), "small", wrap=False)
        sub.setToolTip(text)
        col.addWidget(sub)
        h.addLayout(col, 1)
        dur = x.get("duration")
        if dur not in (None, ""):
            try:
                d = f"{float(dur):g}s"
            except (TypeError, ValueError):
                d = f"{dur}"
            h.addWidget(Pill(d, "muted"))
        return fr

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
        """Mở bước 04 Kiểm duyệt của không gian Viết kịch bản (không còn nhảy sang AI Skill Center)."""
        file = file or self.as_file
        opener = getattr(self.window, "open_script_review", None)
        if file and opener:
            opener(file)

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
        for w in (self.wf_select, self.wf_new, self.wf_panel, self.engine_pill):
            w.setVisible(owner)
        if not owner:
            self.wf["slug"] = "wildlife"
            self.nr_panel.hide()
            self._outline_mode()
            return
        if not any(w.get("slug") == self.wf["slug"] for w in self.wf["list"]):
            self.wf["slug"] = "wildlife"
        self.wf_select.set_options([(w.get("slug"), w.get("name") or w.get("slug")) for w in self.wf["list"]], self.wf["slug"])
        for w in self.wf["list"]:
            b = self.wf_select.buttons.get(w.get("slug"))
            if b is not None:
                b.setToolTip(WF_UI.get(w.get("slug"), {}).get("intro") or w.get("description") or "")
        self.render_workflow()
        self.nr_panel.setVisible(self.wf["slug"] == NR_SLUG and "narration" in self.window.pages)
        self._outline_mode()

    def _outline_mode(self):
        """Kịch bản theo sườn: hiện khung chọn sườn, ẩn «Gửi video» (workflow này không dùng video)."""
        on = self.wf["owner"] and self.wf["slug"] == OUTLINE_SLUG
        self.ol_panel.setVisible(on and not self.embedded)
        if self.embedded:   # Kịch bản theo sườn chỉ có một workflow: không cần dải chọn workflow
            self.wf_row.setVisible(not on)
            self.bar.setVisible(not on)
        self.send_btn.setVisible(not on)
        self.run_claude.setText("Viết kịch bản bằng Claude Code" if on else "Chạy bằng Claude Code")
        self.run_codex.setText("Viết kịch bản bằng Codex" if on else "Chạy bằng Codex")
        self.run_gemini.setText("Viết kịch bản bằng Gemini CLI" if on else "Chạy bằng Gemini CLI")
        if on:
            self.load_outlines()
        self.render_agents()  # các bước ở thẻ «Dự án đang xử lý» theo đúng workflow đang chọn

    def select_workflow(self, slug):
        if not slug or slug == self.wf["slug"]:
            return
        self.wf["slug"] = slug
        self.script_key = ("", 0)
        prefs.set("hq-workflow", slug)
        self.wf["status"] = None
        self.render_workflow()
        self.poll_agents()
        self.nr_panel.setVisible(slug == NR_SLUG and "narration" in self.window.pages)
        self._outline_mode()

    def render_workflow(self):
        w = self.current_wf()
        if not w:
            return
        limited = self.wf["limited"]
        eng = self.wf["engines"]
        self.wf_engines.setText(
            f"Claude Code: {'có' if eng.get('claude') else 'chưa cài'} · "
            f"Codex: {'có' if eng.get('codex') else 'chưa cài'} · "
            f"Gemini CLI: {'có' if eng.get('gemini') else 'chưa cài'}"
        )
        self.engine_pill.set(*(
            ("Claude Code · Đã cài", "ok") if eng.get("claude")
            else ("Codex · Đã cài", "ok") if eng.get("codex")
            else ("Gemini CLI · Đã cài", "ok") if eng.get("gemini")
            else ("Chưa cài Claude / Codex / Gemini CLI", "warn")
        ))
        self.run_claude.setEnabled(bool(eng.get("claude")))
        self.run_codex.setEnabled(bool(eng.get("codex")))
        self.run_gemini.setEnabled(bool(eng.get("gemini")))
        if self.embedded:   # chỉ hiện nút của engine đã cài (không còn 3 nút lặp, nút xám)
            for key, btn in (("claude", self.run_claude), ("codex", self.run_codex), ("gemini", self.run_gemini)):
                btn.setVisible(bool(eng.get(key)))
        self.wf_new.setVisible(not limited and not self.embedded)
        if self.embedded:   # Kịch bản theo sườn chạy từ bước 01 (có chủ đề); ở đây chỉ theo dõi, không có nút chạy lặp
            outline = self.wf["slug"] == OUTLINE_SLUG
            self.run_row.setVisible(not outline)
            self.wf_bar.hide()
            self.wf_stop.hide()
        self.wf_panel.show()
        self.render_wf_status()

    def wf_summary(self, st):
        """Một dòng trạng thái + một dòng «đang làm gì» bằng chữ dễ hiểu (không cần đọc nhật ký)."""
        info = getattr(self, "step_info", None) or {}
        running = bool(st.get("running"))
        progress = st.get("progress") if isinstance(st.get("progress"), dict) else {}
        pct = info.get("pct") or 0
        try:
            pct = max(pct, int(float(progress.get("percent") or 0)))
        except (TypeError, ValueError):
            pass
        elapsed = time.time() - float(st.get("started") or time.time()) if running else 0
        if running:
            state = ("<span style='color:#a78bfa'>● Đang chạy</span>")
            step = (f" · Bước {info['index']}/{info['total']}: <b>{esc(info['name'])}</b>" if info.get("index") and info.get("name")
                    else " · Agent đang đọc hướng dẫn và chuẩn bị")
            head = f"{state}{step} · {pct}% · đã chạy {duration_text(elapsed)}"
        elif st.get("engine"):
            ok = st.get("code") == 0
            state = "<span style='color:#34d399'>✓ Đã xong</span>" if ok else "<span style='color:#f87171'>✕ Dừng vì lỗi</span>"
            head = state + (" · 100%" if ok else f" · dừng ở {pct}% (mã {st.get('code')}) — xem dòng ✕ trong nhật ký bên dưới")
        else:
            head = "○ Chưa chạy"
        doing = clean_line(progress.get("note") or info.get("note") or "")
        item = clean_line(progress.get("item") or info.get("item") or "")
        label_text = clean_line(st.get("label") or "")
        parts = [f"Việc: {label_text or item}" if (label_text or item) else "",
                 f"Đang làm: {doing}" if doing and running else ""]
        last = next((ln.strip() for ln in reversed((st.get("log") or "").splitlines())
                     if ln.strip().startswith(("💬", "•", "✕", "✓", "▶"))), "")
        if running and last:
            parts.append(f"Vừa rồi: {last[:160]}")
        return head, pct if running or not st.get("engine") or st.get("code") != 0 else 100, " · ".join(p for p in parts if p)

    def progress_line(self):
        """(chữ, %, đang chạy?) cho đầu không gian Viết kịch bản: đang ở phần nào của quy trình và đã chạy bao nhiêu %."""
        st = self.wf["status"] or {}
        if not st.get("engine"):
            return "", 0, False
        _head, pct, _doing = self.wf_summary(st)
        if st.get("running"):
            info = getattr(self, "step_info", None) or {}
            part = (f"Bước {info['index']}/{info['total']}: {info['name']}" if info.get("index") and info.get("name")
                    else "Agent đang đọc sườn và chuẩn bị")
            return f"{part} · {pct}%", pct, True
        if st.get("code") == 0:
            return "Viết xong · 100%", 100, False
        return f"Dừng ở {pct}% — xem nhật ký bên dưới", pct, False

    def render_wf_status(self):
        st = self.wf["status"] or {}
        head, pct, doing = self.wf_summary(st)
        self.wf_state.setText(head)
        self.wf_bar.setValue(pct)
        self.wf_bar.setVisible(bool(st.get("engine")) and not self.embedded)
        self.wf_doing.setText(doing)
        self.wf_doing.setVisible(bool(doing))
        self.wf_stop.setVisible(bool(st.get("running")) and not self.embedded)
        self.run_pill.set(*(("Đang chạy", "accent") if st.get("running") else
                            ("Thành công", "ok") if st.get("engine") and st.get("code") == 0 else
                            ("Đã dừng", "danger") if st.get("engine") else ("Chưa chạy", "muted")))
        eng = {"claude": "Claude Code", "gemini": "Gemini CLI"}.get(st.get("engine"), "Codex")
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
        slug, asked = self.wf["slug"], self.wf["status"]

        def ok(r):
            if slug != self.wf["slug"] or self.wf["status"] is not asked:
                return  # đã đổi workflow hoặc vừa bấm Chạy / Dừng: câu trả lời này là của trạng thái cũ
            was = (asked or {}).get("running")
            self.wf["status"] = r.get("status") or {}
            self._store_wf(r.get("workflow"))
            if was and not self.wf["status"].get("running"):
                code = self.wf["status"].get("code")
                self.toast("Workflow đã chạy xong." if code == 0 else f"Workflow dừng (mã {code}). Xem nhật ký.", code != 0)
                self.render_workflow()
                self.run_finished.emit(int(code) if isinstance(code, int) else -1)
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

    def wf_run(self, engine, mode):
        if mode == "run" and self.wf["slug"] == OUTLINE_SLUG:
            return self.outline_run(engine)

        def done(r):
            self.wf["status"] = r.get("status") or {}
            self.render_wf_status()
            self.toast("Đã bắt đầu chạy workflow. Theo dõi thanh tiến độ và nhật ký.")
        self.wf_call("/api/workflows/run", {"engine": engine, "mode": mode}, done)

    # ------------------------------------------------------------------ kịch bản theo sườn
    def load_outlines(self):
        def ok(r):
            self.outlines = r.get("outlines") or []
            keep = self.ol_pick.currentData() or prefs.get("hq-outline", "")
            self.ol_pick.blockSignals(True)
            self.ol_pick.clear()
            for o in self.outlines:
                acts = f" · {o.get('acts')} hồi" if o.get("acts") else ""
                self.ol_pick.addItem(f"{o.get('name') or o.get('slug')}{acts}" + (f" · {o['genre']}" if o.get("genre") else ""),
                                     o.get("slug"))
            self.ol_pick.setCurrentIndex(max(0, self.ol_pick.findData(keep)))
            self.ol_pick.blockSignals(False)
            self._outline_picked()
        self._async(lambda: self.api.post("/api/workflows/outlines", {}), ok, lambda e: self.ol_info.setText(str(e)))

    def _outline_picked(self, *_):
        has = bool(self.outlines)
        for w in (self.ol_pick, self.ol_topic, self.ol_chars, self.ol_seconds, self.ol_claude, self.ol_codex, self.ol_gemini):
            w.setEnabled(has)
        eng = self.wf["engines"]
        self.ol_claude.setEnabled(has and bool(eng.get("claude")))
        self.ol_codex.setEnabled(has and bool(eng.get("codex")))
        self.ol_gemini.setEnabled(has and bool(eng.get("gemini")))
        if not has:
            self.ol_info.setText("Thư viện chưa có sườn nào. Bấm «Mở thư viện sườn» (bước 01 Sườn kịch bản) để học sườn "
                                 "từ một câu chuyện / video rồi lưu vào thư viện.")
            return
        o = next((x for x in self.outlines if x.get("slug") == self.ol_pick.currentData()), {})
        prefs.set("hq-outline", o.get("slug") or "")
        bits = [f"{o.get('acts')} hồi" if o.get("acts") else "", o.get("genre") or "",
                f"học từ «{o['source']}»" if o.get("source") else "", f"bản v{o.get('version')}" if o.get("version") else ""]
        self.ol_info.setText(" · ".join(b for b in bits if b))

    def open_outline_library(self):
        opener = getattr(self.window, "open_script_step", None)
        if opener:
            opener("outline")

    def outline_run(self, engine):
        slug = self.ol_pick.currentData()
        topic = self.ol_topic.toPlainText().strip()
        if not slug:
            return self.toast("Chọn một sườn trong thư viện trước.", True)
        if not topic:
            self.ol_topic.setFocus()
            return self.toast("Nhập chủ đề / ý tưởng câu chuyện mới.", True)
        self.start_outline(engine, slug, topic, self.ol_chars.text().strip(), self.ol_seconds.value())

    def start_outline(self, engine, slug, topic, characters="", seconds=120, started=None, failed=None):
        """Giao Agent viết kịch bản (+ prompt) theo sườn; chạy xong backend tự kiểm theo sườn và mở bản chờ duyệt."""
        if self.wf["slug"] != OUTLINE_SLUG:
            self.select_workflow(OUTLINE_SLUG)

        def done(r):
            self.wf["status"] = r.get("status") or {}
            self.render_wf_status()
            if started:
                started(r)
            else:
                self.toast(f"Đã bắt đầu viết kịch bản «{r.get('project')}». Theo dõi tiến độ ở khung Chạy & nhật ký.")
        self.wf_call("/api/workflows/outline-run", {"engine": engine, "outline": slug, "topic": str(topic)[:2000],
                                                    "characters": str(characters)[:2000], "duration": seconds}, done, failed)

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


