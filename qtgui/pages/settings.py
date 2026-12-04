"""Cài đặt (settingsView): Veo, Gemini API, viết prompt, proxy Muse, thư mục, GPU, giao diện, nhật ký, cập nhật.

Ô API key là kiểu mật khẩu; key KHÔNG BAO GIỜ được đọc lại từ backend (backend chỉ trả configured/source).
"""
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFormLayout, QLineEdit, QPushButton,
                               QRadioButton, QSpinBox)

from ..api import run_async
from ..base import Page, scroll_page
from ..widgets import button, card, label, row

THINKING = [("", "Mặc định"), ("low", "Thấp"), ("medium", "Trung bình"), ("high", "Cao")]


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
        self.models = []
        self.veo = {}
        lay = scroll_page(self)
        lay.addWidget(label("Cài đặt", "h1"))

        # ---- Veo 3 ----
        box, bl = card()
        bl.addWidget(label("Veo 3", "h2"))
        form = self.veo_form = QFormLayout()
        self.veo_method = QComboBox()
        self.veo_method.addItem("Google Flow trên Chrome", "chrome")
        self.veo_method.addItem("API key Google", "api")
        self.veo_method.currentIndexChanged.connect(self._veo_mode)
        self.veo_key = secret_input("Dán API key Google (chỉ khi dùng API)")
        self.veo_status = label("", "muted")
        form.addRow("Cách tạo", self.veo_method)
        form.addRow("API key", self.veo_key)
        bl.addLayout(form)
        self.veo_login = button("Đăng nhập Google Flow (mở Chrome)", slot=lambda: self.post("/api/veo/login", {}, refresh=False))
        bl.addWidget(row(self.veo_login, button("Lưu", primary=True, slot=self.save_veo),
                         button("Xóa khóa đã lưu", danger=True, slot=self.remove_veo)))
        bl.addWidget(self.veo_status)
        lay.addWidget(box)

        # ---- Gemini API ----
        box, bl = card()
        self.gemini_badge = label("", "muted", wrap=False)
        bl.addWidget(row(label("Gemini API", "h2", wrap=False), None, self.gemini_badge, stretch_end=False))
        form = QFormLayout()
        self.gemini_key = secret_input("Dán API key Gemini")
        self.gemini_state = label("", "muted")
        self.gemini_model = QComboBox()
        self.gemini_model.activated.connect(lambda _i: self.save_api("gemini", {"model": self.gemini_model.currentData()},
                                                                      "Đã chọn model " + str(self.gemini_model.currentData())))
        self.gemini_thinking = QComboBox()
        for v, t in THINKING:
            self.gemini_thinking.addItem(t, v)
        self.gemini_thinking.activated.connect(lambda _i: self.save_api("gemini", {"thinking": self.gemini_thinking.currentData()},
                                                                         "Đã lưu mức suy nghĩ."))
        self.gemini_rpm = QSpinBox()
        self.gemini_rpm.setRange(0, 1000)
        self.gemini_rpm.setSpecialValueText("Không giới hạn")
        self.gemini_rpm.editingFinished.connect(self._save_rpm)
        form.addRow("API key", self.gemini_key)
        form.addRow("", self.gemini_state)
        form.addRow("Model", self.gemini_model)
        form.addRow("Mức suy nghĩ", self.gemini_thinking)
        form.addRow("Yêu cầu / phút", self.gemini_rpm)
        bl.addLayout(form)
        self.gemini_test = button("Kiểm tra key", slot=self.test_api)
        self.gemini_models_btn = button("Tải danh sách model", slot=lambda: self.load_models(False))
        self.gemini_remove = button("Xóa API key", danger=True, slot=lambda: self.save_api(
            "gemini", {"remove": True, "mode": "web"}, "Đã xóa API key."))
        bl.addWidget(row(button("Lưu API key", primary=True, slot=self.save_key), self.gemini_test, self.gemini_models_btn,
                         self.gemini_remove, button("Cách lấy API key", slot=lambda: self.post("/api/gemini-api/key-page", {}, refresh=False))))
        lay.addWidget(box)

        # ---- Viết prompt tiếng Anh ----
        box, bl = card()
        self.chatgpt_badge = label("", "muted", wrap=False)
        bl.addWidget(row(label("Viết prompt tiếng Anh", "h2", wrap=False), None, self.chatgpt_badge, stretch_end=False))
        self.provider_group = QButtonGroup(self)
        self.p_openai = QRadioButton("ChatGPT")
        self.p_gemini = QRadioButton("Gemini API")
        for r, v in ((self.p_openai, "openai"), (self.p_gemini, "gemini")):
            self.provider_group.addButton(r)
            r.clicked.connect(lambda _=False, v=v: self.set_provider(v))
        bl.addWidget(row(self.p_openai, self.p_gemini))
        form = QFormLayout()
        self.chatgpt_model = QLineEdit()
        self.chatgpt_model.setMaxLength(40)
        self.chatgpt_model.editingFinished.connect(
            lambda: self.post("/api/content/chatgpt-settings", {"model": self.chatgpt_model.text().strip()}))
        form.addRow("Model ChatGPT trên web", self.chatgpt_model)
        bl.addLayout(form)
        bl.addWidget(row(button("Đăng nhập ChatGPT (mở Chrome)", slot=lambda: self.post(
            "/api/content/web-login", {"engine": "chatgpt"},
            ok_message="Đã mở Chrome. Đăng nhập ChatGPT, thấy ô nhắn tin thì đóng hẳn cửa sổ đó."))))
        lay.addWidget(box)

        # ---- Proxy Muse ----
        box, bl = card()
        bl.addWidget(label("Proxy cho Muse", "h2"))
        self.proxy = QLineEdit()
        self.proxy.setPlaceholderText("http://host:cổng hoặc http://user:mật-khẩu@host:cổng (để trống = kết nối hệ thống)")
        self.proxy_status = label("", "muted")
        bl.addWidget(row(self.proxy, button("Lưu proxy", slot=self.save_proxy), stretch_end=False))
        bl.addWidget(self.proxy_status)
        lay.addWidget(box)

        # ---- Thư mục + máy ----
        box, bl = card()
        bl.addWidget(label("Thư mục lưu video", "h2"))
        self.folder = label("", "muted")
        bl.addWidget(row(self.folder, button("Chọn thư mục", slot=lambda: self.post("/api/folder", {})),
                         button("Mở thư mục", slot=lambda: self.post("/api/open-folder", {}, refresh=False))))
        bl.addWidget(label("Cấu hình máy & GPU", "h2"))
        self.hardware = label("", "muted")
        self.gpu = QCheckBox("Dùng card đồ họa (GPU) để nâng 4K / ghép video")
        self.gpu.clicked.connect(lambda on: self.post("/api/settings/gpu", {"enabled": on},
                                                      ok_message="Đã bật tăng tốc GPU." if on else "Đã tắt GPU: dùng CPU."))
        bl.addWidget(self.hardware)
        bl.addWidget(self.gpu)
        lay.addWidget(box)

        # ---- Giao diện, nhật ký, cập nhật ----
        box, bl = card()
        bl.addWidget(label("Giao diện", "h2"))
        self.theme_group = QButtonGroup(self)
        themes = []
        for v, t in (("dark", "Tối"), ("light", "Sáng"), ("system", "Theo hệ thống")):
            b = QPushButton(t)
            b.setCheckable(True)
            b.setProperty("tab", True)
            b.clicked.connect(lambda _=False, v=v: self.post("/api/settings/theme", {"theme": v}))
            self.theme_group.addButton(b)
            b.setObjectName("theme-" + v)
            themes.append(b)
        self.theme_buttons = dict(zip(("dark", "light", "system"), themes))
        bl.addWidget(row(*themes))
        bl.addWidget(label("Nhật ký lỗi", "h2"))
        bl.addWidget(row(button("Sao chép nhật ký", slot=self.copy_logs),
                         button("Mở thư mục nhật ký", slot=lambda: self.post("/api/logs/open-folder", {}, refresh=False))))
        bl.addWidget(label("Cập nhật app", "h2"))
        self.update_summary = label("", "muted")
        self.update_check = button("Kiểm tra bản mới", slot=self.check_update)
        self.update_install = button("Cập nhật ngay", primary=True, slot=self.window.install_update)
        bl.addWidget(self.update_summary)
        bl.addWidget(row(self.update_check, self.update_install))
        lay.addWidget(box)
        lay.addStretch(1)
        self._veo_mode()

    # ---- hiển thị ----
    def on_show(self):
        super().on_show()
        run_async(lambda: self.api.get("/api/veo"), self._got_veo, lambda _e: None)
        if self.state and (self.state.get("content") or {}).get("api", {}).get("configured"):
            self.load_models(True)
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
        content = s.get("content") or {}
        g = content.get("api") or {}
        self.gemini_badge.setText(f"✓ Gemini API · {g.get('model')}" if g.get("mode") == "api" else "Chưa có API key")
        self.gemini_state.setText(("✓ Đang dùng khóa từ biến môi trường" if g.get("source") == "environment" else
                                   "✓ Đã lưu API key (mã hóa trên máy)") if g.get("configured") else "Chưa có API key")
        for w in (self.gemini_test, self.gemini_models_btn, self.gemini_model):
            w.setEnabled(bool(g.get("configured")))
        self.gemini_remove.setVisible(bool(g.get("configured")))
        options = list(self.models)
        if g.get("model") and not any(m.get("id") == g.get("model") for m in options):
            options.insert(0, {"id": g.get("model"), "name": g.get("model")})
        if force or not self._keep(self.gemini_model):
            self.gemini_model.clear()
            for m in options:
                self.gemini_model.addItem(m.get("name") + (f" · {m['id']}" if m.get("name") != m.get("id") else ""), m.get("id"))
            self.gemini_model.setCurrentIndex(max(0, self.gemini_model.findData(g.get("model"))))
        if force or not self._keep(self.gemini_thinking):
            self.gemini_thinking.setCurrentIndex(max(0, self.gemini_thinking.findData(g.get("thinking") or "")))
        if force or not self._keep(self.gemini_rpm):
            self.gemini_rpm.setValue(int(g.get("rpm") or 0))
        chat = content.get("chatgpt_api") or {}
        gem = chat.get("provider") == "gemini"
        (self.p_gemini if gem else self.p_openai).setChecked(True)
        self.chatgpt_badge.setText((f"✓ Viết prompt bằng Gemini API · {g.get('model')}" if g.get("configured") else
                                    "Chưa có API key Gemini") if gem else "Viết prompt bằng ChatGPT")
        if force or not self._keep(self.chatgpt_model):
            self.chatgpt_model.setText((content.get("chatgpt") or {}).get("model") or "")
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
            self.gpu.setEnabled(bool(hw.get("gpu")))
        theme = s.get("theme") or "dark"
        if theme in self.theme_buttons:
            self.theme_buttons[theme].setChecked(True)
        u = s.get("update") or {}
        busy = u.get("phase") in ("downloading", "installing")
        self.update_summary.setText(f"Đang dùng v{s.get('app_version')}." + (f" Có bản mới {u.get('latest')}." if u.get("available") else "")
                                    + (f" Lỗi: {u.get('error')}" if u.get("error") else ""))
        self.update_install.setVisible(bool(u.get("available")) and not busy)
        self.update_check.setEnabled(not busy and bool(u.get("supported")))

    # ---- Veo ----
    def _got_veo(self, data):
        self.veo = data or {}
        method = self.veo.get("method") or "chrome"
        self.veo_method.blockSignals(True)
        self.veo_method.setCurrentIndex(max(0, self.veo_method.findData(method)))
        self.veo_method.blockSignals(False)
        self._veo_mode()
        self.veo_status.setText(("Đã có API key Google" if self.veo.get("api_configured") else "Chưa có API key Google")
                                if method == "api" else (self.veo.get("flow_status") or ""))

    def _veo_mode(self, *_):
        api_mode = self.veo_method.currentData() == "api"
        self.veo_form.setRowVisible(self.veo_key, api_mode)
        self.veo_login.setVisible(not api_mode)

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

    # ---- Gemini ----
    def save_api(self, engine, body, message=None):
        self.post(f"/api/{engine}-api/settings", body, ok_message=message)

    def save_key(self):
        value = self.gemini_key.text().strip()
        if not value:
            return self.toast("Dán API key trước.", True)
        self.gemini_key.clear()  # không giữ key trong ô sau khi gửi
        self.post("/api/gemini-api/settings", {"key": value, "mode": "api"}, done=lambda _r: self.load_models(True),
                  ok_message="Đã lưu API key. Phân tích video sẽ dùng Gemini API.")

    def _save_rpm(self):
        v = self.gemini_rpm.value()
        self.save_api("gemini", {"rpm": v}, f"Tool sẽ gửi tối đa {v} yêu cầu mỗi phút." if v else "Không giới hạn số yêu cầu mỗi phút.")

    def test_api(self):
        self.gemini_state.setText("Đang gửi câu hỏi thử…")
        self.post("/api/gemini-api/test", {}, ok_message=lambda r: f"API key hoạt động · model {r.get('model')} trả lời: {r.get('answer')}")

    def load_models(self, quiet):
        def done(r):
            self.models = r.get("models") or []
            self.render(force=True)
            if not quiet:
                self.toast(f"API key dùng được {len(self.models)} model.")
        run_async(lambda: self.api.post("/api/gemini-api/models", {}), done, (lambda _e: None) if quiet else (lambda e: self.toast(e, True)))

    def set_provider(self, value):
        g = ((self.state or {}).get("content") or {}).get("api") or {}
        if value == "gemini" and not g.get("configured"):
            self.render(force=True)
            return self.toast("Nhập API key Gemini ở thẻ Gemini API trước.", True)
        self.post("/api/chatgpt-api/settings", {"provider": value}, ok_message=(
            "Viết và kiểm duyệt prompt sẽ dùng Gemini API." if value == "gemini" else "Viết và kiểm duyệt prompt sẽ dùng ChatGPT."))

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
