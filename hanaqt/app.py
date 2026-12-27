"""Cửa sổ chính Qt: menu trái, các trang, banner bản quyền/cập nhật, toast, theme."""
import os
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QPushButton, QScrollArea, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from runner.paths import DISPLAY_NAME

from . import icons, theme
from .api import ApiClient, EventStreamClient, run_async
from .i18n import i18n, tr
from .settings_store import prefs
from .widgets import Pill, Toast, button, card, label, row, set_icon, set_theme, themed

NAV = [
    ("nav.group.production", ["agents", "references", "batch_images", "studio"]),
    ("nav.group.assets", ["media", "history", "accounts", "skills"]),
    ("nav.group.admin", ["license", "settings"]),
]
NAV_TITLES = {
    "agents": "Viết kịch bản",
    "references": "Tạo hình ảnh",
    "batch_images": "Tạo ảnh hàng loạt",
    "studio": "Tạo video hàng loạt",
    "media": "Thư viện",
    "history": "Lịch sử",
    "accounts": "Tài khoản Muse",
    "skills": "AI Skill Center",
    "license": "Bản quyền",
    "settings": "Cài đặt",
}
NAV_ICONS = {
    "agents": "pen",
    "references": "image",
    "batch_images": "grid",
    "studio": "film",
    "media": "folder",
    "history": "clock",
    "accounts": "users",
    "skills": "layers",
    "license": "key",
    "settings": "settings",
}

ROLE_NAMES = {"super_admin": "Super Admin", "admin": "Admin", "manager": "Manager", "user": "User", "viewer": "Viewer"}


def page_classes():
    from .pages.script.workspace import ScriptWorkspace
    from .pages.references import ReferencesPage
    from .pages.batch_images import BatchImagesPage
    from .pages.studio import StudioPage
    from .pages.media import MediaPage
    from .pages.history import HistoryPage
    from .pages.accounts import AccountsPage
    from .pages.skills import SkillsPage
    from .pages.license import LicensePage
    from .pages.settings import SettingsPage
    return [ScriptWorkspace, ReferencesPage, BatchImagesPage, StudioPage, MediaPage, HistoryPage, AccountsPage, SkillsPage, LicensePage, SettingsPage]


PREFERRED = (1600, 1000)
MINIMUM = (940, 600)


def fit_to_screen(window, area=None):
    """Cửa sổ vừa màn hình đang dùng (màn hình nhỏ / phóng to 125–150% không bị tràn, mất mép), đặt giữa màn hình."""
    if area is None:
        screen = window.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else None
    if area is None or area.width() <= 0 or area.height() <= 0:
        window.setMinimumSize(*MINIMUM)
        window.resize(*PREFERRED)
        return
    window.setMinimumSize(min(MINIMUM[0], area.width()), min(MINIMUM[1], area.height()))
    # chừa khung tiêu đề / viền cửa sổ để không lọt ra ngoài màn hình
    width = min(PREFERRED[0], area.width() - 16)
    height = min(PREFERRED[1], area.height() - 48)
    window.resize(max(width, window.minimumWidth()), max(height, window.minimumHeight()))
    window.move(area.x() + max(0, (area.width() - window.width()) // 2),
                area.y() + max(0, (area.height() - window.height() - 32) // 2))


class WhatsNewDialog(QDialog):
    """Popup «Có gì mới & Hướng dẫn» bật tự động lần đầu sau mỗi bản cập nhật và mở lại được từ Cài đặt."""

    def __init__(self, parent, notes, on_navigate=None, on_dismiss=None):
        super().__init__(parent)
        self.notes = dict(notes or {})
        self.release_id = str(self.notes.get("id") or "")
        self._on_navigate = on_navigate
        self._on_dismiss = on_dismiss
        self._dismissed = False
        self.setWindowTitle(f"{DISPLAY_NAME} — Có gì mới & Hướng dẫn")
        self.setMinimumSize(640, 480)
        self.resize(740, 610)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        version = str(self.notes.get("version") or "").strip()
        ver_pill = Pill(f"Phiên bản {version}" if version else "Bản cập nhật mới", "ok")
        headline = str(self.notes.get("headline") or "Có gì mới trong bản cập nhật")
        summary = str(self.notes.get("summary") or "")
        root.addWidget(row(ver_pill, None, stretch_end=True))
        root.addWidget(label(headline, "pageTitle"))
        if summary:
            root.addWidget(label(summary, "muted"))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        container = QWidget()
        cl = QVBoxLayout(container)
        cl.setContentsMargins(0, 2, 6, 4)
        cl.setSpacing(12)

        self.item_cards = []
        for item in self.notes.get("items") or []:
            box, bl = card()
            badge_text = str(item.get("badge") or "Mới")
            badge_kind = "ok" if badge_text.lower() in ("mới", "new") else "info"
            head = row(Pill(badge_text, badge_kind), label(str(item.get("title") or ""), "h2"), stretch_end=True)
            bl.addWidget(head)
            if item.get("summary"):
                bl.addWidget(label(str(item["summary"]), "muted"))
            steps = [str(s).strip() for s in (item.get("steps") or []) if str(s).strip()]
            if steps:
                bl.addWidget(label("Hướng dẫn nhanh:", "strong", wrap=False))
                for idx, step_text in enumerate(steps, 1):
                    step_lbl = label(f"{idx}. {step_text}")
                    step_lbl.setContentsMargins(8, 0, 0, 0)
                    bl.addWidget(step_lbl)
            action_page = str(item.get("action_page") or "").strip()
            action_label = str(item.get("action_label") or "").strip()
            if action_page and action_label:
                btn = button(action_label, icon="chevron-right", slot=lambda _=False, p=action_page: self._jump(p))
                bl.addWidget(row(btn, None, stretch_end=True))
            cl.addWidget(box)
            self.item_cards.append(box)
        cl.addStretch(1)
        scroll.setWidget(container)
        root.addWidget(scroll, 1)

        hint = label("Bạn luôn có thể xem lại hướng dẫn này tại Cài đặt → Cập nhật ứng dụng.", "small")
        ok_btn = button("Đã hiểu, bắt đầu dùng", primary=True, icon="check", slot=self.accept)
        root.addWidget(row(hint, None, ok_btn, stretch_end=False))
        self.finished.connect(self._mark_dismissed)

    def _jump(self, page_key):
        self._mark_dismissed()
        if callable(self._on_navigate):
            self._on_navigate(page_key)
        self.accept()

    def _mark_dismissed(self, *_args):
        if self._dismissed:
            return
        self._dismissed = True
        if callable(self._on_dismiss) and self.release_id:
            self._on_dismiss(self.release_id)


class MainWindow(QMainWindow):
    def __init__(self, api, title=DISPLAY_NAME, icon=None):
        super().__init__()
        self.api = api
        self.state = None
        self.features = {}
        self.theme_name = None
        self._refreshing = False
        self._gate_shown = False
        self._last_note = None
        self._whats_new_shown_id = ""
        self._whats_new_dialog = None
        self._startup_guide_shown = False
        self._niche_guide_dialog = None
        self.setWindowTitle(title)
        if icon:
            self.setWindowIcon(QIcon(icon))
        fit_to_screen(self)

        root = QWidget()
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.setCentralWidget(root)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(236)
        self._sidebar_layout = QVBoxLayout(self.sidebar)
        self._sidebar_layout.setContentsMargins(16, 26, 16, 14)
        self._sidebar_layout.setSpacing(10)
        self._sidebar_layout.addWidget(self._brand(icon))
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        self.nav_buttons = {}
        self._sidebar_collapsed = False

        body = QWidget()
        body.setObjectName("body")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        bl.addWidget(self._topbar())
        self.update_banner = self._banner(bl, "⟳ Cập nhật ngay", self.install_update)
        self.license_banner = self._banner(bl, "Mở trang Bản quyền", lambda: self.show_page("license"))
        self.stack = QStackedWidget()
        bl.addWidget(self.stack, 1)

        self.pages = {}
        for cls in page_classes():
            page = cls(self)
            self.pages[page.key] = page
            self.stack.addWidget(page)
        self.section_labels = []
        # Danh sách menu nằm trong vùng cuộn: cửa sổ thấp (laptop 768 px, cửa sổ thu nhỏ) thì cuộn thay vì ép nút dẹt lại.
        nav_box = QWidget()
        nav_box.setObjectName("navBox")
        nl = QVBoxLayout(nav_box)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(10)
        for section_key, keys in NAV:
            keys = [k for k in keys if k in self.pages]
            if not keys:
                continue
            head = QLabel(tr(section_key))
            head.setObjectName("navSection")
            head.setProperty("i18nKey", section_key)
            nl.addWidget(head)
            self.section_labels.append(head)
            for key in keys:
                nl.addWidget(self._nav_button(key))
        nl.addStretch(1)
        nav_scroll = QScrollArea()
        nav_scroll.setObjectName("navScroll")
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        nav_scroll.setWidget(nav_box)
        nav_scroll.setStyleSheet("QScrollArea#navScroll, QWidget#navBox { background: transparent; }")
        nav_scroll.viewport().setAutoFillBackground(False)
        self._sidebar_layout.addWidget(nav_scroll, 1)
        self._sidebar_layout.addWidget(self._side_footer())
        lay.addWidget(self.sidebar)
        lay.addWidget(body, 1)

        self._toast = Toast(root)
        self.current = None
        self.apply_theme("dark")
        if prefs.get("hq-sidebar-collapsed", "") == "1":
            self.set_sidebar_collapsed(True, persist=False)
        i18n.languageChanged.connect(self.retranslate_ui)
        self.show_page("agents")

        self.timer = QTimer(self, interval=2000, timeout=self.refresh)  # như setInterval(refresh,2000)
        self.timer.start()
        self.feature_timer = QTimer(self, interval=30000, timeout=self.load_features)
        self.feature_timer.start()
        self._event_debounce = QTimer(self, singleShot=True, interval=150, timeout=self.refresh)
        self.events = EventStreamClient(self.api, self)
        self.events.eventReceived.connect(lambda _t, _d: self._event_debounce.start())
        self.events.connectedChanged.connect(lambda ok: self.timer.setInterval(8000 if ok else 2000))
        self.events.start()
        self.refresh()
        self.load_features()

    def retranslate_ui(self, _locale: str = ""):
        for head in self.section_labels:
            k = head.property("i18nKey")
            if k:
                head.setText(tr(k))
        for key, btn in self.nav_buttons.items():
            title = tr(f"nav.{key}", NAV_TITLES.get(key, key))
            lbl = title.replace("&", "&&")
            btn.setProperty("fullText", lbl)
            btn.setToolTip(title)
            if not self._sidebar_collapsed:
                btn.setText(lbl)
        if self.current:
            k = getattr(self.current, "key", "")
            self.crumb_now.setText(tr(f"title.{k}", NAV_TITLES.get(k, getattr(self.current, "title", ""))))
        if hasattr(self, "lang_button"):
            self.lang_button.setText("EN" if i18n.locale == "en_US" else "VI")

    # ---- khung: logo, menu, thanh trên, chân menu ----
    def _brand(self, icon):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(6, 0, 0, 8)
        lay.setSpacing(10)
        self._brand_logo = QLabel()
        self._brand_logo.setFixedSize(40, 40)
        if icon:
            self._brand_logo.setPixmap(QPixmap(icon).scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        lay.addWidget(self._brand_logo)
        self._brand_text_wrap = QWidget()
        col = QVBoxLayout(self._brand_text_wrap)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        name = QLabel(DISPLAY_NAME)
        name.setObjectName("brand")
        sub = QLabel("AI CONTENT STUDIO")
        sub.setObjectName("brandSub")
        col.addWidget(name)
        col.addWidget(sub)
        lay.addWidget(self._brand_text_wrap, 1)
        return w

    def _nav_button(self, key):
        page = self.pages[key]
        title = tr(f"nav.{key}", NAV_TITLES.get(key, page.title))
        label = title.replace("&", "&&")
        b = QPushButton(label)
        b.setObjectName("nav")
        b.setProperty("fullText", label)
        b.setToolTip(title)
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        set_icon(b, NAV_ICONS.get(key, "box"), "muted", "accent_fg", 18)
        b.clicked.connect(lambda _=False, k=key: self.show_page(k))
        inner = QHBoxLayout(b)
        inner.setContentsMargins(0, 0, 10, 0)
        inner.addStretch(1)
        b.badge = QLabel()
        b.badge.setObjectName("navBadge")
        b.badge.setFixedHeight(18)
        b.badge.setAlignment(Qt.AlignCenter)
        b.badge.hide()
        inner.addWidget(b.badge, 0, Qt.AlignVCenter)
        self.nav.addButton(b)
        self.nav_buttons[key] = b
        return b

    def _side_footer(self):
        foot = QFrame()
        foot.setObjectName("sideFoot")
        fl = QVBoxLayout(foot)
        fl.setContentsMargins(4, 14, 4, 0)
        fl.setSpacing(4)
        self._side_status_wrap = QWidget()
        swl = QVBoxLayout(self._side_status_wrap)
        swl.setContentsMargins(0, 0, 0, 0)
        swl.setSpacing(4)
        self.connection = QLabel("● Đang kết nối bộ chạy…")
        self.connection.setObjectName("statusDot")
        self.threads_label = QLabel()
        self.threads_label.setObjectName("small")
        swl.addWidget(self.connection)
        swl.addWidget(self.threads_label)
        fl.addWidget(self._side_status_wrap)
        user = QHBoxLayout()
        user.setContentsMargins(0, 10, 0, 0)
        user.setSpacing(10)
        self.avatar = QLabel("HM")
        self.avatar.setObjectName("avatar")
        self.avatar.setFixedSize(36, 36)
        self.avatar.setAlignment(Qt.AlignCenter)
        user.addWidget(self.avatar)
        self._side_user_wrap = QWidget()
        col = QVBoxLayout(self._side_user_wrap)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.user_name = QLabel(DISPLAY_NAME)
        self.user_name.setObjectName("userName")
        self.role_label = QLabel()
        self.role_label.setObjectName("small")
        self.version = QLabel()
        self.version.setObjectName("small")
        col.addWidget(self.user_name)
        col.addWidget(self.role_label)
        col.addWidget(self.version)
        user.addWidget(self._side_user_wrap, 1)
        fl.addLayout(user)
        return foot

    def set_sidebar_collapsed(self, collapsed: bool, *, persist: bool = True):
        """Thu gọn thanh chức năng bên trái xuống 64px (chỉ hiện biểu tượng) hoặc mở rộng lại 236px."""
        self._sidebar_collapsed = bool(collapsed)
        c = self._sidebar_collapsed
        self.sidebar.setFixedWidth(64 if c else 236)
        self._sidebar_layout.setContentsMargins(8 if c else 16, 18 if c else 26, 8 if c else 16, 12 if c else 14)
        self._brand_text_wrap.setVisible(not c)
        self._side_status_wrap.setVisible(not c)
        self._side_user_wrap.setVisible(not c)
        for head in self.section_labels:
            head.setVisible(not c)
        for b in self.nav_buttons.values():
            b.setText("" if c else str(b.property("fullText") or ""))
            b.setStyleSheet("text-align: center; padding: 10px 0px;" if c else "")
            if c:
                b.badge.hide()
        if hasattr(self, "sidebar_toggle_btn"):
            self.sidebar_toggle_btn.setText("»" if c else "«")
            self.sidebar_toggle_btn.setToolTip("Mở rộng thanh chức năng" if c else "Thu gọn thanh chức năng")
        if persist:
            prefs.set("hq-sidebar-collapsed", "1" if c else "0")

    def toggle_sidebar(self):
        self.set_sidebar_collapsed(not self._sidebar_collapsed, persist=True)

    def _topbar(self):
        bar = QFrame()
        bar.setObjectName("topbar")
        bar.setFixedHeight(52)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 0, 20, 0)
        lay.setSpacing(10)
        self.sidebar_toggle_btn = QToolButton()
        self.sidebar_toggle_btn.setObjectName("topIcon")
        self.sidebar_toggle_btn.setText("«")
        self.sidebar_toggle_btn.setFixedSize(32, 32)
        self.sidebar_toggle_btn.setToolTip("Thu gọn thanh chức năng")
        self.sidebar_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.sidebar_toggle_btn.clicked.connect(self.toggle_sidebar)
        lay.addWidget(self.sidebar_toggle_btn)
        crumb = QLabel(DISPLAY_NAME)
        crumb.setObjectName("crumb")
        arrow = QLabel()
        themed(arrow, lambda c: arrow.setPixmap(icons.pixmap("chevron-right", c["muted"], 14)))
        self.crumb_now = QLabel()
        self.crumb_now.setObjectName("crumbNow")
        for w in (crumb, arrow, self.crumb_now):
            lay.addWidget(w)
        lay.addStretch(1)
        self.autopilot_button = button("AI làm từ Link", primary=True, icon="zap",
                                       slot=self.open_autopilot)
        self.autopilot_button.setToolTip("Dán link video để gọi AI Agent CLI (Claude / Codex / Gemini) tự điều khiển app làm trọn gói")
        lay.addWidget(self.autopilot_button)
        self.guide_button = button("Hướng dẫn đa ngách", icon="list",
                                   slot=lambda: self.open_niche_guide(force=True))
        self.guide_button.setToolTip("Mở hướng dẫn làm video chuẩn theo đa ngách (Ngách ĐV, Tài liệu, Shorts/Reels…)")
        lay.addWidget(self.guide_button)
        self.system_pill = Pill("● Đang kết nối…", "muted")
        lay.addWidget(self.system_pill)
        self.lang_button = QToolButton()
        self.lang_button.setObjectName("topIcon")
        self.lang_button.setText("EN" if i18n.locale == "en_US" else "VI")
        self.lang_button.setToolTip("Chuyển ngôn ngữ VI / EN (Switch Language)")
        self.lang_button.setCursor(Qt.PointingHandCursor)
        self.lang_button.clicked.connect(self.toggle_language)
        lay.addWidget(self.lang_button)
        self.theme_button = QToolButton()
        self.theme_button.setObjectName("topIcon")
        self.theme_button.setToolTip("Đổi giao diện sáng / tối")
        self.theme_button.setCursor(Qt.PointingHandCursor)
        self.theme_button.clicked.connect(self.toggle_theme)
        lay.addWidget(self.theme_button)
        self.help_button = QToolButton()
        self.help_button.setObjectName("topIcon")
        self.help_button.setToolTip("Hỗ trợ")
        self.help_button.setCursor(Qt.PointingHandCursor)
        themed(self.help_button, lambda c: self.help_button.setIcon(icons.icon("help", c["muted"])))
        self.help_button.clicked.connect(self.open_support)
        lay.addWidget(self.help_button)
        return bar

    def toggle_language(self):
        target = "en_US" if i18n.locale == "vi_VN" else "vi_VN"
        i18n.set_locale(target)
        run_async(lambda: self.api.post("/api/settings/language", {"ui_language": target}), lambda _r: None, lambda _e: None)

    def open_support(self):
        from .support import SupportDialog
        SupportDialog(self).exec()

    def toggle_theme(self):
        target = "dark" if self.theme_name == "light" else "light"
        self.apply_theme(target)  # đổi ngay, rồi lưu như nút trong Cài đặt
        run_async(lambda: self.api.post("/api/settings/theme", {"theme": target}), lambda _r: self.refresh(),
                  lambda e: self.toast(e, True))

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
        wl.setContentsMargins(28, 10, 28, 0)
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
        if name == "system":
            hints = QApplication.styleHints()
            scheme = hints.colorScheme() if hasattr(hints, "colorScheme") else None
            name = "light" if scheme == Qt.ColorScheme.Light else "dark"
        name = "light" if name == "light" else "dark"
        if name != self.theme_name:
            self.theme_name = name
            QApplication.instance().setStyleSheet(theme.stylesheet(name))
            set_theme(name)
            if hasattr(self, "theme_button"):
                self.theme_button.setIcon(icons.icon("moon" if name == "light" else "sun", theme.palette(name)["muted"], size=18))

    def open_script_step(self, step):
        """Mở không gian Viết kịch bản ở một bước (outline / script / prompts / review / export)."""
        ws = self.pages.get("agents")
        self.show_page("agents")
        if ws is not None and hasattr(ws, "go"):
            ws.go(step, remember=False)

    def open_script_review(self, file):
        """Mở bước Kiểm duyệt của dự án `file` ngay trong không gian Viết kịch bản (không qua AI Skill Center)."""
        ws = self.pages.get("agents")
        self.show_page("agents")
        if ws is not None and hasattr(ws, "open_project"):
            ws.open_project(file, step="review")

    def show_page(self, key):
        if key not in self.pages:
            return
        if self.current and self.current is not self.pages[key]:
            self.current.on_hide()
        self.current = self.pages[key]
        self.stack.setCurrentWidget(self.current)
        if key in self.nav_buttons:
            self.nav_buttons[key].setChecked(True)
        self.crumb_now.setText(tr(f"title.{key}", NAV_TITLES.get(key, self.current.title)))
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
        self._set_off(True)
        self.system_pill.set("● Mất kết nối", "danger")

    def _set_off(self, off):
        if bool(self.connection.property("off")) != off:
            self.connection.setProperty("off", off)
            self.connection.style().unpolish(self.connection)
            self.connection.style().polish(self.connection)

    def _got_state(self, state):
        self._refreshing = False
        self.state = state
        self.connection.setText("● Bộ chạy đã kết nối")
        self._set_off(False)
        self.system_pill.set("● Hệ thống sẵn sàng", "ok")
        self.version.setText("v" + str(state.get("app_version", "")))
        running = sum(int(a.get("jobs_running") or (1 if a.get("state") == "busy" else 0)) for a in state.get("accounts") or [])
        self.threads_label.setText(f"{running} luồng đang hoạt động")
        badge = self.nav_buttons.get("studio") and self.nav_buttons["studio"].badge
        if badge:
            badge.setText(str(running))
            badge.setVisible(running > 0 and not self._sidebar_collapsed)
        bi_badge = self.nav_buttons.get("batch_images") and self.nav_buttons["batch_images"].badge
        if bi_badge:
            bi = state.get("batch_images") or {}
            bi_running = bool(bi.get("running")) if isinstance(bi, dict) else False
            bi_active = 0
            if isinstance(bi, dict):
                counts = bi.get("counts") if isinstance(bi.get("counts"), dict) else (
                    bi.get("totals") if isinstance(bi.get("totals"), dict) else {}
                )
                for key in ("active", "active_count", "running_count", "in_progress"):
                    val = bi.get(key)
                    if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                        bi_active = val
                        break
                if bi_active == 0 and counts:
                    bi_active = sum(
                        int(counts.get(k) or 0)
                        for k in ("running", "submitting", "polling", "downloading", "active")
                        if isinstance(counts.get(k), int) and not isinstance(counts.get(k), bool)
                    )
            bi_show = (bi_running or bi_active > 0) and not self._sidebar_collapsed
            bi_badge.setText(str(bi_active) if bi_active > 0 else "●")
            bi_badge.setVisible(bi_show)
        self.apply_theme(state.get("theme") or "dark")
        self._render_license(state.get("license") or {})
        self._render_update(state)
        self._maybe_show_whats_new(state)
        self._show_ref_notices(state.get("ref_notices") or [])
        for page in self.pages.values():
            try:
                page.on_state(state)
            except Exception as error:  # một trang lỗi không được làm hỏng cả cửa sổ
                print("render", page.key, error, file=sys.stderr)

    def _show_ref_notices(self, notices):
        """Kịch bản mới trong output: báo cần tạo ảnh nhân vật nào (tên file) — tool đang tự tạo, tự duyệt và tự gán."""
        shown = self.__dict__.setdefault("_ref_notices_shown", set())
        for n in notices:
            if n.get("id") in shown:
                continue
            shown.add(n.get("id"))
            missing = n.get("missing") or []
            if missing:
                names = ", ".join(missing[:6]) + (f" và {n.get('total', len(missing)) - 6} ảnh khác" if len(missing) > 6 else "")
                text = (f"Kịch bản mới «{n.get('name')}»: cần tạo {n.get('total', len(missing))} ảnh nhân vật — {names}. "
                        "Tool đang tự tạo, tự duyệt và tự gán vào prompt (xem ở trang Tạo hình ảnh).")
            else:
                text = f"Kịch bản mới «{n.get('name')}»: nhân vật đã có ảnh, tool đã tự gán vào prompt."
            self.toast(text)
            run_async(lambda nid=n.get("id"): self.api.post("/api/claude/notice-seen", {"id": nid}), lambda _r: None,
                      lambda _e: None)

    def _maybe_show_whats_new(self, state):
        lic_state = (state.get("license") or {}).get("state")
        if lic_state in ("missing", "invalid", "wrong_device"):
            return
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen" or self.isHidden():
            return
        ng = state.get("niche_guide") or {}
        wn = state.get("whats_new") or {}
        if not self._startup_guide_shown and ng.get("show_on_startup", True):
            self._startup_guide_shown = True
            QTimer.singleShot(350, lambda data=dict(ng), w=dict(wn): self.open_niche_guide(data, whats_new=w, force=False))
            return
        rid = str(wn.get("id") or "")
        if not wn.get("unseen") or not rid or rid == self._whats_new_shown_id:
            return
        self._whats_new_shown_id = rid
        QTimer.singleShot(450, lambda data=dict(wn): self.open_whats_new(data, force=False))

    def open_niche_guide(self, guide_data=None, *, whats_new=None, force=False):
        data = dict(guide_data) if isinstance(guide_data, dict) and guide_data else dict((self.state or {}).get("niche_guide") or {})
        if not data or not data.get("niches"):
            from runner.niche_guides import DEFAULT_NICHE_ID, NICHE_GUIDES
            data = {"show_on_startup": True, "default_niche": DEFAULT_NICHE_ID, "niches": NICHE_GUIDES}
        if not force and (os.environ.get("QT_QPA_PLATFORM") == "offscreen" or self.isHidden()):
            return None
        if self._niche_guide_dialog is not None:
            try:
                self._niche_guide_dialog.show()
                self._niche_guide_dialog.raise_()
                self._niche_guide_dialog.activateWindow()
                return self._niche_guide_dialog
            except RuntimeError:
                self._niche_guide_dialog = None
        from .guide_dialog import MultiNicheGuideDialog
        wn = whats_new if isinstance(whats_new, dict) else dict((self.state or {}).get("whats_new") or {})
        app_ver = str((self.state or {}).get("app_version") or "")
        dlg = MultiNicheGuideDialog(
            self,
            data,
            app_version=app_ver,
            whats_new=wn,
            on_navigate=self._whats_new_navigate,
            on_pref_change=self._save_niche_guide_pref,
            on_open_whats_new=lambda: self.open_whats_new(wn, force=True),
            on_open_autopilot=self.open_autopilot,
            on_toast=self.toast,
        )
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.destroyed.connect(lambda _=None: setattr(self, "_niche_guide_dialog", None))
        self._niche_guide_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        return dlg

    def _save_niche_guide_pref(self, *, show_on_startup=None, last_niche=None):
        payload = {}
        if show_on_startup is not None:
            payload["show_on_startup"] = bool(show_on_startup)
        if last_niche is not None:
            payload["last_niche"] = str(last_niche)
        if not payload:
            return
        if isinstance(self.state, dict) and isinstance(self.state.get("niche_guide"), dict):
            if show_on_startup is not None:
                self.state["niche_guide"]["show_on_startup"] = bool(show_on_startup)
            if last_niche is not None:
                self.state["niche_guide"]["default_niche"] = str(last_niche)
        run_async(lambda: self.api.post("/api/settings/niche-guide", payload),
                  lambda _r: None, lambda _e: None)

    def open_autopilot(self):
        existing = getattr(self, "_autopilot_dialog", None)
        if existing is not None:
            try:
                existing.show()
                existing.raise_()
                existing.activateWindow()
                return existing
            except RuntimeError:
                self._autopilot_dialog = None
        from .autopilot_dialog import AutopilotDialog
        dlg = AutopilotDialog(self)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.destroyed.connect(lambda _=None: setattr(self, "_autopilot_dialog", None))
        self._autopilot_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        return dlg

    def open_style_remake(self):
        existing = getattr(self, "_style_remake_dialog", None)
        if existing is not None:
            try:
                existing.show()
                existing.raise_()
                existing.activateWindow()
                return existing
            except RuntimeError:
                self._style_remake_dialog = None
        from .style_remake_dialog import StyleRemakeDialog
        dlg = StyleRemakeDialog(self)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.destroyed.connect(lambda _=None: setattr(self, "_style_remake_dialog", None))
        self._style_remake_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        return dlg

    def open_whats_new(self, notes=None, force=False):
        data = dict(notes) if isinstance(notes, dict) and notes else dict((self.state or {}).get("whats_new") or {})
        if not data or not data.get("items"):
            from runner.release_notes import CURRENT_RELEASE
            from runner.version import APP_VERSION
            data = {
                "id": CURRENT_RELEASE["id"],
                "version": str((self.state or {}).get("app_version") or APP_VERSION),
                "headline": CURRENT_RELEASE["headline"],
                "summary": CURRENT_RELEASE["summary"],
                "items": list(CURRENT_RELEASE["items"]),
                "unseen": False,
            }
        if not force and (os.environ.get("QT_QPA_PLATFORM") == "offscreen" or self.isHidden()):
            return None
        if self._whats_new_dialog is not None:
            try:
                self._whats_new_dialog.show()
                self._whats_new_dialog.raise_()
                self._whats_new_dialog.activateWindow()
                return self._whats_new_dialog
            except RuntimeError:
                self._whats_new_dialog = None
        dlg = WhatsNewDialog(self, data, on_navigate=self._whats_new_navigate, on_dismiss=self._dismiss_whats_new)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.destroyed.connect(lambda _=None: setattr(self, "_whats_new_dialog", None))
        self._whats_new_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        return dlg

    def _whats_new_navigate(self, page_key):
        if page_key in self.pages:
            self.show_page(page_key)

    def _dismiss_whats_new(self, release_id):
        if not release_id:
            return
        self._whats_new_shown_id = release_id
        if isinstance(self.state, dict) and isinstance(self.state.get("whats_new"), dict):
            self.state["whats_new"]["unseen"] = False
        run_async(lambda: self.api.post("/api/whats-new/dismiss", {"id": release_id}),
                  lambda _r: None, lambda _e: None)

    def load_features(self):
        if getattr(self, "_loading_features", False):
            return
        self._loading_features = True

        def done(features):
            self._loading_features = False
            self._got_features(features)

        def fail(_e):
            self._loading_features = False
        run_async(lambda: self.api.post("/api/features", {}), done, fail)

    def _got_features(self, features):
        self.features = features or {}
        gated = (("references", "reference_studio"),)
        for page_key, flag in gated:
            allowed = bool(self.features.get(flag))
            if page_key in self.nav_buttons:
                self.nav_buttons[page_key].setVisible(allowed)
            if not allowed and self.stack.currentWidget() is self.pages.get(page_key):
                self.show_page("studio")
        for page in self.pages.values():
            if hasattr(page, "on_features"):
                page.on_features(self.features)

    def _render_license(self, l):
        show_role = l.get("enforced") and (l.get("state") == "owner" or l.get("state") in ("active", "expiring"))
        expires = l.get("expires")
        self.role_label.setText(f"{ROLE_NAMES.get(l.get('role'), l.get('role') or '')}"
                                f"{' · đến ' + '/'.join(reversed(expires.split('-'))) if expires else ''}" if show_role else "")
        self.role_label.setVisible(bool(show_role))
        name = (l.get("name") or "").strip() or DISPLAY_NAME
        self.user_name.setText(name)
        self.avatar.setText("".join(p[0] for p in name.split()[:2]).upper() or "HM")
        ok = l.get("state") in ("not_enforced", "owner", "active")
        self._set_banner(self.license_banner, (not ok) or l.get("state") == "expiring", f"🔑 {l.get('message') or ''}")
        if not l.get("enforced"):
            return
        # Key vừa được tự cập nhật (Super Admin đổi role / quyền): báo và tải lại trang + quyền tính năng ngay.
        mark = (l.get("updated_at"), l.get("update_note") or "")
        if self._last_note is None:
            self._last_note = mark
        elif mark[0] and mark != self._last_note:
            self._last_note = mark
            self.toast("🔑 " + (mark[1] or "Đã cập nhật bản quyền."))
            self.load_features()
            if self.current is not None:
                QTimer.singleShot(0, self.current.on_show)
        if l.get("state") in ("missing", "invalid", "wrong_device") and not self._gate_shown:
            self._gate_shown = True
            QTimer.singleShot(0, lambda: self._license_gate(l))

    def _license_gate(self, l):
        """Máy chưa kích hoạt / key sai: hiện mã máy (không tự ghi đè clipboard) và ô nhập mã kích hoạt."""
        from PySide6.QtWidgets import QDialog, QDialogButtonBox
        machine = l.get("request_code") or l.get("machine") or "…"
        phone = (self.state or {}).get("support", {}).get("phone")
        head = f"Chào mừng đến {DISPLAY_NAME}" if l.get("state") == "missing" else "Cần kích hoạt lại"
        reason = ("Máy này chưa được kích hoạt." if l.get("state") == "missing" else (l.get("message") or ""))
        dlg = QDialog(self)
        dlg.setWindowTitle(head)
        dlg.setMinimumWidth(460)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(10)
        info = QLabel(f"{reason}\nGửi mã máy bên dưới cho người bán "
                      f"{'qua Zalo / SĐT ' + phone if phone else 'qua Zalo / Messenger'}:")
        info.setWordWrap(True)
        lay.addWidget(info)
        m_row = QHBoxLayout()
        m_edit = QLineEdit(machine)
        m_edit.setReadOnly(True)
        copy_btn = button("Sao chép mã máy", icon="copy",
                          slot=lambda: (QApplication.clipboard().setText(machine), self.toast("Đã sao chép mã máy.")))
        m_row.addWidget(m_edit, 1)
        m_row.addWidget(copy_btn)
        lay.addLayout(m_row)
        lay.addWidget(QLabel("Dán mã kích hoạt:"))
        key_edit = QLineEdit()
        key_edit.setPlaceholderText("HANA-XXXX-XXXX-XXXX hoặc HANA1.…")
        lay.addWidget(key_edit)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        lay.addWidget(box)
        if dlg.exec() == QDialog.Accepted and key_edit.text().strip():
            self.pages["license"].activate(key_edit.text().strip())

    def _render_update(self, state):
        u = state.get("update") or {}
        busy = u.get("phase") in ("downloading", "installing")
        phase = u.get("phase")
        err_msg = str(u.get("error") or "").strip()
        if phase == "downloading":
            text = f"⟳ Đang tải bản {u.get('latest')}… {u.get('progress') or 0}%"
        elif phase == "installing":
            text = f"⟳ Đang cài bản {u.get('latest')}. App sẽ tự tắt rồi mở lại sau khoảng 1 phút."
        elif phase == "error" and err_msg:
            text = f"⚠ Cập nhật lỗi: {err_msg}"
        elif phase == "error":
            text = (f"✨ Có bản mới {u.get('latest')} (đang dùng {state.get('app_version')}). "
                    "Cập nhật ngay trên app, dữ liệu và bản quyền giữ nguyên.") if u.get("available") else (
                "⚠ Lần cập nhật trước chưa hoàn tất. Bấm Cập nhật ngay để thử lại.")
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
        if (self.state or {}).get("update", {}).get("phase") == "installing":
            self.timer.stop()
            self.feature_timer.stop()
            if hasattr(self, "events"):
                self.events.stop()
            event.accept()
            return
        running = sum((self.state or {}).get("totals", {}).get(k, 0) for k in ("running",))
        text = f"Tắt {DISPLAY_NAME}?" + (" Tác vụ đang chạy sẽ dừng; tác vụ đã gửi cần kiểm tra lại trên Muse." if running else "")
        if QMessageBox.question(self, "Tắt", text) != QMessageBox.Yes:
            event.ignore()
            return
        self.timer.stop()
        self.feature_timer.stop()
        if hasattr(self, "events"):
            self.events.stop()
        if self.current is not None:
            try:
                self.current.on_hide()
            except Exception:
                pass
        event.accept()


def run(origin, title=DISPLAY_NAME, icon=None, argv=None):
    """Mở cửa sổ Qt nối vào backend đang chạy tại origin. Trả mã thoát khi đóng cửa sổ."""
    app = QApplication.instance() or QApplication(argv or sys.argv)
    app.setApplicationName("HANA MEDIA")  # khóa lưu cài đặt Qt: giữ nguyên tên cũ
    app.setApplicationDisplayName(DISPLAY_NAME)
    app.setOrganizationName("HANA MEDIA")
    window = MainWindow(ApiClient(origin), title, icon)
    fit_to_screen(window)
    window.show()
    return app.exec()
