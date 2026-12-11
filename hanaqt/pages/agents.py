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
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLineEdit,
                               QPlainTextEdit, QProgressBar, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..api import run_async
from ..base import Page, scroll_page
from ..settings_store import prefs
from ..widgets import Pill, Segmented, Stepper, button, card, confirm, label, note, page_header, row, section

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
        self.send_btn = button("Gửi video", primary=True, slot=self.send_video, icon="upload")
        self.header = page_header("Agent workspace", "Không gian Agent",
                                  "Điều phối Claude Code / Codex từ video nguồn đến kịch bản và Studio.",
                                  [self.send_btn, button("Thư mục chung", icon="folder",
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
        lay.addWidget(row(self.wf_select, self.wf_new, None, self.engine_pill, stretch_end=False))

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

        # ---- yêu cầu thay đổi (máy được quyền workflow) ----
        self.wf_target = QComboBox()
        self.wf_target.setToolTip("Kỹ năng cần sửa")
        self.wf_target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.wf_target.setMinimumContentsLength(14)
        self.req_panel, rl = section("Yêu cầu thay đổi", self.wf_target)
        self.wf_title = self.req_panel.title
        rl.addWidget(label("Gửi yêu cầu cho Agent", "fieldLabel", wrap=False))
        self.wf_request = QPlainTextEdit()
        self.wf_request.setPlaceholderText("Ví dụ: Tăng nhịp dựng ở đoạn săn đuổi, giữ đồng nhất nhân vật qua từng cảnh.")
        self.wf_request.setFixedHeight(44)
        self.wf_request.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        send_req = button("Gửi yêu cầu", primary=True, slot=self.add_request, icon="sparkles")
        send_req.setFixedHeight(36)
        req_row = row(self.wf_request, send_req, stretch_end=False)
        req_row.layout().setAlignment(send_req, Qt.AlignTop)
        rl.addWidget(req_row)
        self.wf_requests = label("", "small")
        self.wf_requests.setTextFormat(Qt.RichText)
        self.clear_req_btn = button("Xóa hết yêu cầu", slot=self.clear_requests, icon="trash")
        self.clear_req_btn.setObjectName("ghost")
        req_info = row(self.wf_requests, self.clear_req_btn, stretch_end=False)
        req_info.layout().setStretchFactor(self.wf_requests, 1)
        req_info.layout().setAlignment(self.clear_req_btn, Qt.AlignTop)
        rl.addWidget(req_info)
        lay.addWidget(self.req_panel)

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
        self.wf_apply = button("Chỉ áp dụng yêu cầu", icon="pen",
                               slot=lambda: self.wf_run("claude" if self.wf["engines"].get("claude") else ("codex" if self.wf["engines"].get("codex") else "gemini"), "apply"),
                               tip="AI chỉ sửa kỹ năng theo yêu cầu, không chạy workflow")
        wl.addWidget(row(self.run_claude, self.run_codex, self.run_gemini, self.wf_apply,
                         button("Chép lệnh cho Claude desktop", icon="copy", slot=self.wf_copy), None, self.wf_engines,
                         stretch_end=False))
        self.wf_run_info = label("", "small")
        wl.addWidget(self.wf_run_info)
        self.wf_panel.hide()
        self.req_panel.hide()
        lay.addWidget(self.wf_panel)

        # ---- tóm tắt kịch bản ----
        self.as_open = button("Mở Duyệt kịch bản", primary=True, slot=self.open_review, icon="file")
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
        lay.addWidget(sc)

        # ---- thoại phim: trang riêng ----
        self.nr_panel = note("Bài thoại, giọng đọc và ghép video của workflow Thoại phim nằm ở trang Thoại phim.", "accent", "film")
        go = button("Mở trang Thoại phim", icon="chevron-right", slot=lambda: self.window.show_page("narration"))
        go.setObjectName("small")
        self.nr_panel.layout().addWidget(go)
        self.nr_panel.hide()
        lay.insertWidget(lay.count(), self.nr_panel)

        # ---- Tờ ảnh → Prompt theo Ma trận (3 ảnh = 1 prompt) ----
        self.sm_paths = []
        self.sm_state = None
        self._sm_polling = False
        lay.addWidget(self._build_sheet_matrix())

        # ---- Claude / Codex ----
        lay.addWidget(self._build_claude())
        lay.addStretch(1)

        self.board_timer = QTimer(self, interval=3000, timeout=self.poll_agents)
        self.sm_timer = QTimer(self, interval=1800, timeout=self.sm_poll)
        # Bản web chạy pollClaude mọi lúc (kể cả khi đang ở trang khác) để tự đưa kết quả vào Studio.
        self.claude_timer = QTimer(self, interval=6000, timeout=self.poll_claude)
        self.claude_timer.start()
        QTimer.singleShot(1500, self.poll_claude)

    # ------------------------------------------------------------------ dựng giao diện
    def _build_sheet_matrix(self):
        frame, l = card()
        l.addWidget(label("Tờ ảnh → Prompt tạo video (Ma trận 3 ảnh)", "h2"))
        l.addWidget(label(
            "Đọc tờ ảnh theo đúng ma trận từ trái sang phải, từ trên xuống dưới: cứ 3 ảnh liên tiếp "
            "(Hàng 1: Ô 1–3 → Prompt 1, Ô 4–6 → Prompt 2; Hàng 2: Ô 1–3 → Prompt 3...) tự động tạo đủ toàn bộ prompt video.",
            "muted",
        ))
        self.sm_path_info = label("Chưa chọn tờ ảnh nào (hỗ trợ sheets/s01.jpg, thư mục _pack hoặc ảnh lưới bất kỳ).", "muted")
        l.addWidget(self.sm_path_info)
        l.addWidget(row(
            button("Chọn tờ ảnh (.jpg/.png)", primary=True, icon="image", slot=self.sm_pick_files),
            button("Chọn thư mục tờ ảnh / _pack", icon="folder", slot=self.sm_pick_folder),
            button("Quét ma trận", icon="refresh", slot=self.sm_inspect),
        ))

        self.sm_cols = QSpinBox()
        self.sm_cols.setRange(1, 24)
        self.sm_cols.setValue(6)
        self.sm_cols.setPrefix("Cột: ")
        self.sm_rows = QSpinBox()
        self.sm_rows.setRange(0, 60)
        self.sm_rows.setValue(0)
        self.sm_rows.setSpecialValueText("Hàng: Tự động")
        self.sm_rows.setPrefix("Hàng: ")
        self.sm_per = QSpinBox()
        self.sm_per.setRange(1, 12)
        self.sm_per.setValue(3)
        self.sm_per.setPrefix("Ảnh/Prompt: ")
        self.sm_provider = QComboBox()
        for pid, text in (
            ("auto", "AI: Tự động (Vision / CLI)"),
            ("gemini", "Gemini API (Vision)"),
            ("openai", "OpenAI API (Vision)"),
            ("claude", "Claude API (Vision)"),
            ("local_vision", "Local Vision (Ollama)"),
            ("gemini_cli", "Gemini CLI"),
            ("cli", "Claude Code / Codex CLI"),
        ):
            self.sm_provider.addItem(text, pid)
        l.addWidget(row(self.sm_cols, self.sm_rows, self.sm_per, self.sm_provider))

        self.sm_style = QLineEdit()
        self.sm_style.setPlaceholderText("Ghi chú phong cách (tùy chọn): vd BBC wildlife realistic, natural daylight, fast action")
        self.sm_attach_ref = QCheckBox("Tự lấy khung ảnh nét nhất từ tờ ảnh làm ảnh tham chiếu")
        self.sm_attach_ref.setChecked(True)
        l.addWidget(row(self.sm_style, self.sm_attach_ref))

        self.sm_summary = label("Sẵn sàng quét ma trận tờ ảnh (kết quả tự lưu vào output/ trạng thái Chưa duyệt → Duyệt kịch bản).", "muted")
        l.addWidget(self.sm_summary)
        self.sm_bar = QProgressBar()
        self.sm_bar.setRange(0, 100)
        self.sm_bar.setValue(0)
        self.sm_bar.setTextVisible(True)
        l.addWidget(self.sm_bar)

        self.sm_run_btn = button("Tạo hết prompt từ tờ ảnh", primary=True, icon="sparkles", slot=self.sm_generate)
        self.sm_stop_btn = button("Dừng", slot=self.sm_stop)
        self.sm_stop_btn.setEnabled(False)
        self.sm_review_btn = button("Mở trang Duyệt kịch bản", icon="file", slot=self.sm_open_review)
        self.sm_copy_btn = button("Chép tất cả prompt", icon="copy", slot=self.sm_copy_all)
        self.sm_enqueue_btn = button("Đưa vào Hàng đợi Studio", icon="play", slot=self.sm_enqueue)
        l.addWidget(row(self.sm_run_btn, self.sm_stop_btn, self.sm_review_btn, self.sm_copy_btn, self.sm_enqueue_btn))

        self.sm_table = QTableWidget(0, 4)
        self.sm_table.setHorizontalHeaderLabels(["#", "Vị trí ma trận", "Trạng thái", "Prompt tạo video (nhấp đúp để sửa)"])
        self.sm_table.setMinimumHeight(210)
        self.sm_table.verticalHeader().setVisible(False)
        hdr = self.sm_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.Stretch)
        l.addWidget(self.sm_table)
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
        self.sm_poll()
        self.board_timer.start()

    def on_hide(self):
        super().on_hide()
        self.board_timer.stop()
        self.sm_timer.stop()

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
        if self.claude_busy or not self.api.ready or getattr(self, "_polling_claude", False):
            return
        self._polling_claude = True

        def ok(r):
            self._polling_claude = False
            self.claude = r
            self.render_claude()
            self.show_notice(r.get("notices") or [])
            if r.get("auto"):
                now = time.time()
                for item in r.get("results") or []:
                    if (not item.get("imported") and not item.get("folder_imported") and not item.get("error")
                            and not item.get("review_pending") and not self.blocked(item) and now - float(item.get("updated") or 0) > 40):
                        self.claude_import(item["path"], item.get("signature"), auto=True)

        def fail(_e):
            self._polling_claude = False
        self._async(lambda: self.api.post("/api/claude/status", {}), ok, fail)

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
        self.claude_busy = True
        btn = btn or self.send_btn
        old_text = btn.text()
        btn.setEnabled(False)
        btn.setText("  Đang chép video…")
        owner = self.wf["owner"]
        slug = workflow if isinstance(workflow, str) and workflow else (self.wf["slug"] if owner else "wildlife")
        body = {"workflow": slug, "multi": bool(owner and slug == "universal")}

        def finish():
            self.claude_busy = False
            btn.setEnabled(True)
            btn.setText(old_text)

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
            prompt_images = r.get("images") or []
            batch = str(uuid.uuid4()) if again else r.get("batch")
            opts = dict(options, duration=0, folder=r.get("name"))
            # Tránh lỗi do ảnh cố định / nick Muse cũ trong cấu hình giao diện đã bị xóa khỏi thư viện.
            state = self.window.state or {}
            valid_accounts = {a.get("id") for a in (state.get("accounts") or []) if a.get("id")}
            if opts.get("account_id") and valid_accounts and opts["account_id"] not in valid_accounts:
                opts["account_id"] = None
            scene_ids, chars, note = None, 0, ""
            # Mọi kết quả đều thành dự án có Scene ID (Reference Studio cần cả cảnh không có nhân vật).
            try:
                c = self.api.post("/api/claude/characters", {"path": path})
                scene_ids, chars = c.get("scene_ids"), c.get("characters") or 0
                imported = ((c.get("images") or {}).get("imported")) or []
                if imported:
                    note = f" Workflow đã tạo ảnh tham chiếu cho {len(imported)} nhân vật ({', '.join(imported)})."
            except Exception as error:  # noqa: BLE001 - giống bản web: báo lỗi rồi vẫn đưa prompt vào
                note = f" Chưa tạo được dự án cảnh / nhân vật: {error}"

            def enqueue_all(use_batch, use_opts):
                for start in range(0, len(prompts), 200):
                    group = prompts[start:start + 200]
                    group_images = [list(prompt_images[start + i]) if start + i < len(prompt_images) and isinstance(prompt_images[start + i], list) else []
                                    for i in range(len(group))]
                    self.api.post("/api/jobs", {"prompts": group, "cost": cost, "mode": "text", "batch": use_batch, "append": start,
                                                "more": start + 200 < len(prompts), "images": group_images,
                                                "sources": ["claude:" + str(r.get("name")) for _ in group],
                                                "scene_ids": [(scene_ids[start + i] if scene_ids and start + i < len(scene_ids) else None)
                                                              for i in range(len(group))],
                                                "options": use_opts})

            try:
                enqueue_all(batch, opts)
            except Exception as error:
                msg = str(error)
                if "Mã yêu cầu đã được dùng" in msg:
                    enqueue_all(str(uuid.uuid4()), opts)
                elif "Ảnh nhân vật cố định không còn" in msg or "Nick Muse đã chọn không còn" in msg:
                    clean_opts = dict(opts, characters=[], account_id=None)
                    enqueue_all(str(uuid.uuid4()), clean_opts)
                else:
                    raise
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
        if not self.visible_now or not self.api.ready or getattr(self, "_polling_agents", False):
            return
        self._polling_agents = True

        def ok(r):
            self._polling_agents = False
            self.board = r.get("board") or []
            self.render_agents()

        def fail(_e):
            self._polling_agents = False
        self._async(lambda: self.api.post("/api/claude/board", {"workflow": self.wf["slug"]}), ok, fail)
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
        if not self.visible_now or self.script_busy:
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
        for w in (self.wf_select, self.wf_new, self.wf_panel, self.req_panel, self.engine_pill):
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
        self.ol_panel.setVisible(on)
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
        self.wf_title.setText(f"Yêu cầu thay đổi · {w.get('name')}")
        skills = w.get("skills") or []
        names = [k.get("name") for k in skills]
        target = self.wf_target.currentData()
        self.wf_target.clear()
        self.wf_target.addItem("Kỹ năng nào cũng được (AI tự tìm)", "")
        for n in names:
            self.wf_target.addItem(n, n)
        self.wf_target.setCurrentIndex(max(0, self.wf_target.findData(target)))
        reqs = w.get("requests") or []
        self.clear_req_btn.setVisible(bool(reqs))
        if reqs:
            self.wf_requests.setText(f"<b>{len(reqs)} yêu cầu chờ xử lý</b>" + "".join(f"<p>{self._req_html(r)}</p>" for r in reqs))
        else:
            self.wf_requests.setText("Chưa có yêu cầu nào. Lần chạy tới, AI sẽ sửa kỹ năng theo các yêu cầu ở đây trước rồi mới chạy.")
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
        self.wf_apply.setEnabled(bool(eng.get("claude") or eng.get("codex") or eng.get("gemini")))
        self.wf_new.setVisible(not limited)
        # máy khách cũng có Yêu cầu thay đổi + Chạy & nhật ký cho mọi workflow được phép (kể cả Động vật hoang dã)
        self.wf_panel.show()
        self.req_panel.show()
        self.render_wf_status()

    @staticmethod
    def _req_html(text):
        lines = esc(text).split("\n")
        return "<br>".join(f"<b>{line[3:]}</b>" if line.startswith("## ") else line for line in lines)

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

    def render_wf_status(self):
        st = self.wf["status"] or {}
        head, pct, doing = self.wf_summary(st)
        self.wf_state.setText(head)
        self.wf_bar.setValue(pct)
        self.wf_bar.setVisible(bool(st.get("engine")))
        self.wf_doing.setText(doing)
        self.wf_doing.setVisible(bool(doing))
        self.wf_stop.setVisible(bool(st.get("running")))
        self.run_pill.set(*(("Đang chạy", "accent") if st.get("running") else
                            ("Thành công", "ok") if st.get("engine") and st.get("code") == 0 else
                            ("Đã dừng", "danger") if st.get("engine") else ("Chưa chạy", "muted")))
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
        pending = self.wf_request.toPlainText().strip()
        if pending:  # yêu cầu gõ trong ô mà chưa bấm «Gửi yêu cầu»: gửi trước rồi mới chạy (không để AI chạy mà không có yêu cầu)
            def sent(r):
                w = self.current_wf()
                if w is not None and "requests" in r:
                    w["requests"] = r["requests"]
                self.wf_request.clear()
                self.render_workflow()
                self.wf_run(engine, mode)
            return self.wf_call("/api/workflows/request",
                                {"text": pending[:6000], "target": self.wf_target.currentData() or ""}, sent)
        if mode == "run" and self.wf["slug"] == OUTLINE_SLUG:
            return self.outline_run(engine)

        def done(r):
            self.wf["status"] = r.get("status") or {}
            self.render_wf_status()
            self.toast("Đang để AI sửa kỹ năng theo yêu cầu…" if mode == "apply" else
                       "Đã bắt đầu chạy workflow. Theo dõi thanh tiến độ và nhật ký.")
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
            self.ol_info.setText("Thư viện chưa có sườn nào. Bấm «Mở thư viện sườn» (AI Skill Center › Sườn kịch bản) để học sườn "
                                 "từ một câu chuyện / video rồi lưu vào thư viện.")
            return
        o = next((x for x in self.outlines if x.get("slug") == self.ol_pick.currentData()), {})
        prefs.set("hq-outline", o.get("slug") or "")
        bits = [f"{o.get('acts')} hồi" if o.get("acts") else "", o.get("genre") or "",
                f"học từ «{o['source']}»" if o.get("source") else "", f"bản v{o.get('version')}" if o.get("version") else ""]
        self.ol_info.setText(" · ".join(b for b in bits if b))

    def open_outline_library(self):
        skills = self.window.pages.get("skills")
        self.window.show_page("skills")
        if skills is not None and hasattr(skills, "_tab_clicked"):
            skills._tab_clicked("outlines")

    def outline_run(self, engine):
        slug = self.ol_pick.currentData()
        topic = self.ol_topic.toPlainText().strip()
        if not slug:
            return self.toast("Chọn một sườn trong thư viện trước.", True)
        if not topic:
            self.ol_topic.setFocus()
            return self.toast("Nhập chủ đề / ý tưởng câu chuyện mới.", True)

        def done(r):
            self.wf["status"] = r.get("status") or {}
            self.render_wf_status()
            self.toast(f"Đã bắt đầu viết kịch bản «{r.get('project')}». Theo dõi tiến độ ở khung Chạy & nhật ký.")
        self.wf_call("/api/workflows/outline-run", {"engine": engine, "outline": slug, "topic": topic[:2000],
                                                    "characters": self.ol_chars.text().strip()[:2000],
                                                    "duration": self.ol_seconds.value()}, done)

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

    # ------------------------------------------------------------------ Tờ ảnh → Prompt (Ma trận 3 ảnh)
    def sm_pick_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Chọn tờ ảnh (Contact Sheet)",
            "",
            "Ảnh tờ ảnh (*.jpg *.jpeg *.png *.webp *.bmp);;Tất cả (*.*)",
        )
        if not files:
            return
        self.sm_paths = list(files)
        self.sm_path_info.setText(f"Đã chọn {len(self.sm_paths)} tờ ảnh: " + ", ".join(p.split("/")[-1].split("\\")[-1] for p in self.sm_paths[:4])
                                  + ("…" if len(self.sm_paths) > 4 else ""))
        self.sm_inspect()

    def sm_pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa tờ ảnh (sheets/ hoặc _pack)")
        if not folder:
            return
        self.sm_paths = [folder]
        self.sm_path_info.setText(f"Thư mục tờ ảnh: {folder}")
        self.sm_inspect()

    def sm_inspect(self):
        if not self.sm_paths:
            return self.toast("Hãy chọn tờ ảnh hoặc thư mục chứa tờ ảnh trước.", True)
        body = {
            "paths": self.sm_paths,
            "cols": self.sm_cols.value(),
            "rows": self.sm_rows.value(),
            "frames_per_prompt": self.sm_per.value(),
        }

        def ok(r):
            manifest = r.get("manifest") or {}
            self._sm_render_manifest(manifest)
            self.toast(f"Đã quét ma trận: {manifest.get('total_groups', 0)} cụm × {manifest.get('frames_per_prompt', 3)} ảnh = {manifest.get('total_groups', 0)} prompt.")

        self._async(lambda: self.api.post("/api/sheet-matrix/inspect", body), ok)

    def sm_generate(self):
        if not self.sm_paths:
            return self.toast("Hãy chọn tờ ảnh hoặc thư mục chứa tờ ảnh trước.", True)
        body = {
            "paths": self.sm_paths,
            "cols": self.sm_cols.value(),
            "rows": self.sm_rows.value(),
            "frames_per_prompt": self.sm_per.value(),
            "provider": self.sm_provider.currentData() or "auto",
            "style_hint": self.sm_style.text().strip(),
            "save_to_workspace": True,
        }

        def ok(r):
            st = r.get("state") or {}
            self._sm_render_state(st)
            if not self.sm_timer.isActive():
                self.sm_timer.start()
            self.toast(f"Đang tạo {st.get('total', 0)} prompt theo ma trận {self.sm_per.value()} ảnh/prompt…")

        self._async(lambda: self.api.post("/api/sheet-matrix/generate", body), ok)

    def sm_stop(self):
        self._async(lambda: self.api.post("/api/sheet-matrix/stop", {}), lambda r: self._sm_render_state(r.get("state") or {}))

    def sm_poll(self):
        if not self.api.ready or self._sm_polling:
            return
        self._sm_polling = True

        def ok(r):
            self._sm_polling = False
            self._sm_render_state(r or {})

        def fail(_e):
            self._sm_polling = False

        self._async(lambda: self.api.get("/api/sheet-matrix/status"), ok, fail)

    def _sm_render_manifest(self, manifest):
        sheets = manifest.get("sheets") or []
        groups = manifest.get("groups") or []
        per = manifest.get("frames_per_prompt") or 3
        parts = [f"{s.get('name')} ({s.get('cols')}×{s.get('rows')} → {s.get('groups')} cụm)" for s in sheets[:4]]
        self.sm_summary.setText(
            f"Đã nhận diện {len(sheets)} tờ ảnh [{', '.join(parts)}{'…' if len(sheets) > 4 else ''}] · "
            f"Ma trận {per} ảnh/prompt → {len(groups)} prompt tạo video."
        )
        self.sm_bar.setValue(0)
        self.sm_bar.setFormat(f"0/{len(groups)} prompt")
        self.sm_table.setRowCount(len(groups))
        for r_idx, g in enumerate(groups):
            it0 = QTableWidgetItem(str(g.get("index", r_idx + 1)))
            it0.setFlags(it0.flags() & ~Qt.ItemIsEditable)
            it1 = QTableWidgetItem(str(g.get("label") or ""))
            it1.setFlags(it1.flags() & ~Qt.ItemIsEditable)
            it2 = QTableWidgetItem("Chờ tạo")
            it2.setFlags(it2.flags() & ~Qt.ItemIsEditable)
            it3 = QTableWidgetItem("")
            it3.setData(Qt.UserRole, g.get("first_frame_path") or "")
            self.sm_table.setItem(r_idx, 0, it0)
            self.sm_table.setItem(r_idx, 1, it1)
            self.sm_table.setItem(r_idx, 2, it2)
            self.sm_table.setItem(r_idx, 3, it3)

    def _sm_render_state(self, st):
        self.sm_state = st
        status = str(st.get("status") or "idle")
        running = status in ("running", "stopping")
        self.sm_run_btn.setEnabled(not running)
        self.sm_stop_btn.setEnabled(running)
        if running:
            if not self.sm_timer.isActive():
                self.sm_timer.start()
        elif self.sm_timer.isActive():
            self.sm_timer.stop()

        results = st.get("results") or []
        total = int(st.get("total") or len(results))
        done = int(st.get("done") or 0)
        failed = int(st.get("failed") or 0)
        if total > 0:
            pct = int(round((done + failed) * 100 / total))
            self.sm_bar.setValue(min(100, pct))
            self.sm_bar.setFormat(f"{done}/{total} prompt xong" + (f" ({failed} lỗi)" if failed else ""))
        elif not results:
            return

        label_map = {
            "idle": "Sẵn sàng",
            "running": f"Đang tạo prompt {st.get('current_index', 0)}/{total} ({st.get('current_label', '')}) qua {st.get('active_provider', '')}…",
            "stopping": "Đang dừng…",
            "stopped": f"Đã dừng ({done}/{total} prompt).",
            "completed": f"Hoàn tất {done}/{total} prompt + ảnh tham chiếu! Đã lưu vào output/ (Chưa duyệt → Duyệt kịch bản): {st.get('output_json', '')}",
            "completed_with_errors": f"Xong {done}/{total} prompt, {failed} cụm lỗi. Đã lưu output/ (Chưa duyệt): {st.get('output_json', '')}",
            "failed": f"Lỗi: {st.get('error') or 'Không tạo được prompt.'}",
        }
        self.sm_summary.setText(label_map.get(status, status))

        if results:
            # Preserve user edits if user isn't currently generating
            if self.sm_table.rowCount() != len(results):
                self.sm_table.setRowCount(len(results))
            for r_idx, item in enumerate(results):
                it0 = QTableWidgetItem(str(item.get("index", r_idx + 1)))
                it0.setFlags(it0.flags() & ~Qt.ItemIsEditable)
                it1 = QTableWidgetItem(str(item.get("label") or ""))
                it1.setFlags(it1.flags() & ~Qt.ItemIsEditable)
                st_txt = {
                    "pending": "Chờ",
                    "running": "Đang viết…",
                    "done": "Xong",
                    "failed": f"Lỗi: {str(item.get('error') or '')[:40]}",
                }.get(item.get("status"), str(item.get("status") or ""))
                it2 = QTableWidgetItem(st_txt)
                it2.setFlags(it2.flags() & ~Qt.ItemIsEditable)
                existing_item = self.sm_table.item(r_idx, 3)
                existing_txt = existing_item.text() if existing_item is not None else ""
                prompt_val = str(item.get("prompt") or "")
                if prompt_val or not existing_txt:
                    it3 = QTableWidgetItem(prompt_val)
                    it3.setData(Qt.UserRole, item.get("first_frame_path") or "")
                    self.sm_table.setItem(r_idx, 3, it3)
                self.sm_table.setItem(r_idx, 0, it0)
                self.sm_table.setItem(r_idx, 1, it1)
                self.sm_table.setItem(r_idx, 2, it2)

    def _sm_collect_table_items(self):
        items = []
        for r_idx in range(self.sm_table.rowCount()):
            cell = self.sm_table.item(r_idx, 3)
            txt = (cell.text() if cell is not None else "").strip()
            if txt:
                items.append({
                    "prompt": txt,
                    "first_frame_path": str(cell.data(Qt.UserRole) or "") if cell is not None else "",
                })
        return items

    def sm_open_review(self):
        out_file = str((self.sm_state or {}).get("output_json") or "").strip()
        skills = self.window.pages.get("skills")
        self.window.show_page("skills")
        if skills is not None:
            if out_file and hasattr(skills, "ui"):
                skills.ui["review_file"] = out_file
            if hasattr(skills, "_tab_clicked"):
                skills._tab_clicked("review")

    def sm_copy_all(self):
        items = self._sm_collect_table_items()
        if not items:
            return self.toast("Chưa có prompt nào trong bảng để chép.", True)
        copy_text("\n".join(x["prompt"] for x in items))
        self.toast(f"Đã chép {len(items)} prompt vào clipboard.")

    def sm_enqueue(self):
        items = self._sm_collect_table_items()
        if not items:
            return self.toast("Chưa có prompt nào để đưa vào Hàng đợi Studio.", True)
        body = {"items": items, "attach_first_frame": self.sm_attach_ref.isChecked()}

        def ok(r):
            self.toast(f"Đã đưa {r.get('enqueued', 0)} prompt vào Hàng đợi Studio (chế độ {r.get('mode', 'text')})!")
            self.window.show_page("studio")

        self._async(lambda: self.api.post("/api/sheet-matrix/enqueue", body), ok)

