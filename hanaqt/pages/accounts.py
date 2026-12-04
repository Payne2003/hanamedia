"""Tài khoản Muse (hộp thoại #accounts của bản web).

Bản Qt chỉ quản lý danh sách tài khoản: thêm, bật/tắt, credit, chế độ chat, kiểm tra phiên, bỏ chặn, xóa.
Các thao tác đăng nhập tự động (đăng nhập hàng loạt, tự lấy OTP từ hộp thư) KHÔNG được đưa vào giao diện Qt.
"""
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QHBoxLayout, QLineEdit, QMenu, QSpinBox, QToolButton, QWidget

from .. import icons
from ..base import Page, scroll_page
from ..widgets import (Pill, StatCard, Switch, button, colors, confirm, field, fill, kv_row, label, note, page_header, row, section,
                       stat_row, table)

STATES = {"new": "Chưa kiểm tra", "authenticating": "Đang đăng nhập", "ready": "Sẵn sàng", "busy": "Đang chạy",
          "attention": "Cần kiểm tra", "limited": "Hết hạn mức", "reviewing": "Đang mở kiểm tra", "checking": "Đang kiểm tra phiên"}
HEALTH = {"LIVE": "LIVE · phiên OK", "CHECKING": "Đang kiểm tra", "LOGIN_REQUIRED": "Cần đăng nhập", "EXPIRED": "Phiên hết hạn",
          "BUSY": "Đang bận", "NETWORK_ERROR": "Lỗi mạng", "RATE_LIMITED": "Bị giới hạn (429)", "UNKNOWN": "Chưa rõ"}
CHAT = [("auto", "Tự động"), ("main", "Đoạn chat chính"), ("side", "Đoạn chat phụ")]
LOCKED = ("busy", "authenticating", "reviewing")


def ago(t):
    if not t:
        return "chưa kiểm tra"
    s = max(0, round(time.time() - float(t)))
    if s < 60:
        return "vừa xong"
    if s < 3600:
        return f"{s // 60} phút trước"
    if s < 86400:
        return f"{s // 3600} giờ trước"
    return time.strftime("%d/%m/%Y %H:%M", time.localtime(float(t)))


def health(a):
    return "BUSY" if a.get("state") in LOCKED and a.get("health") != "CHECKING" else (a.get("health") or "UNKNOWN")


STATE_KIND = {"ready": "ok", "busy": "accent", "authenticating": "accent", "reviewing": "info", "checking": "info",
              "attention": "warn", "limited": "warn", "new": "muted"}


def _cell(widget):
    holder = QWidget()
    h = QHBoxLayout(holder)
    h.setContentsMargins(8, 0, 8, 0)
    h.addWidget(widget)
    h.addStretch(1)
    return holder


class AccountsPage(Page):
    key = "accounts"
    title = "Tài khoản Muse"

    def __init__(self, window):
        super().__init__(window)
        self._sig = None
        self.accounts = []
        lay = scroll_page(self)
        lay.addWidget(page_header("Muse / Account management", "Tài khoản Muse",
                                  "Mỗi tài khoản có phiên Chrome riêng · Không lưu mật khẩu."))
        self.st_total = StatCard("users", "Tổng tài khoản", "0")
        self.st_ready = StatCard("check", "Sẵn sàng", "0")
        self.st_busy = StatCard("zap", "Đang bận", "0")
        self.st_login = StatCard("alert", "Cần đăng nhập", "0")
        lay.addWidget(stat_row(self.st_total, self.st_ready, self.st_busy, self.st_login))

        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm email…")
        self.search.setFixedWidth(220)
        self.search.addAction(icons.icon("search", colors()["muted"]), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(lambda _t: (setattr(self, "_sig", None), self.render()))
        self.check_parallel = QSpinBox()
        self.check_parallel.setRange(1, 5)
        self.check_parallel.setValue(2)
        self.check_parallel.setToolTip("Số phiên kiểm tra cùng lúc")
        lay.addWidget(row(self.search, button("Kiểm tra tất cả", icon="refresh", slot=self.check_all), label("Luồng", "small", wrap=False),
                          self.check_parallel, None, stretch_end=False))

        self.table = table(["EMAIL", "TRẠNG THÁI", "PHIÊN", "CREDIT DỰ KIẾN", "CHẾ ĐỘ CHAT", "VIỆC", "BẬT", "THAO TÁC"], stretch_col=0)
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(54)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setMinimumHeight(240)
        lay.addWidget(self.table)
        self.empty = note("Chưa có tài khoản Muse nào. Thêm email ở khung bên dưới.", "accent", "users")
        lay.addWidget(self.empty)

        bottom = QHBoxLayout()
        bottom.setSpacing(14)
        add, al = section("Thêm tài khoản")
        self.email = QLineEdit()
        self.email.setPlaceholderText("Một email, hoặc nhiều email cách nhau bởi dấu phẩy / xuống dòng")
        self.budget = QDoubleSpinBox()
        self.budget.setRange(0, 1_000_000)
        self.budget.setValue(100)
        al.addWidget(field("Email hoặc danh sách email", self.email))
        al.addWidget(field("Credit dự kiến (budget)", self.budget))
        add_btn = button("Thêm tài khoản", primary=True, icon="plus", slot=self.add)
        add_btn.setMinimumHeight(38)
        al.addWidget(add_btn)
        bottom.addWidget(add, 1)
        safe, sl = section("Nhắc nhở an toàn")
        sl.addWidget(note("Nếu đăng nhập hoặc kiểm tra thất bại, mở đúng Chrome phiên tài khoản và đăng nhập thủ công. "
                          "Bản Qt không lưu mật khẩu, không tự đăng nhập hay tự lấy mã OTP — đăng nhập Muse dùng bản web "
                          "(desktop.py --web).", "accent", "shield"))
        self.kv_check = kv_row("Phiên kiểm tra")
        self.kv_credit = kv_row("Credit sử dụng", label("Chỉ số dự kiến", "kvValue", wrap=False))
        self.kv_data = kv_row("Dữ liệu", label("Lưu cục bộ", "kvValue", wrap=False))
        for w in (self.kv_check, self.kv_credit, self.kv_data):
            sl.addWidget(w)
        bottom.addWidget(safe, 1)
        lay.addLayout(bottom)
        lay.addStretch(1)

    def on_state(self, state):
        super().on_state(state)
        accounts = self.accounts = state.get("accounts") or []
        badge = self.window.nav_buttons[self.key].badge
        badge.setText(str(len(accounts)))
        badge.setVisible(bool(accounts))
        count = lambda f: sum(1 for a in accounts if f(a))
        self.st_total.set(str(len(accounts)))
        self.st_ready.set(str(count(lambda a: a.get("state") == "ready" or (a.get("state") == "new" and a.get("health") == "LIVE"))))
        self.st_busy.set(str(count(lambda a: a.get("state") in ("busy", "authenticating", "reviewing", "checking"))))
        self.st_login.set(str(count(lambda a: a.get("health") in ("LOGIN_REQUIRED", "EXPIRED") or a.get("state") == "attention")))
        checking = count(lambda a: a.get("state") == "checking" or a.get("health") == "CHECKING")
        last = max((float(a.get("last_checked") or 0) for a in accounts), default=0)
        self.kv_check.value.setText(f"Đang kiểm tra {checking}" if checking else ago(last) if last else "Chưa chạy")
        self.render()

    def render(self):
        accounts = self.accounts
        # Không vẽ lại khi người dùng đang sửa một ô trong bảng (giống bản web).
        fw = self.table.focusWidget()
        if self.table.hasFocus() or (fw and fw.hasFocus() and self.table.isAncestorOf(fw)):
            return
        q = self.search.text().strip().lower()
        shown = [a for a in accounts if not q or q in str(a.get("email") or "").lower()]
        sig = repr([(a.get("id"), a.get("state"), a.get("health"), a.get("enabled"), a.get("budget"), a.get("chat_mode"),
                     a.get("last_checked"), a.get("jobs_assigned"), a.get("jobs_completed"), a.get("jobs_failed"),
                     a.get("video_blocked"), a.get("detail"), a.get("last_error")) for a in shown])
        if sig == self._sig:
            return
        self._sig = sig
        self.empty.setVisible(not accounts)
        self.table.setVisible(bool(accounts))
        rows = []
        for a in shown:
            locked = a.get("state") in LOCKED
            enabled = Switch()
            enabled.setChecked(bool(a.get("enabled")))
            enabled.setEnabled(not locked)
            chat = QComboBox()
            for v, t in CHAT:
                chat.addItem(t, v)
            chat.setCurrentIndex(max(0, chat.findData(a.get("chat_mode") or "auto")))
            chat.setEnabled(a.get("state") not in LOCKED + ("checking",))
            budget = QDoubleSpinBox()
            budget.setRange(0, 1_000_000)
            budget.setValue(float(a.get("budget") or 0))
            budget.setEnabled(not locked)
            status = STATES.get(a.get("state"), a.get("state"))
            kind = STATE_KIND.get(a.get("state"), "muted")
            if a.get("state") == "limited" and a.get("limited_until"):
                status += " · đặt lại " + time.strftime("%d/%m", time.localtime(float(a["limited_until"])))
            if a.get("video_blocked"):
                status, kind = "Muse chặn tạo video", "danger"
            pill = Pill(status, kind)
            pill.setToolTip(str(a.get("detail") or ""))
            h = health(a)
            detail = a.get("last_error") if a.get("last_error") and a.get("last_error") != a.get("detail") else ""
            sess = label(f"{HEALTH.get(h, h)} · {ago(a.get('last_checked'))}", "small", wrap=False)
            sess.setToolTip(str(detail or ""))
            more = QToolButton()
            more.setText("⋯")
            more.setObjectName("topIcon")
            more.setPopupMode(QToolButton.InstantPopup)
            menu = QMenu(more)
            menu.addAction("Kiểm tra phiên", lambda a=a: self.check(a))
            if a.get("video_blocked"):
                menu.addAction("Bỏ chặn", lambda a=a: self.unblock(a))
            menu.addSeparator()
            menu.addAction("Xóa tài khoản", lambda a=a: self.delete(a))
            more.setMenu(menu)
            save = button("Lưu", icon="check", slot=lambda _=False, a=a, e=enabled, b=budget, c=chat: self.save(a, e, b, c))
            save.setObjectName("small")
            acts = row(save, more, stretch_end=False)
            rows.append([a.get("email", ""), _cell(pill), sess, budget, chat,
                         f"Chờ {int(a.get('jobs_assigned') or 0)} · Xong {int(a.get('jobs_completed') or 0)} · Lỗi {int(a.get('jobs_failed') or 0)}",
                         _cell(enabled), acts])
        fill(self.table, rows)
        hh = self.table.horizontalHeader()
        for col, width in ((1, 180), (2, 190), (3, 120), (4, 130), (5, 170), (6, 64), (7, 118)):
            hh.setSectionResizeMode(col, hh.ResizeMode.Fixed)
            self.table.setColumnWidth(col, width)
        for i in range(len(rows)):
            self.table.setRowHeight(i, 54)
        self.table.setFixedHeight(min(560, self.table.horizontalHeader().height() + 6 + 54 * len(rows)))

    def add(self):
        emails = [e for e in self.email.text().replace(";", ",").replace("\n", ",").replace(" ", ",").split(",") if e]
        if not emails:
            return self.toast("Nhập email tài khoản.", True)
        budget = self.budget.value()
        if len(emails) == 1:
            body = {"email": emails[0], "mailbox": "", "budget": budget}
            msg = "Đã thêm tài khoản."
        else:
            body = {"emails": "\n".join(emails), "budget": budget}
            msg = lambda r: (f"Đã thêm {r.get('added')} tài khoản" + (f" · bỏ qua {r['duplicate']} email trùng" if r.get("duplicate") else "")
                             + (f" · {r['invalid_count']} email sai: {', '.join(r.get('invalid') or [])}" if r.get("invalid_count") else ""))
        self.post("/api/accounts", body, done=lambda _r: self.email.clear(), ok_message=msg)

    def save(self, a, enabled, budget, chat):
        self.post("/api/accounts/update", {"id": a["id"], "enabled": enabled.isChecked(), "budget": budget.value(),
                                           "chat_mode": chat.currentData()}, ok_message="Đã lưu credit dự kiến và số tab.")

    def check(self, a):
        self.post("/api/accounts/check", {"id": a["id"]}, ok_message=lambda r: (
            "Đang kiểm tra phiên Muse của tài khoản này." if r.get("queued") else
            "Tài khoản đang chạy: không kiểm tra để khỏi chen vào tác vụ." if r.get("busy") else "Tài khoản đã có trong hàng kiểm tra."))

    def check_all(self):
        self.post("/api/accounts/check-all", {"parallel": self.check_parallel.value()}, ok_message=lambda r: (
            f"Đã xếp hàng kiểm tra {r.get('queued')} tài khoản" + (f", bỏ qua {len(r['busy'])} tài khoản đang chạy" if r.get("busy") else "") + "."))

    def unblock(self, a):
        if confirm(self, "Bỏ chặn tài khoản này? Chỉ bỏ chặn khi chắc chắn tài khoản đã tạo được video trên Muse, "
                         "nếu không prompt gửi tới sẽ lại bị từ chối."):
            self.post("/api/accounts/unblock", {"id": a["id"]}, ok_message="Đã bỏ chặn tài khoản.")

    def delete(self, a):
        if confirm(self, f"Xóa tài khoản {a.get('email')}?\n\nTool đóng phiên Chrome và xóa phiên đăng nhập của tài khoản này "
                         "trên máy. Prompt đang chờ sẽ được chia cho tài khoản khác. Video đã tải vẫn giữ nguyên."):
            self.post("/api/accounts/delete", {"id": a["id"]}, ok_message=lambda r: f"Đã xóa tài khoản {r.get('email')}.")
