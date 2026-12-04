"""Tài khoản Muse (hộp thoại #accounts của bản web).

Bản Qt chỉ quản lý danh sách tài khoản: thêm, bật/tắt, credit, chế độ chat, kiểm tra phiên, bỏ chặn, xóa.
Các thao tác đăng nhập tự động (đăng nhập hàng loạt, tự lấy OTP từ hộp thư) KHÔNG được đưa vào giao diện Qt.
"""
import time

from PySide6.QtWidgets import QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QLineEdit, QSpinBox

from ..base import Page, scroll_page
from ..widgets import button, card, confirm, fill, label, row, table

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


class AccountsPage(Page):
    key = "accounts"
    title = "Tài khoản Muse"

    def __init__(self, window):
        super().__init__(window)
        self._sig = None
        lay = scroll_page(self)
        lay.addWidget(label("Tài khoản Muse", "h1"))
        self.stats = label("", "muted")
        lay.addWidget(self.stats)

        add, al = card()
        al.addWidget(label("Thêm tài khoản", "h2"))
        form = QFormLayout()
        self.email = QLineEdit()
        self.email.setPlaceholderText("Một email, hoặc nhiều email cách nhau bởi dấu phẩy / xuống dòng")
        self.budget = QDoubleSpinBox()
        self.budget.setRange(0, 1_000_000)
        self.budget.setValue(100)
        form.addRow("Email", self.email)
        form.addRow("Credit dự kiến", self.budget)
        al.addLayout(form)
        al.addWidget(row(button("+ Thêm", primary=True, slot=self.add)))
        al.addWidget(label("Đăng nhập Muse: dùng nút Đăng nhập trong bản web (desktop.py --web). Bản Qt không tự đăng nhập "
                           "hay tự lấy mã OTP.", "muted"))
        lay.addWidget(add)

        lst, ll = card()
        self.check_parallel = QSpinBox()
        self.check_parallel.setRange(1, 5)
        self.check_parallel.setValue(2)
        ll.addWidget(row(label("Danh sách", "h2", wrap=False), None, label("Luồng kiểm tra", wrap=False), self.check_parallel,
                         button("Kiểm tra tất cả phiên", slot=self.check_all), stretch_end=False))
        self.table = table(["Email", "Trạng thái", "Phiên", "Kiểm tra", "Việc", "Sử dụng", "Chạy ở", "Credit", "Thao tác"], stretch_col=0)
        ll.addWidget(self.table, 1)
        self.table.setMinimumHeight(420)
        lay.addWidget(lst, 1)

    def on_state(self, state):
        super().on_state(state)
        accounts = state.get("accounts") or []
        badge = self.window.nav_buttons[self.key].badge
        badge.setText(str(len(accounts)))
        badge.setVisible(bool(accounts))
        count = lambda f: sum(1 for a in accounts if f(a))
        self.stats.setText(
            f"Tổng {len(accounts)} · Sẵn sàng {count(lambda a: a.get('state') == 'ready' or (a.get('state') == 'new' and a.get('health') == 'LIVE'))}"
            f" · Cần đăng nhập {count(lambda a: a.get('health') in ('LOGIN_REQUIRED', 'EXPIRED') or a.get('state') == 'attention')}"
            f" · Đang bận {count(lambda a: a.get('state') in ('busy', 'authenticating', 'reviewing', 'checking'))}")
        # Không vẽ lại khi người dùng đang sửa một ô trong bảng (giống bản web).
        if self.table.hasFocus() or (self.table.focusWidget() and self.table.isAncestorOf(self.table.focusWidget())):
            return
        sig = repr([(a.get("id"), a.get("state"), a.get("health"), a.get("enabled"), a.get("budget"), a.get("chat_mode"),
                     a.get("last_checked"), a.get("jobs_assigned"), a.get("jobs_completed"), a.get("jobs_failed"),
                     a.get("video_blocked"), a.get("detail"), a.get("last_error")) for a in accounts])
        if sig == self._sig:
            return
        self._sig = sig
        rows = []
        for a in accounts:
            locked = a.get("state") in LOCKED
            enabled = QCheckBox()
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
            if a.get("state") == "limited" and a.get("limited_until"):
                status += " · đặt lại " + time.strftime("%d/%m", time.localtime(float(a["limited_until"])))
            if a.get("video_blocked"):
                status += " · ⛔ Muse chặn tạo video"
            actions = [button("Lưu", slot=lambda _=False, a=a, e=enabled, b=budget, c=chat: self.save(a, e, b, c)),
                       button("Kiểm tra", slot=lambda _=False, a=a: self.check(a))]
            if a.get("video_blocked"):
                actions.append(button("Bỏ chặn", slot=lambda _=False, a=a: self.unblock(a)))
            actions.append(button("Xóa", danger=True, slot=lambda _=False, a=a: self.delete(a)))
            detail = a.get("last_error") if a.get("last_error") and a.get("last_error") != a.get("detail") else ""
            rows.append([a.get("email", ""), status + (f"\n{a.get('detail')}" if a.get("detail") else ""),
                         HEALTH.get(health(a), health(a)) + (f"\n{detail}" if detail else ""), ago(a.get("last_checked")),
                         f"Chờ {int(a.get('jobs_assigned') or 0)} · Xong {int(a.get('jobs_completed') or 0)} · Lỗi {int(a.get('jobs_failed') or 0)}",
                         enabled, chat, budget, row(*actions)])
        fill(self.table, rows)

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
