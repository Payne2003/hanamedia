"""Reference Studio: ảnh Master cho mỗi nhân vật, ảnh mở đầu cho từng cảnh (tạo qua Muse), tự gán vào prompt video.

Bốn tab: Tổng quan · Nhân vật · Ảnh từng cảnh · Gán vào Prompt. Mọi dữ liệu lấy từ /api/references/*; thao tác tốn lượt Muse
(tạo lại, thử lại tác vụ đã gửi) luôn hỏi xác nhận trước khi gửi.
"""
import html
import json
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QMenu, QMessageBox, QSizePolicy,
                               QSpinBox, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from ..api import run_async
from ..base import Page, scroll_page
from ..visuals import ImagePicker, SceneArt, load_pixmap
from ..widgets import (Pill, Segmented, StatCard, Switch, button, confirm, fill, label, note, page_header, row, section,
                       table)

TABS = [("studio", "Studio Tạo hình ảnh"), ("overview", "Tổng quan"), ("characters", "Nhân vật"), ("scenes", "Ảnh từng cảnh"), ("mapping", "Gán vào Prompt")]
SCENE_STATES = {"approved": ("Đã duyệt", "ok"), "stale": ("Ảnh cũ — cần tạo lại", "warn"), "generating": ("Đang tạo", "info"),
                "waiting": ("Chờ tạo", "muted"), "uncertain": ("Chưa rõ kết quả", "danger"), "error": ("Lỗi", "danger"),
                "candidate": ("Chờ duyệt", "accent"), "missing": ("Chưa có ảnh", "muted")}
TASK_STATES = {"waiting": ("Chờ", "muted"), "running": ("Đang tạo", "info"), "candidate": ("Chờ duyệt", "accent"),
               "approved": ("Đã duyệt", "ok"), "error": ("Lỗi", "danger"), "uncertain": ("Chưa rõ", "danger"),
               "stale": ("Đã cũ", "warn"), "cancelled": ("Đã hủy", "muted")}
ASPECTS = ["16:9", "9:16", "1:1", "4:3", "3:4"]
CARD_MIN = 250


def thumb_path(token):
    return f"/api/media/item/{token}/thumbnail"


class RefCard(QFrame):
    """Thẻ ảnh (Master hoặc ảnh cảnh): ảnh, tiêu đề, trạng thái, dòng phụ, các nút thao tác."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.token = None
        self.setObjectName("jobCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(0)
        self.art = SceneArt(150, radius=13)
        lay.addWidget(self.art)
        body = QVBoxLayout()
        body.setContentsMargins(12, 10, 12, 10)
        body.setSpacing(5)
        top = QHBoxLayout()
        self.title = label("", "h3", wrap=False)
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # tên dài không làm thẻ rộng ra
        self.pill = Pill("", "muted")
        top.addWidget(self.title, 1)
        top.addWidget(self.pill, 0, Qt.AlignVCenter)
        body.addLayout(top)
        self.qc = Pill("", "muted")
        body.addWidget(self.qc)
        self.sub = label("", "small")
        self.sub.setMaximumHeight(52)
        self.sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        body.addWidget(self.sub)
        body.addStretch(1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(6)
        body.addLayout(self.actions)
        lay.addLayout(body, 1)
        self.setMinimumHeight(290)
        self.setMinimumWidth(200)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def set_card(self, title, state, sub, token, caption="", actions=(), qc=("", "muted"), key=""):
        """key: dữ liệu mà các nút của thẻ đang giữ (mã ảnh, mô tả đầy đủ, báo cáo QC); đổi thì phải gắn lại nút."""
        sig = (key, title, tuple(state), sub, token, caption, tuple(qc), tuple((a[0], a[2]) for a in actions))
        if sig == getattr(self, "_sig", None) and not self.isHidden():
            self.retry_image()
            return  # không đổi gì: không dựng lại nút / ảnh (trang làm mới mỗi 3 giây)
        self._sig = sig
        text, kind = state
        self.qc.set(*qc)
        self.qc.setVisible(bool(qc[0]))
        self.title.setText(title)
        self.title.setToolTip(title)
        self.pill.set(text, kind)
        self.sub.setText(sub)
        self.sub.setToolTip(sub)
        if token:
            if token != self.token:
                self.art.set("status", status_icon="image", status_text="Đang tải ảnh…", caption=caption)
            else:
                self.art.caption = caption
            self.token = token
            self.load_image()
        else:
            self.token = None
            self.art.set("status", status_icon="image", status_text="Chưa có ảnh", caption=caption)
        while self.actions.count():
            item = self.actions.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        # Hai nút chính; phần còn lại vào menu ⋯ để thẻ không bị đẩy rộng ở màn hình nhỏ.
        for text, slot, primary in actions[:2]:
            self.actions.addWidget(button(text, primary=primary, slot=slot))
        self.actions.addStretch(1)
        if actions[2:]:
            more = QToolButton()
            more.setText("⋯")
            more.setObjectName("topIcon")
            more.setPopupMode(QToolButton.InstantPopup)
            menu = QMenu(more)
            for text, slot, _primary in actions[2:]:
                menu.addAction(text, slot)
            more.setMenu(menu)
            self.actions.addWidget(more)
        super().show()

    def load_image(self):
        load_pixmap(self.page.api, thumb_path(self.token),
                    lambda px, t=self.token: self.token == t and self.art.set_pixmap(px))

    def retry_image(self):
        """Lần tải trước lỗi (backend bận): thử lại, nếu không thẻ kẹt ở «Đang tải ảnh…». load_pixmap tự giãn cách 60 giây."""
        if self.token and self.art.mode != "image":
            self.load_image()


class CardGrid(QWidget):
    """Lưới thẻ tự đổi số cột theo bề rộng (≥ CARD_MIN mỗi thẻ)."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(12)
        self.cards = []
        self.cols = 0

    def set_items(self, items):
        """items: list dict(title, state, sub, token, caption, actions)."""
        while len(self.cards) < len(items):
            card = RefCard(self.page)
            # Gắn cha TRƯỚC khi show(): thẻ chưa có cha mà show() sẽ bật thành một cửa sổ trống riêng.
            card.setParent(self)
            card.hide()
            self.cards.append(card)
        for card, item in zip(self.cards, items):
            card.set_card(**item)
        for card in self.cards[len(items):]:
            card.hide()
        self.count = len(items)
        self.relayout(force=True)

    def retry_images(self):
        for card in self.cards[:getattr(self, "count", 0)]:
            card.retry_image()

    def relayout(self, force=False):
        cols = max(1, min(5, (self.width() + 12) // (CARD_MIN + 12)))
        if cols == self.cols and not force:
            return
        self.cols = cols
        for card in self.cards:
            self.grid.removeWidget(card)
        for i, card in enumerate(self.cards[:getattr(self, "count", 0)]):
            self.grid.addWidget(card, i // cols, i % cols)
        for c in range(5):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.relayout()


class ReferencesPage(Page):
    key = "references"
    title = "Tạo hình ảnh"

    def __init__(self, window):
        super().__init__(window)
        self.project_id = ""
        self.data = None
        self.projects = []
        self.auto = False
        self._loading = False
        self._data_sig = None
        lay = scroll_page(self)
        self.project_box = QComboBox()
        self.project_box.setMinimumWidth(180)
        self.project_box.setMaximumWidth(320)
        self.project_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.project_box.setMinimumContentsLength(16)
        self.project_box.activated.connect(lambda _i: self.choose(self.project_box.currentData()))
        self.reload_btn = button("Làm mới", icon="refresh", slot=self.reload_all,
                                 tip="Tải lại toàn bộ danh sách dự án và trạng thái tạo ảnh")
        self.delete_proj_btn = button("Xóa dự án", icon="trash", slot=self.delete_current_project,
                                      tip="Xóa dự án đang chọn khỏi Tạo hình ảnh")
        self.clear_proj_btn = button("Xóa hết", danger=True, icon="trash", slot=self.clear_all_projects,
                                     tip="Xóa toàn bộ dự án cũ")
        # Nút DỪNG chung: dừng tạo ảnh ở mọi dự án (cũng tự bật khi mở lại app để không tự chạy tốn lượt)
        self.stop_btn = button("Dừng tạo ảnh", danger=True, icon="pause", slot=lambda: self.act("stop-all"),
                               tip="Dừng tạo ảnh ở mọi dự án. Ảnh đã gửi Muse / Flow thì chờ xong, không gửi thêm.")
        self.resume_btn = button("Tiếp tục tạo ảnh", primary=True, icon="play", slot=lambda: self.act("resume-all"))
        self.resume_btn.hide()
        lay.addWidget(page_header("Image Generation Studio", "Tạo hình ảnh & Tham chiếu",
                                  "Studio tạo ảnh có Trợ lý Prompt AI, Character Consistency, Canvas xem ảnh và gửi thẳng sang Tạo video hàng loạt.",
                                  (self.project_box, self.reload_btn, self.delete_proj_btn, self.clear_proj_btn,
                                   self.stop_btn, self.resume_btn)))
        self.stopped_note = note("<b>Đã dừng tạo ảnh</b> ở mọi dự án (bấm Dừng, hoặc app vừa mở lại). Không có ảnh mới nào được "
                                 "gửi đi. Bấm <b>Tiếp tục tạo ảnh</b> để chạy tiếp đúng chỗ cũ.", "warn", "pause")
        self.stopped_note.hide()
        lay.addWidget(self.stopped_note)
        self.tabs = Segmented(TABS, "studio")
        self.tabs.changed.connect(self.show_tab)
        lay.addWidget(row(self.tabs))
        self.empty = note("Chưa có dự án: vẫn tạo ảnh lẻ được ở dưới. Gửi Image Prompt từ trang Viết kịch bản để có dự án.",
                          "accent", "film")
        lay.addWidget(self.empty)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.views = {}
        from .image_studio_tab import ImageStudioTab
        self.image_studio_tab = ImageStudioTab(self)
        self.views["studio"] = self.image_studio_tab
        self.stack.addWidget(self.image_studio_tab)
        for key, builder in (("overview", self._overview), ("characters", self._characters), ("scenes", self._scenes),
                             ("mapping", self._mapping)):
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(14)
            builder(v)
            v.addStretch(1)
            # Tab đang ẩn không được giữ bề rộng tối thiểu của cả trang (bảng dài ở tab khác làm trang tràn ngang).
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.views[key] = w
            self.stack.addWidget(w)
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.tick)
        self.stack.setVisible(False)

    # ---------- dựng giao diện ----------
    def _overview(self, v):
        self.k_scenes = StatCard("film", "Cảnh", "—")
        self.k_masters = StatCard("users", "Master đã duyệt", "—")
        self.k_refs = StatCard("image", "Ảnh cảnh đã duyệt", "—")
        self.k_prompts = StatCard("check", "Prompt sẵn sàng", "—")
        self.kpi_cards = [self.k_scenes, self.k_masters, self.k_refs, self.k_prompts]
        self.kpis = QWidget()
        self.kpi_grid = QGridLayout(self.kpis)
        self.kpi_grid.setContentsMargins(0, 0, 0, 0)
        self.kpi_grid.setSpacing(12)
        for card in self.kpi_cards:
            card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.kpi_cols = 0
        v.addWidget(self.kpis)
        box, bl = section("Tự động tạo & gán", subtitle="Mặc định CHỈ GÁN NHÂN VẬT: tạo ảnh Master còn thiếu (đặt tên theo nhân vật) "
                          "→ tự gán vào mọi prompt có nhân vật đó. Chọn «Cả ảnh từng cảnh» nếu muốn tạo thêm ảnh mở đầu cho "
                          "từng cảnh (chậm: mấy trăm cảnh là mấy trăm ảnh).")
        # Chế độ: chỉ gán nhân vật (nhanh, mặc định) hoặc tạo thêm ảnh từng cảnh (chậm)
        self.mode_seg = Segmented([("characters", "Chỉ gán nhân vật (nhanh)"), ("full", "Cả ảnh từng cảnh (chậm)")], "characters")
        self.mode_seg.changed.connect(self.set_mode)
        mrow = QHBoxLayout()
        mrow.setSpacing(10)
        mrow.addWidget(label("Chế độ", "fieldLabel", wrap=False))
        mrow.addWidget(self.mode_seg)
        mrow.addStretch(1)
        bl.addLayout(mrow)
        self.run_switch = Switch()
        self.run_switch.clicked.connect(self.toggle_run)
        self.run_state = label("", "muted")
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(self.run_switch)
        head.addWidget(self.run_state, 1)
        bl.addLayout(head)
        # Công cụ tạo ảnh: Muse (tài khoản Muse) hoặc Veo 3 (Google Flow / Google API theo Cài đặt › Veo 3)
        self.engine_seg = Segmented([("muse", "Muse"), ("veo", "Veo 3 (Google)")], "muse")
        self.engine_seg.changed.connect(self.set_engine)
        self.veo_model = QComboBox()
        self.veo_model.activated.connect(lambda _i: self.set_engine(self.engine_seg.current()))
        self.veo_model_label = label("Mô hình ảnh", "fieldLabel", wrap=False)
        self.veo_settings = button("Cài đặt Veo 3", icon="settings", slot=lambda: self.window.show_page("settings"))
        erow = QWidget()
        el = QHBoxLayout(erow)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(10)
        el.addWidget(label("Công cụ tạo ảnh", "fieldLabel", wrap=False))
        el.addWidget(self.engine_seg)
        el.addWidget(self.veo_model_label)
        el.addWidget(self.veo_model)
        el.addWidget(self.veo_settings)
        el.addStretch(1)
        bl.addWidget(erow)
        self.engine_info = label("", "muted")
        bl.addWidget(self.engine_info)
        self.engine = "muse"
        self.aspect = QComboBox()
        self.aspect.addItems(ASPECTS)
        self.max_tasks = QSpinBox()
        self.max_tasks.setRange(1, 2000)
        self.max_tasks.setValue(200)
        self.auto_approve = Switch("Tự duyệt ảnh vừa tạo")
        opts = QWidget()
        ol = QHBoxLayout(opts)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(10)
        for caption, w in (("Tỉ lệ ảnh", self.aspect), ("Tối đa ảnh mỗi lượt", self.max_tasks)):
            ol.addWidget(label(caption, "fieldLabel", wrap=False))
            ol.addWidget(w)
        ol.addWidget(self.auto_approve)
        ol.addStretch(1)
        bl.addWidget(opts)
        self.estimate = label("", "muted")
        bl.addWidget(self.estimate)
        self.auto_new = Switch("Kịch bản mới trong output: tự tạo ảnh nhân vật, tự duyệt và tự gán vào prompt")
        self.auto_new.clicked.connect(self.toggle_auto_new)
        bl.addWidget(self.auto_new)
        bl.addWidget(note("Mỗi ảnh tạo qua Muse / Veo 3 tốn một lượt (hoặc tín dụng Google). Tác vụ đã gửi mà chưa rõ kết quả "
                          "sẽ <b>không</b> tự gửi lại: mở cuộc trò chuyện Muse hoặc dự án Google Flow để xem, rồi bấm Lấy lại "
                          "kết quả hoặc Tạo lại.", "warn", "alert"))
        v.addWidget(box)
        multi, ml = section("Chạy nhiều dự án lần lượt", subtitle="Tick các dự án cần tạo ảnh. App tạo xong ảnh của dự án này mới "
                            "sang dự án kế tiếp, theo đúng thứ tự trong danh sách. Dùng tỉ lệ ảnh và số ảnh tối đa ở trên.")
        self.q_box = QWidget()
        self.q_grid = QGridLayout(self.q_box)
        self.q_grid.setContentsMargins(0, 0, 0, 0)
        self.q_grid.setHorizontalSpacing(14)
        self.q_grid.setVerticalSpacing(8)
        self.q_grid.setColumnStretch(0, 1)
        self.q_checks, self.q_rows, self.q_sig = {}, [], None
        ml.addWidget(self.q_box)
        self.q_info = label("", "muted")
        ml.addWidget(self.q_info)
        self.q_start = button("Chạy lần lượt các dự án đã chọn", primary=True, icon="play", slot=self.queue_start)
        self.q_cancel = button("Bỏ các dự án đang chờ lượt", icon="x", slot=self.queue_cancel)
        ml.addWidget(row(self.q_start, self.q_cancel))
        v.addWidget(multi)
        acc, al = section("Tài khoản tạo ảnh", subtitle="Chọn tài khoản Muse dùng để tạo ảnh Master và ảnh cảnh. Không chọn "
                          "tài khoản nào = dùng mọi tài khoản đang bật. Tài khoản đang tạo ảnh sẽ không nhận video cùng lúc.")
        self.acc_all = Switch("Dùng mọi tài khoản đang bật")
        self.acc_all.clicked.connect(self.save_accounts)
        al.addWidget(self.acc_all)
        self.acc_box = QWidget()
        self.acc_grid = QGridLayout(self.acc_box)
        self.acc_grid.setContentsMargins(0, 0, 0, 0)
        self.acc_grid.setHorizontalSpacing(18)
        self.acc_checks = {}
        al.addWidget(self.acc_box)
        self.acc_info = label("", "muted")
        al.addWidget(self.acc_info)
        v.addWidget(acc)
        self.acc_section = acc
        qc, ql = section("Agent QC ảnh", subtitle="AI có thị giác soi từng ảnh mới như một QC chuyên nghiệp: giải phẫu (thừa/thiếu "
                         "chân, đầu, đuôi), nhân vật có giống Master, đủ khung hành động, liên tục bối cảnh, chữ / logo / lỗi AI, "
                         "phong cách. Bật cùng Tự duyệt thì chỉ ảnh QC đạt mới được duyệt.")
        self.qc_on = Switch("Tự QC mọi ảnh mới")
        self.qc_on.clicked.connect(self.save_qc)
        self.qc_provider = QComboBox()
        for key, name in (("cli", "Claude Code / Codex / Gemini CLI trên máy (tự chọn)"), ("claude_cli", "Claude Code trên máy"),
                          ("codex_cli", "Codex trên máy"), ("gemini_cli", "Gemini CLI trên máy"), ("gemini", "Gemini (khóa API)"),
                          ("chatgpt", "ChatGPT (khóa API)"), ("claude", "Claude (khóa API)")):
            self.qc_provider.addItem(name, key)
        self.qc_provider.activated.connect(lambda _i: self.save_qc())
        self.qc_score = QSpinBox()
        self.qc_score.setRange(0, 100)
        self.qc_score.setValue(75)
        self.qc_score.editingFinished.connect(self.save_qc)
        qrow = QWidget()
        qr = QHBoxLayout(qrow)
        qr.setContentsMargins(0, 0, 0, 0)
        qr.setSpacing(10)
        qr.addWidget(self.qc_on)
        for caption, w in (("AI chấm", self.qc_provider), ("Điểm đạt", self.qc_score)):
            qr.addWidget(label(caption, "fieldLabel", wrap=False))
            qr.addWidget(w)
        qr.addStretch(1)
        ql.addWidget(qrow)
        ql.addWidget(note("Mặc định QC bằng <b>Claude Code / Codex đã cài và đăng nhập trên máy</b> (kỹ năng kiểm duyệt ảnh "
                          "reference-image-qc, không cần khóa API; cài / đăng nhập ở Không gian Agent › Kiểm tra máy). "
                          "Chọn Gemini / ChatGPT / Claude (khóa API) thì dùng khóa ở Cài đặt › Kết nối AI. Không tốn lượt Muse. "
                          "QC không tự tạo lại ảnh: ảnh không đạt có nút <b>Tạo lại theo gợi ý QC</b> (hỏi xác nhận). "
                          "AI có thể chấm sai — bạn vẫn là người duyệt cuối.", "info", "help"))
        v.addWidget(qc)
        tasks, tl = section("Tác vụ tạo ảnh", subtitle="Mới nhất trước. Master luôn được tạo trước ảnh cảnh dùng nhân vật đó.")
        self.tasks = table(["Loại", "Đối tượng", "Trạng thái", "Tiến độ", "Ghi chú", ""], stretch_col=4)
        self.tasks.setMinimumHeight(240)
        tl.addWidget(self.tasks)
        v.addWidget(tasks)

    def _characters(self, v):
        self.char_info = label("", "muted")
        v.addWidget(self.char_info)
        self.char_grid = CardGrid(self)
        v.addWidget(self.char_grid)

    def _scenes(self, v):
        self.scene_filter = Segmented([("all", "Tất cả"), ("todo", "Cần xử lý"), ("approved", "Đã duyệt")], "all")
        self.scene_filter.changed.connect(lambda _k: self.render())
        self.scene_info = label("", "muted", wrap=False)
        v.addWidget(row(self.scene_filter, self.scene_info))
        self.scene_grid = CardGrid(self)
        v.addWidget(self.scene_grid)

    def _mapping(self, v):
        box, bl = section("Gán ảnh vào Prompt", button("Gán lại ngay", primary=True, slot=self.map_apply),
                          subtitle="Thứ tự ảnh: ảnh cảnh → Master của nhân vật trong cảnh → ảnh bạn tự thêm. Tối đa 10 ảnh "
                                   "mỗi prompt; chỉ gán vào prompt đang chờ, không đụng prompt đang chạy hoặc đã xong.")
        self.map_info = label("", "muted")
        bl.addWidget(self.map_info)
        self.map_table = table(["Cảnh", "Ảnh bắt buộc", "Prompt", "Số ảnh", "Trạng thái"], stretch_col=4)
        self.map_table.setMinimumHeight(360)
        bl.addWidget(self.map_table)
        v.addWidget(box)

    # ---------- dữ liệu ----------
    def on_show(self):
        super().on_show()
        self.image_studio_tab.load_all()
        self.load_projects()
        self.timer.start()

    def on_hide(self):
        super().on_hide()
        self.timer.stop()

    def reload_all(self):
        """Làm mới toàn bộ danh sách dự án, hàng đợi và chi tiết dự án đang chọn."""
        self._loading = False
        self._data_sig = None
        self._projects_sig = None
        self.load_projects(manual=True)

    def load_projects(self, manual=False):
        def done(data):
            self.apply_projects(data.get("projects") or [], force=True)
            self.render_queue(data.get("queue") or [])
            self.auto = bool(data.get("auto"))
            options = data.get("options") or {}
            self.auto_new.setChecked(self.auto)
            self.show_accounts(data.get("accounts") or [], data.get("chosen_accounts") or [])
            self.show_engine(data)
            if options.get("aspect") in ASPECTS:
                self.aspect.setCurrentText(options["aspect"])
            if isinstance(options.get("max_tasks"), int):
                self.max_tasks.setValue(options["max_tasks"])
            self.auto_approve.setChecked(options.get("auto_approve") is True)
            if manual:
                n = len(self.projects)
                self.toast(f"Đã làm mới ({n} dự án)." if n else "Đã làm mới — hiện không còn dự án nào.")
        url = "/api/references/projects" + ("?scan=1" if manual else "")
        run_async(lambda: self.api.get(url), done, lambda e: self.toast(e, True))

    def delete_current_project(self):
        if not self.project_id:
            return self.toast("Chưa có dự án nào để xóa.", True)
        cur = next((p for p in self.projects if p["id"] == self.project_id), None)
        name = cur["name"] if cur else self.project_id
        if not confirm(self, f"Xóa dự án «{name}» khỏi Reference Studio?\n"
                             "Cảnh, nhân vật và tác vụ tạo ảnh của dự án này sẽ bị xóa (video đã tạo ở Studio vẫn giữ nguyên)."):
            return
        pid = self.project_id

        def done(_r):
            self.project_id = ""
            self._data_sig = None
            self._projects_sig = None
            self.toast(f"Đã xóa dự án «{name}».")
            self.load_projects()

        run_async(lambda: self.api.post("/api/references/delete-project", {"project_id": pid}),
                  done, lambda e: self.toast(e, True))

    def clear_all_projects(self):
        if not self.projects:
            return self.toast("Không có dự án nào để xóa.", True)
        if not confirm(self, f"Xóa HẾT {len(self.projects)} dự án khỏi Reference Studio?\n"
                             "Mọi nhân vật, ảnh cảnh và tác vụ chờ sẽ bị xóa (video đã tạo ở Studio vẫn giữ nguyên)."):
            return

        def done(r):
            self.project_id = ""
            self._data_sig = None
            self._projects_sig = None
            deleted = int((r or {}).get("deleted") or 0)
            skipped = (r or {}).get("skipped") or []
            if skipped:
                self.toast(f"Đã xóa {deleted} dự án; còn {len(skipped)} dự án đang chạy chưa xóa được.", True)
            else:
                self.toast(f"Đã xóa sạch {deleted} dự án.")
            self.load_projects()

        run_async(lambda: self.api.post("/api/references/clear-projects", {}), done, lambda e: self.toast(e, True))

    def apply_projects(self, projects, force=False):
        """Cập nhật danh sách dự án (ô chọn dự án + trang trống). Gọi cả khi nạp lần đầu lẫn mỗi lần làm mới định kỳ,
        để dự án mới nhập từ workflow hiện ra ngay mà không phải mở lại trang."""
        old_ids = {p["id"] for p in self.projects}
        self.projects = projects
        sig = tuple((p["id"], p.get("name"), p.get("scenes")) for p in projects)
        ids = [p["id"] for p in projects]
        if force or sig != getattr(self, "_projects_sig", None):
            self._projects_sig = sig
            self.project_box.blockSignals(True)
            self.project_box.clear()
            for p in projects:
                self.project_box.addItem(f"{p['name']} · {p['scenes']} cảnh", p["id"])
            index = self.project_box.findData(self.project_id)
            if index >= 0:
                self.project_box.setCurrentIndex(index)
            self.project_box.blockSignals(False)
        has = bool(ids)
        self.empty.setVisible(not has)
        # Studio tạo ảnh không cần dự án: chưa có dự án thì vẫn dùng được, chỉ ẩn các tab của dự án.
        self.stack.setVisible(True)
        self.tabs.setVisible(has)
        if not has:
            self.tabs.set_current("studio")
            self.show_tab("studio")
        self.delete_proj_btn.setVisible(has)
        self.clear_proj_btn.setVisible(has)
        if not ids:
            self.project_id, self.data, self._data_sig = "", None, None
            return
        fresh = [p for p in projects if p["id"] not in old_ids]
        if self.project_id not in ids:
            self.choose(ids[0])  # chưa chọn / dự án đang chọn đã bị xóa: mở dự án mới nhất
        elif force:
            self.choose(self.project_id)
        elif fresh:
            self.toast("Có dự án mới: " + ", ".join(p["name"] for p in fresh[:3]) + " — chọn trong ô Dự án.")

    def tick(self):
        if self.project_id:
            self.load()
        else:
            self.load_queue()  # chưa có dự án nào: vẫn hỏi lại danh sách để nhận dự án mới

    def choose(self, project_id):
        if not project_id:
            return
        if project_id != self.project_id:
            self._data_sig = None
        self.project_id = project_id
        index = self.project_box.findData(project_id)
        if index >= 0:
            self.project_box.setCurrentIndex(index)
        self.load()

    def load(self):
        if not self.project_id or self._loading:
            return
        self._loading = True
        pid = self.project_id

        def done(data):
            self._loading = False
            if pid == self.project_id:
                sig = json.dumps(data, sort_keys=True, default=str)
                if sig != self._data_sig:  # dữ liệu không đổi thì không vẽ lại cả trang
                    self._data_sig = sig
                    self.data = data
                    self.render()
                else:
                    self.char_grid.retry_images()
                    self.scene_grid.retry_images()
            self.load_queue()

        def failed(error):
            self._loading = False
            if "Không tìm thấy" in str(error):
                self.project_id = ""
                self._data_sig = None
                self.load_projects()
                return
            self.toast(error, True)
        run_async(lambda: self.api.get(f"/api/references/project/{pid}"), done, failed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cols = 4 if self.width() >= 980 else 2
        if cols != self.kpi_cols:
            self.kpi_cols = cols
            for i, card in enumerate(self.kpi_cards):
                self.kpi_grid.addWidget(card, i // cols, i % cols)

    def show_tab(self, key):
        self.stack.setCurrentWidget(self.views[key])

    # ---------- hiển thị ----------
    def render(self):
        d = self.data
        if not d:
            return
        k = d["kpi"]
        self.k_scenes.set(k["scenes"], f"{len(d['mapping'])} cảnh có prompt" if d["mapping"] else "")
        self.k_masters.set(f"{k['masters_ready']}/{k['characters']}", "Nhân vật dùng chung mọi cảnh")
        self.k_refs.set(f"{k['scene_refs_ready']}/{k['scenes']}", "Ảnh mở đầu cho từng cảnh")
        self.k_prompts.set(f"{k['prompts_ready']}/{k['prompts_ready'] + k['prompts_blocked']}",
                           f"{k['prompts_blocked']} prompt đang chờ ảnh" if k["prompts_blocked"] else "Prompt chờ chạy")
        mode = d.get("refs_mode") or "characters"
        if self.mode_seg.current() != mode:
            self.mode_seg.set_current(mode)
        if mode == "characters":
            self.k_refs.set("Không cần", "Chỉ gán nhân vật: không tạo ảnh từng cảnh")
        run = d.get("run") or {}
        running = run.get("state") == "running"
        self.run_switch.setChecked(running)
        est = d.get("estimate") or {}
        if running:
            self.run_state.setText(f"Đang tự tạo & gán · {k['tasks_active']} tác vụ đang chờ/chạy"
                                   + (f" · {k['tasks_attention']} cần xem" if k["tasks_attention"] else ""))
        elif run.get("state") == "queued":
            self.run_state.setText("Đang chờ lượt trong hàng chờ nhiều dự án")
        else:
            self.run_state.setText("Đang tạm dừng" if run else "Chưa bật cho dự án này")
        self.estimate.setText(f"Cần tạo khoảng {est.get('total', 0)} ảnh: {est.get('masters', 0)} Master + "
                              f"{est.get('scenes', 0)} ảnh cảnh (ảnh đã duyệt và còn đúng sẽ không tạo lại).")
        qcs = d.get("qc_settings") or {}
        if not self.qc_score.hasFocus():
            self._qc_loading = True
            self.qc_on.setChecked(qcs.get("enabled") is True)
            index = self.qc_provider.findData(qcs.get("provider"))
            if index >= 0:
                self.qc_provider.setCurrentIndex(index)
            self.qc_score.setValue(int(qcs.get("min_score", 75)))
            self._qc_loading = False
        self._render_tasks(d)
        self._render_characters(d)
        self._render_scenes(d)
        self._render_mapping(d)

    def _target_name(self, d, task):
        if task["kind"] == "character":
            c = next((c for c in d["characters"] if c["id"] == task["target_id"]), None)
            return f"{c['code']} · {c['name']}" if c else "Nhân vật"
        s = next((s for s in d["scenes"] if s["id"] == task["target_id"]), None)
        return s["code"] if s else "Cảnh"

    def _render_tasks(self, d):
        rows = []
        for t in d["tasks"][:60]:
            text, kind = TASK_STATES.get(t["status"], (t["status"], "muted"))
            actions = []
            if t["status"] in ("uncertain", "error"):
                if t["submitted"] and t.get("source_url") and t.get("engine", "muse") == "muse":
                    actions.append(button("Lấy lại kết quả", slot=lambda _=False, i=t["id"]: self.act("fetch", task_id=i)))
                actions.append(button("Tạo lại", slot=lambda _=False, i=t["id"]: self.act("retry", task_id=i)))
            elif t["status"] == "waiting":
                actions.append(button("Hủy", slot=lambda _=False, i=t["id"]: self.act("cancel", task_id=i)))
            cell = row(*actions) if actions else ""
            kind_text = "Master" if t["kind"] == "character" else "Ảnh cảnh"
            if t.get("engine") == "veo":
                kind_text += " · Veo 3"
            rows.append([kind_text, self._target_name(d, t), Pill(text, kind),
                         f"{t.get('progress') or 0}%" if t["status"] == "running" else "",
                         t.get("error") if t["status"] in ("error", "uncertain") else
                         (t.get("phase") or "") if t["status"] == "running" else "", cell])
        fill(self.tasks, rows)

    def _qc(self, d, kind, target_id, token):
        """(nhãn QC, [thao tác QC], pill trạng thái thay thế hoặc None) cho ảnh token."""
        report = (d.get("qc") or {}).get(token) if token else None
        actions = []
        if token:
            actions.append(("Kiểm tra QC", lambda _=False: self.act("qc", kind=kind, target_id=target_id, token=token), False))
        if not report:
            return ("", "muted"), actions, None
        if report["status"] in ("pending", "running"):
            return ("Agent QC đang kiểm tra…", "info"), actions, None
        if report["status"] == "error":
            return ("QC lỗi: " + (report.get("error") or "")[:60], "warn"), actions, None
        actions.insert(0, ("Báo cáo QC", lambda _=False, r=report: self.show_qc(r), False))
        if report.get("fix_prompt") and report["verdict"] != "pass":
            actions.append(("Tạo lại theo gợi ý QC", lambda _=False, f=report["fix_prompt"]: self.act(
                "generate", kind=kind, target_id=target_id, fix=f), False))
        issues = report.get("issues") or []
        serious = sum(1 for i in issues if i["severity"] in ("critical", "major"))
        if report["verdict"] == "pass":
            return (f"QC đạt · {report['score']}/100", "ok"), actions, None
        if report["verdict"] == "warn":
            return (f"QC cảnh báo · {report['score']}/100 · {serious} lỗi cần xem", "warn"), actions, None
        return (f"QC không đạt · {report['score']}/100 · {serious} lỗi", "danger"), actions, ("QC không đạt", "danger")

    def show_qc(self, report):
        names = {"critical": "Nghiêm trọng", "major": "Lớn", "minor": "Nhỏ"}
        rows = "".join(
            f"<li><b>{names.get(i['severity'], i['severity'])}</b> · {i['category']}"
            + (f" · khung {i['panel']}" if i.get("panel") else "") + f": {html.escape(i['description'])}"
            + (f"<br><i>Sửa: {html.escape(i['fix'])}</i>" if i.get("fix") else "") + "</li>"
            for i in report.get("issues") or [])
        verdict = {"pass": "ĐẠT", "warn": "CẢNH BÁO", "fail": "KHÔNG ĐẠT"}.get(report["verdict"], report["verdict"])
        text = (f"<h3>{verdict} · {report['score']}/100</h3><p>{html.escape(report.get('summary') or '')}</p>"
                + (f"<ul>{rows}</ul>" if rows else "<p>Không phát hiện lỗi.</p>")
                + (f"<p><b>Gợi ý thêm vào prompt:</b> {html.escape(report['fix_prompt'])}</p>" if report.get("fix_prompt") else "")
                + f"<p style='color:gray'>AI: {html.escape(report.get('provider') or '')} {html.escape(report.get('model') or '')}. "
                "QC do AI chấm, có thể sai — bạn là người duyệt cuối cùng.</p>")
        box = QMessageBox(self)
        box.setWindowTitle("Báo cáo Agent QC")
        box.setTextFormat(Qt.RichText)
        box.setText(text)
        box.exec()

    def _card_key(self, d, token, *values):
        return json.dumps([*values, (d.get("qc") or {}).get(token) if token else None], sort_keys=True, default=str)

    def _render_characters(self, d):
        items = []
        for c in d["characters"]:
            task = c.get("task") or {}
            candidates = [a for a in c["assets"] if a["id"] != c.get("approved_asset_id")]
            if c["master_token"]:
                state, token = ("Master đã duyệt", "ok"), c["master_token"]
            elif candidates:
                state, token = ("Chờ duyệt", "accent"), candidates[-1]["image_token"]
            else:
                state, token = TASK_STATES.get(task.get("status"), ("Chưa có ảnh", "muted")), None
            approved = next((a for a in c["assets"] if a["id"] == c.get("approved_asset_id")), None)
            newer = [a for a in candidates if not approved or a["created"] > approved["created"]]
            if c["master_token"] and newer:
                state, token = ("Có ảnh mới chờ duyệt", "accent"), newer[-1]["image_token"]
            actions = []
            if newer:
                actions.append(("Duyệt", lambda _=False, a=newer[-1]["id"]: self.act("master-approve", asset_id=a), True))
            actions.append(("Tạo lại", lambda _=False, i=c["id"]: self.act("generate", kind="character", target_id=i), False))
            qc, qc_actions, override = self._qc(d, "character", c["id"], token)
            if override and token != c["master_token"]:
                state = override
            sub = (c.get("description") or c.get("prompt") or "")[:160]
            items.append({"title": f"{c['code']} · {c['name']}", "state": state, "token": token, "qc": qc,
                          "sub": f"Xuất hiện trong {c['scenes_count']} cảnh. {sub}",
                          "caption": "Master" if c["master_token"] else "", "actions": actions + qc_actions,
                          "key": self._card_key(d, token, c["id"], newer[-1]["id"] if newer else "")})
        self.char_info.setText(f"{len(items)} nhân vật. Mỗi nhân vật chỉ cần MỘT ảnh Master đã duyệt; mọi cảnh có nhân vật "
                               "đó dùng chung ảnh này để giữ đúng ngoại hình." if items else
                               "Kịch bản không có nhân vật cố định: chỉ cần ảnh từng cảnh.")
        self.char_grid.set_items(items)

    def _render_scenes(self, d):
        chars = {c["id"]: c["code"] for c in d["characters"]}
        mode = self.scene_filter.current()
        items, todo = [], 0
        for s in d["scenes"]:
            state = s["ref_state"]
            todo += state != "approved"
            if mode == "todo" and state == "approved" or mode == "approved" and state != "approved":
                continue
            candidates = [r for r in s["refs"] if r["status"] == "candidate"]
            approved = s.get("approved_ref")
            token = (approved or {}).get("image_token") if state in ("approved", "stale") else None
            if candidates and state != "approved":
                token = candidates[-1]["image_token"]
            token = token or (approved or {}).get("image_token")
            actions = []
            if candidates and state != "approved":
                actions.append(("Duyệt", lambda _=False, r=candidates[-1]["id"]: self.act("scene-approve", ref_id=r), True))
            actions.append(("Tạo lại", lambda _=False, i=s["id"]: self.act("generate", kind="scene", target_id=i), False))
            actions.append(("Chọn ảnh", lambda _=False, i=s["id"]: self.pick_scene_image(i), False))
            actions.append(("Sửa mô tả", lambda _=False, sc=s: self.edit_scene_prompt(sc), False))
            names = ", ".join(chars.get(i, "?") for i in s.get("character_ids") or []) or "Không có nhân vật"
            prompt = s.get("ref_prompt") or s.get("prompt") or ""
            qc, qc_actions, override = self._qc(d, "scene", s["id"], token)
            pill = override if override and state != "approved" else SCENE_STATES.get(state, (state, "muted"))
            items.append({"title": s["code"] + (f" · {s['title']}" if s.get("title") else ""),
                          "state": pill, "token": token, "qc": qc,
                          "sub": f"{names}. {prompt[:150]}", "caption": names if token else "", "actions": actions + qc_actions,
                          "key": self._card_key(d, token, s["id"], candidates[-1]["id"] if candidates else "", prompt)})
        self.scene_info.setText(f"{len(d['scenes'])} cảnh · {todo} cần xử lý")
        self.scene_grid.set_items(items)

    def _render_mapping(self, d):
        rows = []
        ready = blocked = 0
        chars = {c["id"]: c["code"] for c in d["characters"]}
        scene_chars = {s["id"]: [chars.get(i, "?") for i in s.get("character_ids") or []] for s in d["scenes"]}
        for m in d["mapping"]:
            codes = scene_chars.get(m["scene_id"], [])
            roles = "Ảnh cảnh" + (" + Master " + ", ".join(codes) if codes else "") + f" ({1 + len(codes)} ảnh)"
            if not m["jobs"]:
                rows.append([m["code"], roles, "Chưa có prompt", "", "; ".join(m["reasons"]) or "Ảnh đã sẵn sàng"])
            for j in m["jobs"]:
                if j["status"] != "waiting":
                    status = {"running": "Đang chạy — giữ nguyên ảnh", "done": "Đã xong"}.get(j["status"], j["status"])
                elif j["ready"]:
                    ready += 1
                    status = "Sẵn sàng · Ảnh → Video"
                else:
                    blocked += 1
                    status = "Chặn: " + (j["reason"] or "chờ ảnh")
                rows.append([m["code"], roles, j.get("name") or "Prompt", f"{len(j['images'])}/10", status])
        self.map_info.setText(f"{ready} prompt sẵn sàng · {blocked} prompt đang chờ ảnh" if rows else
                              "Dự án chưa có prompt trong hàng đợi. Đưa prompt vào Studio, ảnh sẽ được gán tự động.")
        fill(self.map_table, rows)

    def set_mode(self, mode):
        if not self.project_id or not self.data or (self.data.get("refs_mode") or "characters") == mode:
            return
        if mode == "full" and not confirm(self, "Tạo thêm ảnh mở đầu cho TỪNG cảnh? Mỗi cảnh tốn một lượt tạo ảnh Muse, "
                                          "dự án nhiều cảnh sẽ chạy rất lâu.", "Cả ảnh từng cảnh"):
            self.mode_seg.set_current("characters")
            return
        self.act("mode", mode=mode)

    # ---------- thao tác ----------
    def act(self, action, **body):
        """POST /api/references/<action>; backend yêu cầu xác nhận (tốn lượt Muse) thì hỏi rồi gửi lại với confirm."""
        body["project_id"] = self.project_id
        self._data_sig = None  # sau thao tác luôn vẽ lại (kể cả khi lỗi, để công tắc về đúng trạng thái)

        def done(result):
            if isinstance(result, dict) and result.get("ok") is False and result.get("confirm"):
                if confirm(self, result["confirm"], "Xác nhận tạo ảnh"):
                    self.act(action, **{**body, "confirm": True})
                return
            self.load()
        self.call(lambda: self.api.post(f"/api/references/{action}", body), done, refresh=False)

    def options(self):
        return {"aspect": self.aspect.currentText(), "max_tasks": self.max_tasks.value(),
                "auto_approve": self.auto_approve.isChecked()}

    def toggle_run(self):
        on = self.run_switch.isChecked()
        if on:
            est = (self.data or {}).get("estimate") or {}
            text = (f"Bắt đầu tự tạo & gán cho dự án này?\n\nSẽ tạo khoảng {est.get('total', 0)} ảnh qua {self.engine_name()} "
                    f"(tối đa {self.max_tasks.value()} ảnh lượt này), mỗi ảnh tốn một lượt.")
            if not confirm(self, text, "Tự động tạo & gán"):
                self.run_switch.setChecked(False)
                return
            # Luôn «start»: áp dụng giới hạn / tự duyệt vừa chọn và tính lại «tối đa N ảnh lượt này» (không tạo trùng ảnh đã có).
            self.act("start", options=self.options())
        else:
            self.act("pause")

    # ---------- công cụ tạo ảnh ----------
    def show_engine(self, info):
        if "engine" not in info:
            return
        stopped = bool(info.get("stopped"))
        self.stop_btn.setVisible(not stopped)
        self.resume_btn.setVisible(stopped)
        self.stopped_note.setVisible(stopped)
        self.engine = info["engine"]
        self.engine_seg.set_current(self.engine)
        models = info.get("image_models") or []
        if self.veo_model.count() != len(models):
            self.veo_model.clear()
            for m in models:
                self.veo_model.addItem(m["name"], m["id"])
        index = self.veo_model.findData(info.get("veo_model"))
        if index >= 0:
            self.veo_model.setCurrentIndex(index)
        veo, api = self.engine == "veo", info.get("veo_method") == "api"
        self.veo_model.setVisible(veo and api)
        self.veo_model_label.setVisible(veo and api)
        self.veo_settings.setVisible(veo)
        self.acc_section.setVisible(not veo)  # Veo 3 không dùng tài khoản Muse
        if not veo:
            text = "Tạo ảnh bằng các tài khoản Muse (chọn tài khoản ở mục Tài khoản tạo ảnh bên dưới)."
        elif api:
            text = ("Veo 3 qua <b>Google API key</b> (mô hình ảnh Nano Banana của Google), gửi kèm ảnh Master làm ảnh tham chiếu. "
                    + ("Đã có API key." if info.get("google_key") else
                       "<b>Chưa có API key</b>: lưu khóa ở Cài đặt › Veo 3 & Google Flow."))
        else:
            text = ("Veo 3 qua <b>Google Flow trong Chrome</b> (hồ sơ Google Flow của tool): chuyển sang chế độ Hình ảnh, tải ảnh "
                    "Master lên, tạo và tải ảnh về, lần lượt từng ảnh. Đăng nhập Google một lần ở Cài đặt › Veo 3. "
                    "Đổi sang Google API key ở Cài đặt nếu muốn chạy nhanh hơn.")
            if info.get("flow_status"):
                text += f"<br>Trạng thái Flow: {html.escape(info['flow_status'])}"
        self.engine_info.setText(text)

    def engine_name(self):
        return "Veo 3 (Google)" if self.engine == "veo" else "Muse"

    def set_engine(self, key):
        body = {"engine": key}
        if key == "veo" and self.veo_model.currentData():
            body["model"] = self.veo_model.currentData()
        run_async(lambda: self.api.post("/api/references/engine", body), self.show_engine,
                  lambda e: (self.toast(e, True), self.engine_seg.set_current(self.engine)))

    # ---------- hàng chờ nhiều dự án ----------
    QUEUE_PILLS = {"running": "ok", "queued": "info", "review": "accent", "paused": "warn", "done": "muted"}

    def load_queue(self):
        if getattr(self, "_q_loading", False):
            return
        self._q_loading = True

        def done(data):
            self._q_loading = False
            self.render_queue(data.get("queue") or [], data.get("projects") or [])
            self.show_engine(data)

        def failed(_error):
            self._q_loading = False
        run_async(lambda: self.api.get("/api/references/projects"), done, failed)

    def render_queue(self, queue, projects=None):
        """Danh sách dự án có ô tick: dự án trong hàng chờ đứng đầu (đúng thứ tự chạy), sau đó các dự án còn lại."""
        if projects is not None:
            self.apply_projects(projects)
        self.queue_items = queue
        by_id = {q["project_id"]: q for q in queue}
        order = [q["project_id"] for q in queue] + [p["id"] for p in self.projects if p["id"] not in by_id]
        names = {p["id"]: p for p in self.projects}
        sig = tuple(order)
        if sig != self.q_sig:  # dựng lại hàng khi danh sách đổi; giữ ô đã tick
            ticked = {pid for pid, box in self.q_checks.items() if box.isChecked()}
            for w in self.q_rows:
                w.deleteLater()
            self.q_checks, self.q_rows, self.q_pills, self.q_texts = {}, [], {}, {}
            for i, pid in enumerate(order):
                p = names.get(pid) or {}
                q = by_id.get(pid) or {}
                box = QCheckBox(f"{p.get('name') or q.get('name') or pid} · {p.get('scenes', 0)} cảnh")
                box.setChecked(pid in ticked)
                box.toggled.connect(lambda *_: self._queue_info())
                pill, text = Pill(), label("", "muted", wrap=False)
                for col, w in enumerate((box, pill, text)):
                    self.q_grid.addWidget(w, i, col)
                    self.q_rows.append(w)
                self.q_checks[pid], self.q_pills[pid], self.q_texts[pid] = box, pill, text
            self.q_sig = sig
        for pid in order:
            q = by_id.get(pid)
            pill, text = self.q_pills[pid], self.q_texts[pid]
            if q:
                pill.set(q["text"], self.QUEUE_PILLS.get(q["status"], "muted"))
                text.setText(f"{q['done']}/{q['total']} ảnh" if q["total"] else "")
                pill.setVisible(True)
            else:
                pill.setVisible(False)
                text.setText("")
        self.q_cancel.setVisible(any(q["status"] == "queued" for q in queue))
        self._queue_info()

    def _queue_info(self):
        chosen = [pid for pid, box in self.q_checks.items() if box.isChecked()]
        self.q_start.setEnabled(bool(chosen))
        running = next((q for q in getattr(self, "queue_items", []) if q["status"] == "running"), None)
        parts = []
        if running:
            parts.append(f"Đang chạy: {running['name']}")
        waiting = sum(q["status"] == "queued" for q in getattr(self, "queue_items", []))
        if waiting:
            parts.append(f"{waiting} dự án chờ lượt")
        parts.append(f"Đã chọn {len(chosen)} dự án" if chosen else "Chưa chọn dự án nào")
        self.q_info.setText(" · ".join(parts))

    def queue_start(self):
        chosen = [pid for pid, box in self.q_checks.items() if box.isChecked()]
        if not chosen:
            return
        names = {p["id"]: p["name"] for p in self.projects}
        listing = "\n".join(f"{i}. {names.get(pid, pid)}" for i, pid in enumerate(chosen, 1))
        text = (f"Chạy lần lượt {len(chosen)} dự án theo thứ tự:\n\n{listing}\n\nMỗi dự án tạo tối đa {self.max_tasks.value()} ảnh "
                f"(tỉ lệ {self.aspect.currentText()}) qua {self.engine_name()}, mỗi ảnh tốn một lượt. Xong dự án này mới sang dự án kế.")
        if not confirm(self, text, "Chạy nhiều dự án lần lượt"):
            return

        def done(result):
            for box in self.q_checks.values():
                box.setChecked(False)
            self.render_queue((result or {}).get("queue") or [])
            self.toast(f"Đã xếp {len(chosen)} dự án vào hàng chờ")
            self.load()
        self.call(lambda: self.api.post("/api/references/queue-start",
                                        {"project_ids": chosen, "options": self.options()}), done, refresh=False)

    def queue_cancel(self):
        if not confirm(self, "Bỏ các dự án đang chờ lượt? Dự án đang chạy vẫn chạy tiếp.", "Hàng chờ nhiều dự án"):
            return

        def done(result):
            self.render_queue((result or {}).get("queue") or [])
            self.load()
        self.call(lambda: self.api.post("/api/references/queue-cancel", {}), done, refresh=False)

    def show_accounts(self, accounts, chosen):
        for box in self.acc_checks.values():
            box.deleteLater()
        self.acc_checks = {}
        for i, a in enumerate(accounts):
            off = not a["enabled"] or a.get("video_blocked")
            box = QCheckBox(a["email"] + (" (đang tắt)" if off else ""))
            box.setChecked(a["id"] in chosen)
            box.toggled.connect(self.save_accounts)
            self.acc_checks[a["id"]] = box
            self.acc_grid.addWidget(box, i // 3, i % 3)
        self.acc_all.setChecked(not chosen)
        self.acc_box.setVisible(bool(chosen))
        self._acc_info(chosen, accounts)

    def _acc_info(self, chosen, accounts=None):
        if not self.acc_checks:
            self.acc_info.setText("Chưa có tài khoản Muse. Thêm ở trang Tài khoản Muse.")
        elif not chosen:
            self.acc_info.setText("Đang dùng mọi tài khoản đang bật.")
        else:
            self.acc_info.setText(f"Chỉ tạo ảnh bằng {len(chosen)} tài khoản đã chọn.")

    def save_qc(self, *_):
        if getattr(self, "_qc_loading", False):
            return
        body = {"enabled": self.qc_on.isChecked(), "provider": self.qc_provider.currentData(), "min_score": self.qc_score.value()}
        self.call(lambda: self.api.post("/api/references/qc-settings", {"settings": body}), refresh=False)

    def save_accounts(self, *_):
        if self.acc_all.isChecked():
            ids = []
        else:
            ids = [i for i, b in self.acc_checks.items() if b.isChecked()]
            if not ids and self.acc_checks:
                # Vừa tắt "mọi tài khoản": chọn sẵn tài khoản đầu tiên để người dùng bỏ / thêm tiếp.
                first = next(iter(self.acc_checks.values()))
                first.blockSignals(True)
                first.setChecked(True)
                first.blockSignals(False)
                ids = [next(iter(self.acc_checks))]
        self.acc_box.setVisible(not self.acc_all.isChecked())
        self._acc_info(ids)
        self.call(lambda: self.api.post("/api/references/accounts", {"ids": ids}), refresh=False)

    def toggle_auto_new(self):
        on = self.auto_new.isChecked()
        self.call(lambda: self.api.post("/api/references/auto", {"enabled": on, "options": self.options()}),
                  ok_message="Đã bật: kịch bản mới trong output sẽ tự tạo ảnh nhân vật, tự duyệt và tự gán." if on else "Đã tắt: kịch bản mới chỉ được nạp, không tự tạo ảnh.",
                  refresh=False)

    def map_apply(self):
        self.call(lambda: self.api.post("/api/references/map-apply", {"project_id": self.project_id}),
                  lambda r: self.load(),
                  ok_message=lambda r: f"Đã gán {r.get('updated', 0)} prompt"
                  + (f", {len(r.get('blocked') or [])} prompt còn thiếu ảnh." if r.get("blocked") else "."), refresh=False)

    def pick_scene_image(self, scene_id):
        menu_choice = QInputDialog.getItem(self, "Ảnh cảnh", "Lấy ảnh từ:", ["Thư viện Video & Ảnh", "Tải ảnh từ máy"], 0, False)
        if not menu_choice[1]:
            return
        if menu_choice[0].startswith("Thư viện"):
            picker = ImagePicker(self, self.api, "Chọn ảnh mở đầu cho cảnh", multi=False)
            picker.picked.connect(lambda items: items and self.act("scene-image", scene_id=scene_id, token=items[0]["token"],
                                                                   origin="library", approve=True))
            picker.open()
            return
        path, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh", "", "Ảnh (*.png *.jpg *.jpeg *.webp)")
        if not path:
            return
        data = Path(path).read_bytes()
        self.call(lambda: self.api.call("POST", "/api/image-upload", raw=data),
                  lambda image: self.act("scene-image", scene_id=scene_id, token=image["token"], origin="upload", approve=True),
                  refresh=False)

    def edit_scene_prompt(self, scene):
        text, ok = QInputDialog.getMultiLineText(self, f"Mô tả ảnh {scene['code']}",
                                                 "Mô tả khung hình mở đầu (đổi mô tả thì ảnh cũ thành 'cần tạo lại'):",
                                                 scene.get("ref_prompt") or scene.get("prompt") or "")
        if ok:
            self.act("scene-prompt", scene_id=scene["id"], prompt=text)
