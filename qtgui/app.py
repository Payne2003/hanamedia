"""Cửa sổ chính Qt: menu trái, các trang, banner bản quyền/cập nhật, toast, theme."""
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from . import theme
from .api import ApiClient, run_async
from .widgets import Toast, button

ROLE_NAMES = {"super_admin": "Super Admin", "admin": "Admin", "manager": "Manager", "user": "User", "viewer": "Viewer"}


def page_classes():
    from .pages.studio import StudioPage
    from .pages.agents import AgentsPage
    from .pages.media import MediaPage
    from .pages.accounts import AccountsPage
    from .pages.skills import SkillsPage
    from .pages.license import LicensePage
    from .pages.settings import SettingsPage
    from .pages.voice import VoicePage
    return [StudioPage, AgentsPage, VoicePage, MediaPage, AccountsPage, SkillsPage, LicensePage, SettingsPage]


class MainWindow(QMainWindow):
    def __init__(self, api, title="HANA MEDIA", icon=None):
        super().__init__()
        self.api = api
        self.state = None
        self.features = {}
        self.theme_name = None
        self._refreshing = False
        self._gate_shown = False
        self._last_note = None
        self.setWindowTitle(title)
        if icon:
            self.setWindowIcon(QIcon(icon))
        self.resize(1360, 900)
        self.setMinimumSize(960, 640)

        root = QWidget()
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.setCentralWidget(root)

        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(232)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 10, 10, 10)
        sl.setSpacing(3)
        brand = QLabel("HANA MEDIA")
        brand.setObjectName("brand")
        sl.addWidget(brand)
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        self.nav_buttons = {}

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        self.update_banner = self._banner(bl, "⟳ Cập nhật ngay", self.install_update)
        self.license_banner = self._banner(bl, "Mở trang Bản quyền", lambda: self.show_page("license"))
        self.stack = QStackedWidget()
        bl.addWidget(self.stack, 1)

        self.pages = {}
        for cls in page_classes():
            page = cls(self)
            self.pages[page.key] = page
            self.stack.addWidget(page)
            b = QPushButton(page.title.replace("&", "&&"))
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=page.key: self.show_page(k))
            self.nav.addButton(b)
            self.nav_buttons[page.key] = b
            sl.addWidget(b)
        sl.addStretch(1)
        self.role_label = QLabel()
        self.role_label.setObjectName("muted")
        self.connection = QLabel("● Đang kết nối bộ chạy…")
        self.connection.setObjectName("muted")
        self.version = QLabel()
        self.version.setObjectName("muted")
        for w in (self.role_label, self.connection, self.version):
            w.setWordWrap(True)
            sl.addWidget(w)
        lay.addWidget(side)
        lay.addWidget(body, 1)

        self._toast = Toast(root)
        self.current = None
        self.apply_theme("dark")
        self.show_page("studio")

        self.timer = QTimer(self, interval=2000, timeout=self.refresh)  # như setInterval(refresh,2000)
        self.timer.start()
        self.feature_timer = QTimer(self, interval=30000, timeout=self.load_features)
        self.feature_timer.start()
        self.refresh()
        self.load_features()

    def _banner(self, layout, text, slot):
        frame = QFrame()
        frame.setObjectName("banner")
        fl = QHBoxLayout(frame)
        fl.setContentsMargins(12, 6, 12, 6)
        frame.label = QLabel()
        frame.label.setWordWrap(True)
        frame.button = button(text, primary=True, slot=slot)
        fl.addWidget(frame.label, 1)
        fl.addWidget(frame.button)
        frame.hide()
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(12, 8, 12, 0)
        wl.addWidget(frame)
        layout.addWidget(wrap)
        frame.wrap = wrap
        wrap.hide()
        return frame

    @staticmethod
    def _set_banner(frame, visible, text=""):
        frame.label.setText(text)
        frame.setVisible(visible)
        frame.wrap.setVisible(visible)

    def toast(self, message, error=False):
        self._toast.show_message(message, error)

    def apply_theme(self, name):
        name = "light" if name == "light" else "dark"
        if name != self.theme_name:
            self.theme_name = name
            QApplication.instance().setStyleSheet(theme.stylesheet(name))

    def show_page(self, key):
        if key not in self.pages:
            return
        if self.current and self.current is not self.pages[key]:
            self.current.on_hide()
        self.current = self.pages[key]
        self.stack.setCurrentWidget(self.current)
        self.nav_buttons[key].setChecked(True)
        self.current.on_show()

    # ---- trạng thái chung ----
    def refresh(self):
        if self._refreshing:
            return
        self._refreshing = True
        run_async(self.api.state, self._got_state, self._lost)

    def _lost(self, _error):
        self._refreshing = False
        self.connection.setText("● Mất kết nối bộ chạy")

    def _got_state(self, state):
        self._refreshing = False
        self.state = state
        self.connection.setText("● Bộ chạy đã kết nối")
        self.version.setText("v" + str(state.get("app_version", "")))
        self.apply_theme(state.get("theme") or "dark")
        self._render_license(state.get("license") or {})
        self._render_update(state)
        for page in self.pages.values():
            try:
                page.on_state(state)
            except Exception as error:  # một trang lỗi không được làm hỏng cả cửa sổ
                print("render", page.key, error, file=sys.stderr)

    def load_features(self):
        run_async(lambda: self.api.post("/api/features", {}), self._got_features, lambda _e: None)

    def _got_features(self, features):
        self.features = features or {}
        self.nav_buttons["voice"].setVisible(bool(self.features.get("ai_voice")))
        for page in self.pages.values():
            if hasattr(page, "on_features"):
                page.on_features(self.features)

    def _render_license(self, l):
        show_role = l.get("enforced") and (l.get("state") == "owner" or l.get("state") in ("active", "expiring"))
        expires = l.get("expires")
        self.role_label.setText(f"🔑 {ROLE_NAMES.get(l.get('role'), l.get('role') or '')}"
                                f"{' · đến ' + '/'.join(reversed(expires.split('-'))) if expires else ''}" if show_role else "")
        self.role_label.setVisible(bool(show_role))
        ok = l.get("state") in ("not_enforced", "owner", "active")
        self._set_banner(self.license_banner, (not ok) or l.get("state") == "expiring", f"🔑 {l.get('message') or ''}")
        if not l.get("enforced"):
            return
        note = l.get("update_note") or ""
        if self._last_note is None:
            self._last_note = note
        elif note and note != self._last_note:
            self._last_note = note
            self.toast("🔑 " + note)
        if l.get("state") in ("missing", "invalid", "wrong_device") and not self._gate_shown:
            self._gate_shown = True
            QTimer.singleShot(0, lambda: self._license_gate(l))

    def _license_gate(self, l):
        """Máy chưa kích hoạt / key sai: hiện mã máy và ô nhập mã kích hoạt (như #licenseGate)."""
        machine = l.get("request_code") or l.get("machine") or "…"
        phone = (self.state or {}).get("support", {}).get("phone")
        head = "Chào mừng đến HANA MEDIA" if l.get("state") == "missing" else "Cần kích hoạt lại"
        reason = ("Máy này chưa được kích hoạt." if l.get("state") == "missing" else (l.get("message") or ""))
        QApplication.clipboard().setText(machine)
        key, ok = QInputDialog.getText(
            self, head, f"{reason}\nGửi mã máy (đã sao chép vào clipboard) cho người bán "
            f"{'qua Zalo / SĐT ' + phone if phone else 'qua Zalo / Messenger'}:\n\n{machine}\n\nDán mã kích hoạt:",
            QLineEdit.Normal)
        if ok and key.strip():
            self.pages["license"].activate(key.strip())

    def _render_update(self, state):
        u = state.get("update") or {}
        busy = u.get("phase") in ("downloading", "installing")
        phase = u.get("phase")
        if phase == "downloading":
            text = f"⟳ Đang tải bản {u.get('latest')}… {u.get('progress') or 0}%"
        elif phase == "installing":
            text = f"⟳ Đang cài bản {u.get('latest')}. App sẽ tự tắt rồi mở lại sau khoảng 1 phút."
        elif phase == "error":
            text = f"⚠ Cập nhật lỗi: {u.get('error')}"
        else:
            text = (f"✨ Có bản mới {u.get('latest')} (đang dùng {state.get('app_version')}). "
                    "Cập nhật ngay trên app, dữ liệu và bản quyền giữ nguyên.")
        self._set_banner(self.update_banner, bool(u.get("supported") and (u.get("available") or busy or phase == "error")), text)
        self.update_banner.button.setEnabled(not busy)

    def install_update(self):
        if QMessageBox.question(self, "Cập nhật", "Tải và cài bản mới? App sẽ tự tắt rồi mở lại.") != QMessageBox.Yes:
            return
        run_async(lambda: self.api.post("/api/update/install", {}), lambda _r: self.refresh(), lambda e: self.toast(e, True))

    def closeEvent(self, event):
        running = sum((self.state or {}).get("totals", {}).get(k, 0) for k in ("running",))
        text = "Tắt HANA MEDIA?" + (" Tác vụ đang chạy sẽ dừng; tác vụ đã gửi cần kiểm tra lại trên Muse." if running else "")
        if QMessageBox.question(self, "Tắt", text) != QMessageBox.Yes:
            event.ignore()
            return
        self.timer.stop()
        event.accept()


def run(origin, title="HANA MEDIA", icon=None, argv=None):
    """Mở cửa sổ Qt nối vào backend đang chạy tại origin. Trả mã thoát khi đóng cửa sổ."""
    app = QApplication.instance() or QApplication(argv or sys.argv)
    app.setApplicationName("HANA MEDIA")
    app.setOrganizationName("HANA MEDIA")
    window = MainWindow(ApiClient(origin), title, icon)
    window.show()
    return app.exec()
