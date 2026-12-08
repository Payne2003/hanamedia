"""Cài đặt (settingsView): Veo, Gemini API, viết prompt, proxy Muse, thư mục, GPU, giao diện, nhật ký, cập nhật.

Ô API key là kiểu mật khẩu; key KHÔNG BAO GIỜ được đọc lại từ backend (backend chỉ trả configured/source).
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QSpinBox, QVBoxLayout)

from runner.paths import DISPLAY_NAME
from .. import icons
from ..api import run_async
from ..base import Page, scroll_page
from ..widgets import Pill, Segmented, Switch, button, colors, field, kv_row, label, note, page_header, row, section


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
                         button("Lưu proxy", icon="check", slot=self.save_proxy),
                         button("Mở Proxy Store", icon="globe", slot=lambda: self.window.show_page("proxy"),
                                tip="Quản lý nhiều proxy, kiểm tra kết nối, mua proxy")))
        bl.addWidget(self.proxy_status)
        bl.addStretch(1)
        grid.addWidget(box, 0, 1)

        # ---- Thư mục + hiệu năng ----
        box, bl = section("Thư mục & hiệu năng")
        self.folder = QLineEdit()
        self.folder.setReadOnly(True)
        bl.addWidget(field("Thư mục lưu video", self.folder))
        bl.addWidget(row(button("Chọn thư mục", icon="folder", slot=lambda: self.post("/api/folder", {})),
                         button("Mở thư mục", icon="chevron-right", slot=lambda: self.post("/api/open-folder", {}, refresh=False))))
        self.kv_ram = kv_row("RAM máy")
        self.kv_threads = kv_row("Số luồng khuyến nghị")
        self.kv_gpu = kv_row("GPU")
        for w in (self.kv_ram, self.kv_threads, self.kv_gpu):
            bl.addWidget(w)
        self.hardware = label("", "small")
        bl.addWidget(self.hardware)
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
        bl.addWidget(self.update_check)
        bl.addWidget(self.update_install)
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
                           "hành động có nhanh, mạnh, liên tục không, có cứng đơ hay lặp lại không. Không đạt thì tự yêu cầu Muse tạo lại (video cũ vẫn giữ trong thư mục lưu).", "muted"))
        self.review_on = Switch()
        self.review_on.clicked.connect(lambda on: self.save_review({"enabled": on}))
        bl.addWidget(row(label("Bật Agent kiểm duyệt video", wrap=False), None, self.review_on, stretch_end=False))
        self.review_provider = QComboBox()
        for value, name in (("cli", "Claude Code / Codex trên máy"), ("claude_cli", "Claude Code"), ("codex_cli", "Codex"),
                            ("gemini", "Gemini (khóa API)"), ("chatgpt", "ChatGPT (khóa API)"), ("claude", "Claude (khóa API)")):
            self.review_provider.addItem(name, value)
        self.review_provider.activated.connect(lambda _i: self.save_review({"provider": self.review_provider.currentData()}))
        bl.addWidget(field("AI xem video", self.review_provider))
        self.review_retry = Switch()
        self.review_retry.clicked.connect(lambda on: self.save_review({"auto_retry": on}))
        bl.addWidget(row(label("Không đạt thì tự tạo lại", wrap=False), None, self.review_retry, stretch_end=False))
        self.review_max = QSpinBox()
        self.review_max.setRange(0, 5)
        self.review_max.setSuffix(" lần / prompt")
        self.review_max.editingFinished.connect(lambda: self.save_review({"max_retries": self.review_max.value()}))
        self.review_score = QSpinBox()
        self.review_score.setRange(0, 100)
        self.review_score.setSuffix(" điểm")
        self.review_score.editingFinished.connect(lambda: self.save_review({"min_score": self.review_score.value()}))
        bl.addWidget(row(field("Tạo lại tối đa", self.review_max), field("Điểm đạt", self.review_score)))
        bl.addWidget(label("Mỗi lần tạo lại tốn một lượt Muse. Kết quả hiện ở dòng trạng thái của từng prompt trong Studio.", "small"))
        bl.addStretch(1)
        grid.addWidget(box, 3, 0)
        lay.addStretch(1)
        self._veo_mode()

    # ---- hiển thị ----
    def on_show(self):
        super().on_show()
        run_async(lambda: self.api.get("/api/veo"), self._got_veo, lambda _e: None)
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
            self.kv_ram.value.setText(f"{hw.get('ram_gb')} GB" if hw.get("ram_gb") else "—")
            self.kv_threads.value.setText(str(engine.get("max_parallel") or 1))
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
        self.review_retry.setChecked(bool(r.get("auto_retry", True)))
        if force or not self._keep(self.review_provider):
            self.review_provider.setCurrentIndex(max(0, self.review_provider.findData(r.get("provider") or "cli")))
        if force or not self._keep(self.review_max):
            self.review_max.setValue(int(r.get("max_retries", 2)))
        if force or not self._keep(self.review_score):
            self.review_score.setValue(int(r.get("min_score", 70)))

    def set_theme(self, value):
        self.post("/api/settings/theme", {"theme": value})

    def save_veo(self):
        body = {"method": self.veo_method.currentData(), "key": self.veo_key.text().strip()}
        self.call(lambda: self.api.post("/api/veo/settings", body),
                  lambda _r: (self.veo_key.clear(), run_async(lambda: self.api.get("/api/veo"), self._got_veo)),
                  "Đã lưu cài đặt Veo.", refresh=False)

    def remove_veo(self):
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
