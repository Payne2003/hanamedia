"""Cài đặt (settingsView): Veo, Gemini API, viết prompt, proxy Muse, thư mục, GPU, giao diện, nhật ký, cập nhật.

Ô API key là kiểu mật khẩu; key KHÔNG BAO GIỜ được đọc lại từ backend (backend chỉ trả configured/source).
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QSpinBox, QVBoxLayout)

from runner.paths import DISPLAY_NAME
from .. import icons
from ..api import run_async
from ..base import Page, scroll_page
from ..widgets import Pill, Segmented, Switch, button, colors, confirm, field, kv_row, label, note, page_header, row, section


def secret_input(placeholder):
    w = QLineEdit()
    w.setEchoMode(QLineEdit.Password)
    w.setPlaceholderText(placeholder)
    w.setMaxLength(300)
    return w


class SettingsPage(Page):
    key = "settings"
    title = "Cài đặt"

    def __init__(self, window):
        super().__init__(window)
        self.veo = {}
        lay = scroll_page(self)
        lay.addWidget(page_header("Administration", "Cài đặt", "Kết nối AI, tài khoản, lưu trữ, hiệu năng và giao diện.",
                                  [button("Hỗ trợ", icon="help", slot=self.window.open_support)]))
        lay.addWidget(note("Khóa API được mã hóa và lưu trên máy. Giao diện chỉ hiển thị trạng thái cấu hình, không đọc lại khóa.",
                           "ok", "lock"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)

        # ---- Veo 3 ----
        self.veo_pill = Pill("", "muted")
        box, bl = section("Veo 3 & Google Flow", self.veo_pill)
        bl.addWidget(label("Chọn cách tạo video Veo hàng loạt.", "muted"))
        self.veo_method = QComboBox()
        self.veo_method.addItem("Google Flow · Chrome", "chrome")
        self.veo_method.addItem("API key Google", "api")
        self.veo_method.currentIndexChanged.connect(self._veo_mode)
        self.veo_key = secret_input("Dán API key Google (chỉ khi dùng API)")
        self.veo_status = label("", "small")
        bl.addWidget(field("Phương thức", self.veo_method))
        self.veo_key_field = field("API key", self.veo_key)
        bl.addWidget(self.veo_key_field)
        self.veo_login = button("Đăng nhập Google", icon="link", slot=lambda: self.post("/api/veo/login", {}, refresh=False))
        self.veo_remove = button("Xóa khóa đã lưu", danger=True, slot=self.remove_veo)
        bl.addWidget(row(self.veo_login, button("Lưu thiết lập", primary=True, icon="check", slot=self.save_veo), self.veo_remove))
        bl.addWidget(self.veo_status)
        bl.addStretch(1)
        grid.addWidget(box, 0, 0)

        # ---- Muse + proxy ----
        box, bl = section("Tài khoản Muse & Proxy")
        tile = QFrame()
        tile.setObjectName("sceneRow")
        tl = QHBoxLayout(tile)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(12)
        ic = QLabel()
        ic.setObjectName("statIcon")
        ic.setFixedSize(30, 30)
        ic.setAlignment(Qt.AlignCenter)
        ic.setPixmap(icons.pixmap("users", colors()["accent_fg"], 15))
        tl.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(1)
        self.muse_title = label("", "strong", wrap=False)
        self.muse_sub = label("", "small", wrap=False)
        col.addWidget(self.muse_title)
        col.addWidget(self.muse_sub)
        tl.addLayout(col, 1)
        self.muse_pill = Pill("", "muted")
        tl.addWidget(self.muse_pill)
        bl.addWidget(tile)
        self.proxy = QLineEdit()
        self.proxy.setPlaceholderText("IP:cổng:user:mật-khẩu hoặc http://host:cổng (để trống = kết nối hệ thống)")
        self.proxy_status = label("", "small")
        bl.addWidget(field("Proxy cho Muse", self.proxy))
        bl.addWidget(row(button("Quản lý tài khoản", icon="users", slot=lambda: self.window.show_page("accounts")),
                         button("Lưu proxy", icon="check", slot=self.save_proxy)))
        bl.addWidget(self.proxy_status)
        self.startup_limit_check = Switch(checked=True)
        self.startup_limit_check.clicked.connect(
            lambda on: self.post("/api/settings/startup-limit-check", {"enabled": on},
                                 ok_message="Đã bật tự kiểm tra giới hạn mỗi ngày khi mở app." if on
                                 else "Đã tắt tự kiểm tra giới hạn khi mở app."))
        bl.addWidget(row(label("Tự kiểm tra giới hạn mỗi ngày khi mở app", wrap=False), None, self.startup_limit_check, stretch_end=False))
        bl.addStretch(1)
        grid.addWidget(box, 0, 1)

        # ---- Thư mục + hiệu năng ----
        box, bl = section("Thư mục & hiệu năng")
        self.folder = QLineEdit()
        self.folder.setReadOnly(True)
        bl.addWidget(field("Thư mục lưu video", self.folder))
        bl.addWidget(row(button("Chọn thư mục", icon="folder", slot=lambda: self.post("/api/folder", {}, timeout=320)),
                         button("Mở thư mục", icon="chevron-right", slot=lambda: self.post("/api/open-folder", {}, refresh=False))))
        self.kv_ram = kv_row("RAM máy")
        self.kv_threads = kv_row("Số luồng khuyến nghị")
        self.kv_gpu = kv_row("GPU")
        for w in (self.kv_ram, self.kv_threads, self.kv_gpu):
            bl.addWidget(w)
        self.hardware = label("", "small")
        bl.addWidget(self.hardware)
        # Số tài khoản Muse chạy cùng lúc: 0 = theo máy (khuyến nghị). Chọn cao hơn khuyến nghị thì máy có thể chậm.
        self.max_accounts = QSpinBox()
        self.max_accounts.setRange(0, 20)
        self.max_accounts.setSpecialValueText("Theo máy")
        self.max_accounts.setToolTip("Bao nhiêu tài khoản Muse chạy cùng lúc. «Theo máy» = số khuyến nghị theo RAM / CPU.\n"
                                     "Chọn cao hơn khuyến nghị: chạy được nhiều hơn nhưng máy có thể chậm / Chrome dễ treo.")
        self.max_accounts.editingFinished.connect(self.save_max_accounts)
        bl.addWidget(row(label("Số tài khoản chạy cùng lúc", wrap=False), None, self.max_accounts, stretch_end=False))
        self.max_accounts_note = label("", "small")
        bl.addWidget(self.max_accounts_note)
        self.small_chrome = Switch()
        self.small_chrome.setToolTip("Mỗi tài khoản một cửa sổ nhỏ, xếp đều trên màn hình. Áp dụng cho Chrome mở sau khi đổi.")
        self.small_chrome.clicked.connect(lambda on: self.post(
            "/api/settings/small-chrome", {"enabled": on},
            ok_message="Chrome mở sau sẽ thu nhỏ và xếp ô." if on else "Chrome mở sau sẽ dùng cửa sổ lớn."))
        bl.addWidget(row(label("Cửa sổ Chrome nhỏ, xếp đều màn hình", wrap=False), None, self.small_chrome, stretch_end=False))
        self.gpu = Switch()
        self.gpu.clicked.connect(lambda on: self.post("/api/settings/gpu", {"enabled": on},
                                                      ok_message="Đã bật tăng tốc GPU." if on else "Đã tắt GPU: dùng CPU."))
        bl.addWidget(row(label("Dùng GPU để nâng 4K / ghép video khi có", wrap=False), None, self.gpu, stretch_end=False))
        bl.addStretch(1)
        grid.addWidget(box, 1, 0)

        # ---- Giao diện ----
        self.theme_pill = Pill("", "accent")
        box, bl = section("Giao diện", self.theme_pill)
        bl.addWidget(label("Chế độ hiển thị", "strong"))
        bl.addWidget(label("Thay đổi chủ đề trên toàn ứng dụng.", "muted"))
        self.theme_seg = Segmented([("dark", "Tối"), ("light", "Sáng"), ("system", "Hệ thống")])
        self.theme_seg.changed.connect(self.set_theme)
        self.theme_buttons = self.theme_seg.buttons
        bl.addWidget(row(self.theme_seg))
        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.theme_cards = {}
        for key, name, bg, fg in (("dark", f"{DISPLAY_NAME} dark", "#151a2b", "#f2f3fa"), ("light", f"{DISPLAY_NAME} light", "#ffffff", "#20243a")):
            card_ = QFrame()
            card_.setObjectName("themeCard")
            card_.setStyleSheet(f"QFrame#themeCard {{ background: {bg}; }}")
            card_.setCursor(Qt.PointingHandCursor)
            card_.setFixedHeight(86)
            cl = QVBoxLayout(card_)
            cl.setContentsMargins(12, 12, 12, 10)
            cl.setSpacing(8)
            bar = QFrame()
            bar.setFixedSize(190, 9)
            bar.setStyleSheet("background: #9b7cf6; border-radius: 4px; border: 0;")
            cl.addWidget(bar)
            t = QLabel(name)
            t.setStyleSheet(f"color: {fg}; font-size: 11px; background: transparent; border: 0;")
            cl.addWidget(t)
            block = QFrame()
            block.setFixedHeight(16)
            block.setStyleSheet(f"background: {'#232a40' if key == 'dark' else '#e9ebf3'}; border-radius: 4px; border: 0;")
            cl.addWidget(block)
            card_.mousePressEvent = lambda _e, k=key: self.set_theme(k)
            cards.addWidget(card_, 1)
            self.theme_cards[key] = card_
        bl.addLayout(cards)
        bl.addStretch(1)
        grid.addWidget(box, 1, 1)

        # ---- Cập nhật ----
        self.update_pill = Pill("", "muted")
        box, bl = section("Cập nhật ứng dụng")
        bl.addWidget(row(label(f"{DISPLAY_NAME} Desktop", "strong", wrap=False), None, self.update_pill, stretch_end=False))
        self.update_summary = label("", "muted")
        bl.addWidget(self.update_summary)
        bl.addWidget(note("Dữ liệu, tài khoản và bản quyền vẫn được giữ nguyên khi cập nhật.", "ok", "shield"))
        self.update_check = button("Kiểm tra cập nhật", icon="refresh", slot=self.check_update)
        self.update_install = button("Cập nhật ngay", primary=True, icon="download", slot=self.window.install_update)
        self.whats_new_btn = button("Có gì mới & Hướng dẫn", icon="sparkles",
                                    slot=lambda: self.window.open_whats_new(force=True))
        self.niche_guide_btn = button("Hướng dẫn làm video đa ngách", icon="list",
                                      slot=lambda: self.window.open_niche_guide(force=True))
        self.niche_guide_startup = Switch(checked=True)
        self.niche_guide_startup.clicked.connect(
            lambda on: self.post("/api/settings/niche-guide", {"show_on_startup": on},
                                 ok_message="Đã lưu cài đặt hiện hướng dẫn đa ngách khi mở app."))
        bl.addWidget(self.update_check)
        bl.addWidget(self.update_install)
        bl.addWidget(row(self.niche_guide_btn, self.whats_new_btn))
        bl.addWidget(row(label("Hiện hướng dẫn đa ngách mỗi khi mở app", wrap=False), None,
                         self.niche_guide_startup, stretch_end=False))
        bl.addStretch(1)
        grid.addWidget(box, 2, 0)

        # ---- Hỗ trợ & nhật ký ----
        box, bl = section("Hỗ trợ & nhật ký")
        tile = QFrame()
        tile.setObjectName("sceneRow")
        tl = QHBoxLayout(tile)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(12)
        ic = QLabel()
        ic.setObjectName("statIcon")
        ic.setFixedSize(30, 30)
        ic.setAlignment(Qt.AlignCenter)
        ic.setPixmap(icons.pixmap("message", colors()["accent_fg"], 15))
        tl.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label("Chat hỗ trợ", "strong", wrap=False))
        col.addWidget(label("Câu hỏi thường gặp & hỗ trợ kỹ thuật", "small", wrap=False))
        tl.addLayout(col, 1)
        bl.addWidget(tile)
        bl.addWidget(row(button("Sao chép nhật ký", icon="copy", slot=self.copy_logs),
                         button("Mở thư mục nhật ký", icon="folder", slot=lambda: self.post("/api/logs/open-folder", {}, refresh=False)),
                         button("Mở hỗ trợ", primary=True, icon="help", slot=self.window.open_support)))
        bl.addWidget(label("Nhật ký chỉ gồm phiên bản, cấu hình máy và lỗi tác vụ; không chứa prompt, cookie, mật khẩu hay OTP.", "small"))
        bl.addStretch(1)
        grid.addWidget(box, 2, 1)

        # ---- Agent kiểm duyệt video ----
        self.review_pill = Pill("", "muted")
        box, bl = section("Agent kiểm duyệt video", self.review_pill)
        bl.addWidget(label("Mỗi video Muse vừa tải về được Agent xem 12 khung cắt bằng ffmpeg và đo chuyển động trên máy: đúng các tình "
                           "tiết «1 là … 2 là …» của prompt chưa, đếm số con từng khung, hướng di chuyển và diễn biến có hợp lý không, "
                           "hành động có nhanh, mạnh, liên tục không, có cứng đơ hay lặp lại không. Không đạt thì chỉ ghi điểm và lý do, prompt vẫn giữ là Xong (không tự đưa về Chờ).", "muted"))
        self.review_on = Switch()
        self.review_on.clicked.connect(lambda on: self.save_review({"enabled": on}))
        bl.addWidget(row(label("Bật Agent kiểm duyệt video", wrap=False), None, self.review_on, stretch_end=False))
        self.review_provider = QComboBox()
        for value, name in (("cli", "Claude Code / Codex / Gemini CLI trên máy"), ("claude_cli", "Claude Code"), ("codex_cli", "Codex"),
                            ("gemini_cli", "Gemini CLI"), ("gemini", "Gemini (khóa API)"), ("chatgpt", "ChatGPT (khóa API)"), ("claude", "Claude (khóa API)")):
            self.review_provider.addItem(name, value)
        self.review_provider.activated.connect(lambda _i: self.save_review({"provider": self.review_provider.currentData()}))
        bl.addWidget(field("AI xem video", self.review_provider))
        self.review_score = QSpinBox()
        self.review_score.setRange(0, 100)
        self.review_score.setSuffix(" điểm")
        self.review_score.editingFinished.connect(lambda: self.save_review({"min_score": self.review_score.value()}))
        bl.addWidget(field("Điểm đạt", self.review_score))
        bl.addWidget(label("Prompt đã Xong luôn giữ là Xong. Video chưa đạt chỉ được ghi điểm và lý do ở dòng trạng thái của prompt "
                           "trong Studio; muốn làm lại thì bấm «Tạo lại» (tốn một lượt Muse).", "small"))
        bl.addStretch(1)
        grid.addWidget(box, 3, 0)

        # ---- Ngôn ngữ giao diện & Sản xuất nội dung (VI / EN) ----
        from ..i18n import CONTENT_LANGUAGES, SUPPORTED_UI_LOCALES, i18n, tr
        box, bl = section(tr("settings.lang.title"))
        bl.addWidget(label(tr("settings.lang.desc"), "muted"))
        self.ui_lang_cb = QComboBox()
        for code, name in SUPPORTED_UI_LOCALES:
            self.ui_lang_cb.addItem(name, code)
        ui_idx = self.ui_lang_cb.findData(i18n.locale)
        if ui_idx >= 0:
            self.ui_lang_cb.setCurrentIndex(ui_idx)
        bl.addWidget(field(tr("settings.lang.ui"), self.ui_lang_cb))

        self.content_lang_cbs = {}
        for key, label_key, default_code in (
            ("lang_chat", "settings.lang.chat", "vi"),
            ("lang_script", "settings.lang.script", "vi"),
            ("lang_voice", "settings.lang.voice", "vi"),
            ("lang_image_prompt", "settings.lang.img_prompt", "en"),
            ("lang_video_prompt", "settings.lang.vid_prompt", "en"),
        ):
            cb = QComboBox()
            for code, name in CONTENT_LANGUAGES:
                cb.addItem(name, code)
            idx = cb.findData(default_code)
            if idx >= 0:
                cb.setCurrentIndex(idx)
            self.content_lang_cbs[key] = cb
            bl.addWidget(field(tr(label_key), cb))

        bl.addWidget(row(button("Lưu cài đặt ngôn ngữ", primary=True, icon="languages", slot=self.save_language)))
        bl.addStretch(1)
        grid.addWidget(box, 3, 1)

        # ---- Muse API (KVAPI hoặc Meta Model API) ----
        self.muse_api = {}
        self.mapi_pill = Pill("", "muted")
        box, bl = section("Video & ảnh bằng API (KVAPI / Grok / SangTaoAI / WIBI / Meta)", self.mapi_pill)
        bl.addWidget(label("Tạo video và ảnh Muse bằng khóa API: không mở Chrome, không cần tài khoản Muse, chạy song song được. "
                           "KVAPI: mua lượt (muse-1: video 10 giây = 1 lượt, ảnh 0,5 lượt; muse-2: video 4–30 giây, "
                           "0,2 lượt mỗi giây, ảnh 1 lượt; việc lỗi được hoàn lượt). Grok API (xAI, khóa lấy ở console.x.ai): "
                           "video 1–15 giây, grok-imagine-video-1.5 $0,08/giây, bản lite $0,02/giây, ảnh $0,04. "
                           "SangTaoAI (sangtaoai.pro): Grok Video 1.5 trả bằng Credit, hoặc 0 Credit nếu có gói Grok vô hạn (720p). "
                           "WIBI (wibi.pro): Muse Video 720p 4–30 giây và Muse Image, trả bằng Credit WIBI. "
                           "Meta Model API: trả tiền theo Meta.",
                           "muted"))
        self.mapi_provider = Segmented([("kvapi", "KVAPI"), ("grok", "Grok API (xAI)"), ("sangtao", "SangTaoAI (Grok)"),
                                        ("wibi", "WIBI"), ("meta", "Meta Model API")], "kvapi")
        self.mapi_provider.changed.connect(self.set_mapi_provider)
        bl.addWidget(field("Nhà cung cấp API", self.mapi_provider))
        self.mapi_key = secret_input("Dán API key của nhà cung cấp đang chọn")
        bl.addWidget(field("Khóa API", self.mapi_key))
        self.mapi_model = QComboBox()
        self.mapi_model.addItem("muse-2 — video 4–30 giây theo prompt (0,2 lượt / giây, ảnh 1 lượt)", "muse-2")
        self.mapi_model.addItem("muse-1 — chỉ video 10 giây, rẻ hơn (1 lượt, ảnh 0,5 lượt)", "muse-1")
        self.mapi_model_field = field("Model KVAPI", self.mapi_model)
        bl.addWidget(self.mapi_model_field)
        self.grok_model = QComboBox()
        self.grok_model.addItem("grok-imagine-video-1.5 — đẹp nhất, giữ nhân vật theo ảnh ($0,08 / giây)", "grok-imagine-video-1.5")
        self.grok_model.addItem("grok-imagine-video-1.5-lite — rẻ nhất, KHÔNG nhận ảnh nhân vật ($0,02 / giây)",
                                "grok-imagine-video-1.5-lite")
        self.grok_model.addItem("grok-imagine-video — đời cũ, tối đa 720p ($0,05 / giây)", "grok-imagine-video")
        self.grok_res = QComboBox()
        for res in ("480p", "720p", "1080p"):
            self.grok_res.addItem(res, res)
        self.grok_fields = row(field("Mô hình video Grok", self.grok_model), field("Độ phân giải", self.grok_res))
        bl.addWidget(self.grok_fields)
        self.st_res = QComboBox()
        self.st_res.addItem("720p — 0 Credit khi có gói Grok vô hạn", "720p")
        self.st_res.addItem("480p — rẻ nhất khi trả Credit", "480p")
        self.st_res.addItem("1080p — tính thêm phí nâng nét (không nhận ảnh nhân vật)", "1080p")
        self.st_image = QComboBox()
        self.st_image.addItem("nano-banana-pro — ảnh nhân vật / cảnh", "nano-banana-pro")
        self.st_image.addItem("gpt-image-2", "gpt-image-2")
        self.st_pass = QCheckBox("Dùng gói Grok vô hạn (0 Credit cho video 720p)")
        self.st_fields = row(field("Độ phân giải video", self.st_res), field("Model ảnh tham chiếu", self.st_image),
                             self.st_pass)
        bl.addWidget(self.st_fields)
        self.mapi_base = QLineEdit()
        self.mapi_base.setPlaceholderText("https://muse.careflow-demo.online")
        self.mapi_base_field = field("Địa chỉ KVAPI (để trống = mặc định)", self.mapi_base)
        bl.addWidget(self.mapi_base_field)
        self.mapi_method = Segmented([("browser", "Chạy bằng tài khoản Muse (Chrome)"), ("api", "Chạy bằng API")],
                                     "browser")
        self.mapi_method.changed.connect(self.set_mapi_method)
        bl.addWidget(field("Cách tạo video & ảnh tham chiếu", self.mapi_method))
        self.mapi_threads = QSpinBox()
        self.mapi_threads.setRange(1, 8)
        self.mapi_threads.setValue(2)
        self.mapi_threads.setSuffix(" video cùng lúc")
        bl.addWidget(field("Gửi cùng lúc (chỉ khi chạy bằng API)", self.mapi_threads))
        self.mapi_remove = button("Xóa khóa", danger=True, slot=self.remove_mapi)
        bl.addWidget(row(button("Lưu khóa & cài đặt", primary=True, icon="check", slot=self.save_mapi),
                         button("Kiểm tra khóa & số lượt (miễn phí)", icon="refresh", slot=self.test_mapi), self.mapi_remove))
        self.mapi_status = label("", "small")
        bl.addWidget(self.mapi_status)
        bl.addStretch(1)
        grid.addWidget(box, 4, 0, 1, 2)

        lay.addStretch(1)
        self._veo_mode()

    def save_language(self):
        from ..i18n import i18n, tr
        ui_code = self.ui_lang_cb.currentData() or "vi_VN"
        i18n.set_locale(ui_code)
        payload = {"ui_language": ui_code}
        for k, cb in self.content_lang_cbs.items():
            payload[k] = cb.currentData() or "vi"
        self.post("/api/settings/language", payload, refresh=False, ok_message=tr("settings.lang.saved"))

    def _got_language(self, data):
        if not isinstance(data, dict):
            return
        ui_code = str(data.get("ui_language") or "vi_VN")
        idx = self.ui_lang_cb.findData(ui_code)
        if idx >= 0:
            self.ui_lang_cb.setCurrentIndex(idx)
        for k, cb in self.content_lang_cbs.items():
            cidx = cb.findData(str(data.get(k) or ""))
            if cidx >= 0:
                cb.setCurrentIndex(cidx)

    # ---- hiển thị ----
    def on_show(self):
        super().on_show()
        run_async(lambda: self.api.get("/api/veo"), self._got_veo, lambda _e: None)
        self.load_mapi()
        run_async(lambda: self.api.get("/api/settings/language"), self._got_language, lambda _e: None)
        if self.state:
            self.render(force=True)

    def on_state(self, state):
        super().on_state(state)
        if self.visible_now:
            self.render()

    def _keep(self, w):
        return w.hasFocus()

    def render(self, force=False):
        s = self.state or {}
        self.render_review(force)
        if force or not self._keep(self.proxy):
            self.proxy.setText(s.get("muse_proxy") or "")
        self.proxy_status.setText("Đã lưu. Đóng và mở lại ứng dụng để áp dụng." if s.get("muse_proxy_pending") else
                                  ("Đã cấu hình proxy có xác thực." if s.get("muse_proxy_auth") else "Chrome Muse sẽ dùng proxy đã cấu hình.")
                                  if s.get("muse_proxy_active") else "Đang dùng kết nối hệ thống.")
        self.startup_limit_check.setChecked(s.get("startup_limit_check", True) is not False)
        self.niche_guide_startup.setChecked((s.get("niche_guide") or {}).get("show_on_startup", True) is not False)
        engine = s.get("engine") or {}
        self.folder.setText(engine.get("output_folder") or "Chưa chọn thư mục lưu")
        hw = engine.get("hardware") or {}
        if hw:
            ram = f"RAM {hw.get('ram_gb')} GB" if hw.get("ram_gb") else "RAM ?"
            self.hardware.setText(f"{ram} (còn trống {hw.get('free_gb', '?')} GB) · CPU {hw.get('cores')} nhân · tối đa "
                                  f"{engine.get('max_parallel') or 1} tài khoản chạy cùng lúc. " +
                                  (f"Card đồ họa: {hw['gpu']}." if hw.get("gpu") else
                                   "Không tìm thấy card đồ họa hỗ trợ mã hóa video: nâng 4K / ghép video dùng CPU."))
            self.gpu.setChecked(bool(hw.get("gpu_enabled")))
            self.small_chrome.setChecked(bool(engine.get("small_windows")))
            self.kv_ram.value.setText(f"{hw.get('ram_gb')} GB" if hw.get("ram_gb") else "—")
            recommended = engine.get("recommended_parallel") or engine.get("max_parallel") or 1
            self.kv_threads.value.setText(str(recommended))
            if not self.max_accounts.hasFocus():
                self.max_accounts.blockSignals(True)
                self.max_accounts.setMaximum(int(engine.get("user_parallel_cap") or 20))
                self.max_accounts.setValue(int(engine.get("max_accounts") or 0))
                self.max_accounts.blockSignals(False)
            self.max_accounts_note.setText(self.max_accounts_hint(int(engine.get("max_parallel") or 1), int(recommended)))
            self.kv_gpu.value.setText(str(hw.get("gpu")) if hw.get("gpu") else "Không có · dùng CPU")
            self.gpu.setEnabled(bool(hw.get("gpu")))
        theme = s.get("theme") or "dark"
        self.theme_seg.set_current(theme)
        self.theme_pill.set({"dark": "Dark", "light": "Light", "system": "Hệ thống"}.get(theme, theme), "accent")
        for key, card_ in self.theme_cards.items():
            card_.setProperty("current", key == (self.window.theme_name if theme == "system" else theme))
            card_.style().unpolish(card_)
            card_.style().polish(card_)
        accounts = s.get("accounts") or []
        ready = sum(1 for a in accounts if a.get("state") == "ready" or (a.get("state") == "new" and a.get("health") == "LIVE"))
        busy = sum(1 for a in accounts if a.get("state") in ("busy", "authenticating", "reviewing", "checking"))
        need = sum(1 for a in accounts if a.get("health") in ("LOGIN_REQUIRED", "EXPIRED") or a.get("state") == "attention")
        self.muse_title.setText(f"{len(accounts)} tài khoản Muse")
        self.muse_sub.setText(f"{ready} sẵn sàng · {busy} đang bận · {need} cần kiểm tra" if accounts else "Chưa thêm tài khoản nào")
        self.muse_pill.set("Kết nối" if ready else "Cần kiểm tra" if accounts else "Chưa có", "ok" if ready else "warn" if accounts else "muted")
        u = s.get("update") or {}
        busy = u.get("phase") in ("downloading", "installing")
        self.update_summary.setText(f"Đang dùng v{s.get('app_version')}." + (f" Có bản mới {u.get('latest')}." if u.get("available") else "")
                                    + (f" Lỗi: {u.get('error')}" if u.get("error") else ""))
        self.update_install.setVisible(bool(u.get("available")) and not busy)
        self.update_pill.set("Có bản mới" if u.get("available") else "Lỗi kiểm tra" if u.get("error") else
                             "Mới nhất" if u.get("supported") and u.get("checked_at") else f"v{s.get('app_version')}",
                             "accent" if u.get("available") else "danger" if u.get("error") else "ok" if u.get("checked_at") else "muted")
        self.update_check.setEnabled(not busy and bool(u.get("supported")))

    # ---- Muse API ----
    def _got_mapi(self, data):
        self.muse_api = data or {}
        d = self.muse_api
        method = d.get("method") or "browser"
        self.mapi_method.blockSignals(True)
        self.mapi_method.set_current(method)
        self.mapi_method.blockSignals(False)
        if not self.mapi_threads.hasFocus():
            self.mapi_threads.setValue(int(d.get("threads") or 2))
        provider = d.get("provider") or "kvapi"
        self.mapi_provider.blockSignals(True)
        self.mapi_provider.set_current(provider)
        self.mapi_provider.blockSignals(False)
        kv = provider == "kvapi"
        self.mapi_model_field.setVisible(kv)
        self.mapi_base_field.setVisible(kv)
        self.grok_fields.setVisible(provider == "grok")
        self.st_fields.setVisible(provider == "sangtao")
        self.st_res.setCurrentIndex(max(0, self.st_res.findData(d.get("sangtao_resolution") or "720p")))
        self.st_image.setCurrentIndex(max(0, self.st_image.findData(d.get("sangtao_image_model") or "nano-banana-pro")))
        self.st_pass.setChecked(bool(d.get("sangtao_use_pass")))
        self.grok_model.setCurrentIndex(max(0, self.grok_model.findData(d.get("grok_model") or "grok-imagine-video-1.5")))
        self.grok_res.setCurrentIndex(max(0, self.grok_res.findData(d.get("grok_resolution") or "720p")))
        self.mapi_model.setCurrentIndex(max(0, self.mapi_model.findData(d.get("model") or "muse-2")))
        if not self.mapi_base.hasFocus():
            base = d.get("base") or ""
            self.mapi_base.setText("" if base == d.get("default_base") else base)
        checked = d.get("checked") or {}
        self.mapi_remove.setVisible(bool(d.get("configured")) and d.get("source") != "environment")
        if not d.get("configured"):
            self.mapi_pill.set("Chưa có khóa", "muted")
        elif method == "api":
            self.mapi_pill.set("Đang chạy bằng API", "ok")
        else:
            self.mapi_pill.set("Đã có khóa", "accent")
        lines = []
        if d.get("configured"):
            lines.append("Đã lưu khóa (mã hóa trên máy)" if d.get("source") == "local" else "Đang dùng khóa từ biến môi trường")
            if checked.get("ok"):
                bal = checked.get("balance") or {}
                left = [f"{name} {bal[k]}" for k, name in (("remaining_videos", "video muse-1"),
                                                            ("remaining_videos_muse2", "video muse-2"),
                                                            ("remaining_images", "ảnh muse-1"),
                                                            ("remaining_images_muse2", "ảnh muse-2")) if bal.get(k) is not None]
                if bal.get("credits") is not None:
                    left.append(f"còn {bal['credits']:,} Credit".replace(",", "."))
                if bal.get("pass_threads"):
                    left.append(f"gói Grok vô hạn {bal['pass_threads']} luồng, còn {bal.get('pass_hours')} giờ")
                if bal.get("name") or bal.get("redacted_api_key"):
                    left.append(f"khóa {bal.get('name') or bal.get('redacted_api_key')} (xem số dư ở console.x.ai › Billing)")
                lines.append("Kiểm tra khóa: dùng được" + (" · " + ", ".join(left) if left else "")
                             + (f" · gói {bal['tier_name']}" if bal.get("tier_name") else ""))
            elif checked.get("error"):
                lines.append("Kiểm tra khóa lỗi: " + str(checked["error"]))
            else:
                lines.append("Chưa kiểm tra khóa — bấm «Kiểm tra khóa»")
        else:
            lines.append("Chưa có khóa: hàng đợi đang chờ khóa, không tự dùng tài khoản Muse." if method == "api" else
                         "Chưa có khóa: tool vẫn chạy bằng tài khoản Muse như cũ.")
        if method == "api":
            lines.append(f"KVAPI · model {d.get('model')}" if kv else
                         f"Grok · {d.get('grok_model')} · {d.get('grok_resolution')}" if provider == "grok" else
                         f"SangTaoAI · {d.get('sangtao_video_model') or 'grok-imagine-video-1.5'} · {d.get('sangtao_resolution')}"
                         + (" · gói vô hạn" if d.get("sangtao_use_pass") else " · trả Credit") if provider == "sangtao" else
                         "WIBI · Muse Video · 720p · 4–30 giây · Muse Image" if provider == "wibi" else
                         f"Meta · video {d.get('video_model')} · ảnh {d.get('image_model')}")
        self.mapi_status.setText(" · ".join(lines))

    def _pname(self):
        return self.muse_api.get("provider_name") or "nhà cung cấp API"

    def load_mapi(self):
        run_async(lambda: self.api.get("/api/muse-api"), self._got_mapi, lambda _e: None)

    def set_mapi_provider(self, provider):
        self.call(lambda: self.api.post("/api/muse-api", {"provider": provider}), self._got_mapi,
                  {"kvapi": "Đã chọn KVAPI.", "grok": "Đã chọn Grok API (xAI) — dán khóa xai-… rồi bấm Lưu.",
                   "wibi": "Đã chọn WIBI — dán API key từ console.wibi.pro/api rồi bấm Lưu.",
                   "sangtao": "Đã chọn SangTaoAI — dán API key của sangtaoai.pro rồi bấm Lưu."}.get(
                      provider, "Đã chọn Meta Model API."), refresh=False,
                  on_error=lambda e: (self.toast(e, True), self.load_mapi()))

    def save_mapi(self):
        body = {"threads": self.mapi_threads.value(), "provider": self.mapi_provider.current()}
        if body["provider"] == "kvapi":
            body["model"] = self.mapi_model.currentData()
            body["base"] = self.mapi_base.text().strip()
        elif body["provider"] == "grok":
            body["grok_model"] = self.grok_model.currentData()
            body["grok_resolution"] = self.grok_res.currentData()
        elif body["provider"] == "sangtao":
            body["sangtao_resolution"] = self.st_res.currentData()
            body["sangtao_image_model"] = self.st_image.currentData()
            body["sangtao_use_pass"] = self.st_pass.isChecked()
        key = self.mapi_key.text().strip()
        if key:
            body["key"] = key
        self.call(lambda: self.api.post("/api/muse-api", body), lambda d: (self.mapi_key.clear(), self._got_mapi(d)),
                  f"Đã lưu khóa {self._pname()}." if key else "Đã lưu số video gửi cùng lúc.", refresh=False)

    def test_mapi(self):
        body = {"test": True}
        key = self.mapi_key.text().strip()
        if key:
            body["key"] = key
        self.call(lambda: self.api.post("/api/muse-api", body), lambda d: (self.mapi_key.clear(), self._got_mapi(d)),
                  f"Khóa {self._pname()} dùng được.", refresh=False,
                  on_error=lambda e: (self.toast(e, True), self.load_mapi()))  # khóa vẫn được lưu: hiện đúng trạng thái

    def set_mapi_method(self, method):
        if method == (self.muse_api.get("method") or "browser"):
            return
        provider = self.muse_api.get("provider") or "kvapi"
        cost = ("TRỪ LƯỢT KVAPI (muse-2: 0,2 lượt mỗi giây video, ví dụ video 10 giây = 2 lượt; muse-1: 1 lượt / video 10 giây; "
                "việc lỗi được hoàn lượt)" if provider == "kvapi" else
                "TRỪ TIỀN thật vào tài khoản xAI (grok-imagine-video-1.5: $0,08 mỗi giây, video 10 giây = $0,80; bản lite "
                "$0,02 mỗi giây; ảnh $0,04; prompt bị chặn kiểm duyệt vẫn bị tính tiền)" if provider == "grok" else
                "TRỪ CREDIT ở sangtaoai.pro (Grok Video 1.5 khoảng 257–360 Credit / video tùy độ phân giải; 0 Credit cho 720p nếu "
                "bật gói Grok vô hạn; đơn lỗi được hoàn tiền)" if provider == "sangtao" else
                "TRỪ CREDIT WIBI (xem giá và số dư ở console.wibi.pro)" if provider == "wibi" else
                "TRỪ TIỀN thật vào tài khoản Meta Model API (khoảng $0,08 mỗi giây video, ví dụ video 10 giây ≈ $0,80)")
        if method == "api" and not confirm(self, f"Chạy bằng API: mỗi video và ảnh tham chiếu bị {cost}. "
                                                 "Tài khoản Muse / Chrome sẽ không dùng cho tới khi chuyển lại. Tiếp tục?",
                                           "Chạy bằng API"):
            self.mapi_method.set_current("browser")
            return
        def failed(err):
            self.toast(err, True)
            self.load_mapi()  # không chuyển được (vd chưa có khóa): trả nút về đúng trạng thái
        self.call(lambda: self.api.post("/api/muse-api", {"method": method}), self._got_mapi,
                  f"Đã chuyển sang chạy bằng {self._pname()}." if method == "api" else "Đã chuyển về chạy bằng tài khoản Muse.",
                  refresh=False, on_error=failed)

    def remove_mapi(self):
        if not confirm(self, f"Xóa khóa {self._pname()} đã lưu trên máy này? Tool sẽ quay về chạy bằng tài khoản Muse."):
            return
        self.call(lambda: self.api.post("/api/muse-api", {"remove": True}), self._got_mapi, f"Đã xóa khóa {self._pname()}.",
                  refresh=False)

    # ---- Veo ----
    def _got_veo(self, data):
        self.veo = data or {}
        method = self.veo.get("method") or "chrome"
        self.veo_method.blockSignals(True)
        self.veo_method.setCurrentIndex(max(0, self.veo_method.findData(method)))
        self.veo_method.blockSignals(False)
        self._veo_mode()
        self.veo_pill.set("Đã cấu hình" if method == "api" and self.veo.get("api_configured") else
                          "Chưa có API key" if method == "api" else "Google Flow", "ok" if method == "api" and self.veo.get("api_configured")
                          else "warn" if method == "api" else "accent")
        self.veo_status.setText(("Đã có API key Google" if self.veo.get("api_configured") else "Chưa có API key Google")
                                if method == "api" else (self.veo.get("flow_status") or ""))

    def _veo_mode(self, *_):
        api_mode = self.veo_method.currentData() == "api"
        self.veo_key_field.setVisible(api_mode)
        self.veo_remove.setVisible(api_mode)
        self.veo_login.setVisible(not api_mode)

    def save_review(self, body):
        self.post("/api/video-review/settings", {"settings": body})

    def render_review(self, force=False):
        r = (self.state or {}).get("video_review") or {}
        self.review_pill.set("Đang bật" if r.get("enabled") else "Đang tắt", "ok" if r.get("enabled") else "muted")
        self.review_on.setChecked(bool(r.get("enabled")))
        if force or not self._keep(self.review_provider):
            self.review_provider.setCurrentIndex(max(0, self.review_provider.findData(r.get("provider") or "cli")))
        if force or not self._keep(self.review_score):
            self.review_score.setValue(int(r.get("min_score", 70)))

    @staticmethod
    def max_accounts_hint(current, recommended):
        text = f"Đang chạy tối đa {current} tài khoản cùng lúc (máy này khuyến nghị {recommended})."
        if current > recommended:
            text += " Cao hơn khuyến nghị: nếu máy chậm hoặc Chrome treo, hạ số này xuống."
        return text

    def save_max_accounts(self):
        value = self.max_accounts.value()
        message = ("Đã để số tài khoản chạy cùng lúc theo máy." if value == 0
                   else f"Đã cho {value} tài khoản chạy cùng lúc — áp dụng ngay, kể cả khi bộ chạy đang bật.")
        self.post("/api/settings/max-accounts", {"value": value}, ok_message=message)

    def set_theme(self, value):
        self.post("/api/settings/theme", {"theme": value})

    def save_veo(self):
        body = {"method": self.veo_method.currentData(), "key": self.veo_key.text().strip()}
        self.call(lambda: self.api.post("/api/veo/settings", body),
                  lambda _r: (self.veo_key.clear(), run_async(lambda: self.api.get("/api/veo"), self._got_veo)),
                  "Đã lưu cài đặt Veo.", refresh=False)

    def remove_veo(self):
        if not confirm(self, "Xóa khóa Google (Veo) đã lưu trên máy này?\n"
                             "Sau khi xóa phải nhập lại khóa mới tạo được video Veo."):
            return
        body = {"method": self.veo_method.currentData(), "remove": True}
        self.call(lambda: self.api.post("/api/veo/settings", body),
                  lambda _r: (self.veo_key.clear(), run_async(lambda: self.api.get("/api/veo"), self._got_veo)),
                  "Đã xóa khóa Google đã lưu.", refresh=False)

    # ---- khác ----
    def save_proxy(self):
        value = self.proxy.text().strip()
        self.post("/api/settings/muse-proxy", {"proxy": value}, done=lambda _r: self.proxy.clear(),
                  ok_message="Đã lưu proxy. Đóng và mở lại ứng dụng để áp dụng.")

    def copy_logs(self):
        def done(d):
            QApplication.clipboard().setText(d.get("text") or "")
            self.toast("Đã sao chép nhật ký lỗi. Dán (Ctrl+V) gửi cho hỗ trợ.")
        self.call(lambda: self.api.get("/api/logs"), done, refresh=False)

    def check_update(self):
        self.post("/api/update/check", {}, ok_message=lambda r: (
            f"Có bản mới {r['update']['latest']}." if r.get("update", {}).get("available") else
            r.get("update", {}).get("error") or "Bạn đang dùng bản mới nhất."))
