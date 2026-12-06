"""Tài khoản Muse (hộp thoại #accounts của bản web).

Bản Qt quản lý danh sách tài khoản: thêm, bật/tắt, credit, chế độ chat, đăng nhập, kiểm tra phiên, bỏ chặn, xóa.
Đăng nhập: mở Chrome riêng của tài khoản (có cửa sổ), điền email rồi NGƯỜI DÙNG tự nhập mã OTP trên Muse.
Không có đăng nhập hàng loạt, không lưu mật khẩu / OTP trong app.
"""
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QVBoxLayout, QWidget)

from .. import icons
from ..api import run_async
from ..base import Page, scroll_page
from ..widgets import (Pill, StatCard, Switch, button, colors, confirm, field, fill, kv_row, label, note, page_header, row, section,
                       stat_row, switch_row, table)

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


def status_of(a):
    """(chữ, kiểu) cho viên trạng thái, ưu tiên thứ người dùng cần làm."""
    h = health(a)
    if a.get("video_blocked"):
        return "Muse chặn tạo video", "danger"
    if a.get("state") == "checking" or h == "CHECKING":
        return "Đang kiểm tra", "info"
    if a.get("state") in LOCKED:
        return STATES.get(a.get("state"), a.get("state")), "accent"
    if h in ("LOGIN_REQUIRED", "EXPIRED"):
        return "Cần đăng nhập", "warn"
    if not a.get("enabled"):
        return "Đang tắt", "muted"
    text = STATES.get(a.get("state"), a.get("state") or "")
    if a.get("state") == "limited" and a.get("limited_until"):
        text += " · đặt lại " + time.strftime("%d/%m", time.localtime(float(a["limited_until"])))
    if a.get("state") == "new" and h == "LIVE":
        return "Sẵn sàng", "ok"
    return text, STATE_KIND.get(a.get("state"), "muted")


class AccountDialog(QDialog):
    """Chi tiết một tài khoản: bật/tắt, credit dự kiến, chế độ chat, số tab, kiểm tra phiên, bỏ chặn, xóa."""

    def __init__(self, page, a):
        super().__init__(page)
        self.page, self.a = page, a
        self.setWindowTitle("Tài khoản Muse")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)
        status, kind = status_of(a)
        lay.addWidget(row(label(a.get("email", ""), "h2", wrap=False), None, Pill("● " + status, kind), stretch_end=False))
        h = health(a)
        lay.addWidget(label(f"Phiên: {HEALTH.get(h, h)} · {ago(a.get('last_checked'))}", "small"))
        if a.get("last_error") or a.get("detail"):
            lay.addWidget(label(str(a.get("last_error") or a.get("detail")), "small"))
        lay.addWidget(label(f"Việc: chờ {int(a.get('jobs_assigned') or 0)} · đang chạy {int(a.get('jobs_running') or 0)} · "
                            f"xong {int(a.get('jobs_completed') or 0)} · lỗi {int(a.get('jobs_failed') or 0)}", "small"))
        locked = a.get("state") in LOCKED
        self.enabled = Switch(checked=bool(a.get("enabled")))
        self.budget = QDoubleSpinBox()
        self.budget.setRange(0, 1_000_000)
        self.budget.setValue(float(a.get("budget") or 0))
        self.chat = QComboBox()
        for v, t in CHAT:
            self.chat.addItem(t, v)
        self.chat.setCurrentIndex(max(0, self.chat.findData(a.get("chat_mode") or "auto")))
        self.threads = QComboBox()
        for n in range(1, 6):
            self.threads.addItem(f"{n} tab", n)
        self.threads.setCurrentIndex(max(0, self.threads.findData(int(a.get("threads") or 1))))
        for w in (self.enabled, self.budget, self.chat, self.threads):
            w.setEnabled(not locked)
        lay.addWidget(switch_row("Bật tài khoản", self.enabled))
        lay.addWidget(field("Credit dự kiến", self.budget))
        lay.addWidget(row(field("Chế độ chat", self.chat), field("Số tab", self.threads), stretch_end=False))
        if locked:
            lay.addWidget(note("Tài khoản đang chạy / đăng nhập: chưa sửa được, đợi xong tác vụ.", "warn", "alert"))
        acts = [button("Đăng nhập", primary=True, icon="user", slot=lambda: (self.page.login(a), self.accept())),
                button("Kiểm tra phiên", icon="refresh", slot=lambda: (self.page.check(a), self.accept()))]
        acts[0].setEnabled(not locked)
        if a.get("video_blocked"):
            acts.append(button("Bỏ chặn", slot=lambda: (self.page.unblock(a), self.accept())))
        acts.append(button("Xóa", danger=True, icon="trash", slot=lambda: (self.page.delete(a), self.accept())))
        lay.addWidget(row(*acts))
        save = button("Lưu", primary=True, icon="check", slot=self.save)
        save.setEnabled(not locked)
        lay.addWidget(row(None, button("Đóng", slot=self.reject), save, stretch_end=False))

    def save(self):
        self.page.save(self.a, self.enabled.isChecked(), self.budget.value(), self.chat.currentData(), self.threads.currentData())
        self.accept()


def _cell(widget):
    holder = QWidget()
    h = QHBoxLayout(holder)
    h.setContentsMargins(8, 0, 8, 0)
    h.addWidget(widget)
    h.addStretch(1)
    return holder


class TrainingDialog(QDialog):
    """Huấn luyện Muse: nhập một tin nhắn (kiến thức, quy tắc, danh sách công cụ…), chọn tài khoản, app gửi lần lượt cho từng
    tài khoản khi rảnh và lưu câu trả lời của Muse."""

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.setWindowTitle("Huấn luyện Muse")
        self.resize(820, 680)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(label("Huấn luyện Muse", "h2"))
        lay.addWidget(note("Nội dung được gửi thành <b>một tin nhắn</b> vào Muse của từng tài khoản đã chọn, lần lượt khi tài khoản "
                           "rảnh (không chen vào video / ảnh đang tạo). Muse chỉ ghi nhớ lâu dài nếu tài khoản bật bộ nhớ / "
                           "cá nhân hóa của Muse. Đã gửi mà lỗi thì <b>không tự gửi lại</b>.", "info", "help"))
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Dán nội dung huấn luyện, ví dụ quy tắc viết prompt, kiến thức, danh sách công cụ…")
        self.text.setMinimumHeight(180)
        lay.addWidget(field("Nội dung huấn luyện", self.text))
        self.count = label("", "muted")
        self.text.textChanged.connect(self._count)
        lay.addWidget(self.count)
        accs = QWidget()
        grid = QGridLayout(accs)
        grid.setContentsMargins(0, 0, 0, 0)
        self.boxes = {}
        for i, a in enumerate(page.accounts):
            box = QCheckBox(a.get("email") or a["id"])
            box.setChecked(bool(a.get("enabled")))
            box.setEnabled(bool(a.get("enabled")))
            grid.addWidget(box, i // 3, i % 3)
            self.boxes[a["id"]] = box
        lay.addWidget(label("Gửi cho tài khoản", "fieldLabel"))
        lay.addWidget(accs if self.boxes else label("Chưa có tài khoản Muse.", "muted"))
        self.send = button("Gửi cho tài khoản đã chọn", primary=True, icon="sparkles", slot=self.start)
        lay.addWidget(row(self.send, button("Hủy lượt đang chờ", slot=self.cancel), None, stretch_end=False))
        self.runs = table(["TÀI KHOẢN", "TRẠNG THÁI", "MUSE TRẢ LỜI / LỖI", ""], stretch_col=2)
        self.runs.setMinimumHeight(180)
        self.runs.setColumnWidth(0, 200)
        self.runs.setColumnWidth(1, 130)
        lay.addWidget(label("Lần huấn luyện gần nhất", "fieldLabel"))
        lay.addWidget(self.runs, 1)
        lay.addWidget(row(None, button("Đóng", slot=self.accept), stretch_end=False))
        self.max_text = 20000
        self.timer = QTimer(self, interval=3000, timeout=self.load)
        self.timer.start()
        self._count()
        self.load()

    def _count(self):
        n = len(self.text.toPlainText().strip())
        self.count.setText(f"{n:,} / {self.max_text:,} ký tự".replace(",", "."))

    def load(self):
        run_async(lambda: self.page.api.get("/api/muse-training"), self.show_runs, lambda _e: None)

    def show_runs(self, data):
        self.max_text = (data or {}).get("max_text") or self.max_text
        trainings = (data or {}).get("trainings") or []
        runs = trainings[0]["runs"] if trainings else []
        kinds = {"done": "ok", "waiting": "muted", "running": "accent", "error": "danger", "uncertain": "warn", "cancelled": "muted"}
        rows = []
        for r in runs:
            act = (button("Gửi lại", slot=lambda _=False, rid=r["id"]: self.retry(rid)) if r["status"] == "error" else "")
            rows.append([r["email"], Pill(r["status_name"], kinds.get(r["status"], "muted")),
                         " ".join(str(r.get("reply") or r.get("error") or "").split())[:300], act])
        fill(self.runs, rows)

    def start(self):
        ids = [i for i, b in self.boxes.items() if b.isChecked()]
        text = self.text.toPlainText().strip()
        if not text:
            self.page.toast("Nhập nội dung huấn luyện trước.", True)
            return
        if not ids:
            self.page.toast("Chọn ít nhất một tài khoản.", True)
            return
        if not confirm(self, f"Gửi nội dung này ({len(text):,} ký tự) cho {len(ids)} tài khoản Muse?".replace(",", ".")):
            return
        self.page.call(lambda: self.page.api.post("/api/muse-training/start", {"text": text, "account_ids": ids}),
                       done=self.show_runs, ok_message=lambda r: f"Đã xếp hàng huấn luyện {r.get('accounts')} tài khoản.")

    def retry(self, run_id):
        self.page.call(lambda: self.page.api.post("/api/muse-training/retry", {"run_id": run_id}), done=self.show_runs,
                       ok_message="Đã xếp hàng gửi lại.")

    def cancel(self):
        self.page.call(lambda: self.page.api.post("/api/muse-training/cancel", {}), done=self.show_runs,
                       ok_message=lambda r: f"Đã hủy {r.get('cancelled', 0)} lượt đang chờ.")

    def done(self, result):
        self.timer.stop()
        super().done(result)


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
        self.search.setFixedWidth(160)
        lay.addWidget(row(self.search, button("Kiểm tra tất cả", icon="refresh", slot=self.check_all),
                          button("Huấn luyện Muse", primary=True, icon="sparkles", slot=self.open_training), None, stretch_end=False))

        self.table = table(["EMAIL", "TRẠNG THÁI", "CREDIT DỰ KIẾN", "CHẾ ĐỘ CHAT", "TAB", "THAO TÁC"], stretch_col=0)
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
        self.budget.setValue(10000)  # = DEFAULT_BUDGET của backend (runner/store.py)
        al.addWidget(field("Email hoặc danh sách email", self.email))
        al.addWidget(field("Credit dự kiến (budget)", self.budget))
        add_btn = button("Thêm tài khoản", primary=True, icon="plus", slot=self.add)
        add_btn.setMinimumHeight(38)
        al.addWidget(add_btn)
        bottom.addWidget(add, 1)
        safe, sl = section("Nhắc nhở an toàn")
        sl.addWidget(note("Bấm Đăng nhập để mở Chrome riêng của tài khoản; tool điền email, bạn tự nhập mã OTP trên Muse. "
                          "App không lưu mật khẩu hay mã OTP.", "muted", "shield"))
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
            status, kind = status_of(a)
            pill = Pill("● " + status, kind)
            h = health(a)
            pill.setToolTip(" · ".join(x for x in (HEALTH.get(h, h), ago(a.get("last_checked")), str(a.get("detail") or "")) if x))
            needs_login = h in ("LOGIN_REQUIRED", "EXPIRED") or a.get("state") in ("new", "attention")
            needs_check = h in ("UNKNOWN", "NETWORK_ERROR")
            free = a.get("state") not in LOCKED + ("checking",)
            if needs_login and free:
                act = button("Đăng nhập", primary=True, icon="user", slot=lambda _=False, a=a: self.login(a))
                act.setToolTip("Mở Chrome của tài khoản này, điền email; bạn tự nhập mã OTP trên cửa sổ Muse.")
            elif needs_check and free:
                act = button("Kiểm tra", icon="refresh", slot=lambda _=False, a=a: self.check(a))
                act.setToolTip("Kiểm tra lại phiên Muse của tài khoản này.")
            else:
                act = button("Chi tiết", icon="chevron-right", slot=lambda _=False, a=a: self.open_detail(a))
            act.setProperty("small", True)
            budget = a.get("budget")
            credit = "—" if budget in (None, "") else f"{float(budget):g}"
            rows.append([a.get("email", ""), _cell(pill), credit, dict(CHAT).get(a.get("chat_mode") or "auto", "Tự động"),
                         str(int(a.get("threads") or 1)), _cell(act)])
        fill(self.table, rows)
        for r_, a in enumerate(shown):
            item = self.table.item(r_, 0)
            if item:
                f = item.font()
                f.setBold(True)
                item.setFont(f)
        hh = self.table.horizontalHeader()
        for col, width in ((1, 190), (2, 130), (3, 130), (4, 70), (5, 140)):
            hh.setSectionResizeMode(col, hh.ResizeMode.Fixed)
            self.table.setColumnWidth(col, width)
        for i in range(len(rows)):
            self.table.setRowHeight(i, 52)
        self.table.setFixedHeight(min(560, self.table.horizontalHeader().height() + 6 + 52 * len(rows)))

    def open_detail(self, a):
        AccountDialog(self, a).exec()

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

    def save(self, a, enabled, budget, chat, threads, done=None):
        self.post("/api/accounts/update", {"id": a["id"], "enabled": enabled, "budget": budget, "chat_mode": chat, "threads": threads},
                  done=done, ok_message="Đã lưu credit dự kiến, chế độ chat và số tab.")

    def login(self, a):
        self.post("/api/login", {"id": a["id"]}, ok_message="Đang mở Chrome của tài khoản. Nhập mã OTP trực tiếp trên cửa sổ Muse "
                                                           "(tool chờ tối đa 5 phút), xong tool tự nhận phiên.")

    def check(self, a):
        self.post("/api/accounts/check", {"id": a["id"]}, ok_message=lambda r: (
            "Đang kiểm tra phiên Muse của tài khoản này." if r.get("queued") else
            "Tài khoản đang chạy: không kiểm tra để khỏi chen vào tác vụ." if r.get("busy") else "Tài khoản đã có trong hàng kiểm tra."))

    def open_training(self):
        TrainingDialog(self).exec()

    def check_all(self):
        self.post("/api/accounts/check-all", {}, ok_message=lambda r: (
            f"Đã xếp hàng kiểm tra {r.get('queued')} tài khoản" + (f", bỏ qua {len(r['busy'])} tài khoản đang chạy" if r.get("busy") else "") + "."))

    def unblock(self, a):
        if confirm(self, "Bỏ chặn tài khoản này? Chỉ bỏ chặn khi chắc chắn tài khoản đã tạo được video trên Muse, "
                         "nếu không prompt gửi tới sẽ lại bị từ chối."):
            self.post("/api/accounts/unblock", {"id": a["id"]}, ok_message="Đã bỏ chặn tài khoản.")

    def delete(self, a):
        if confirm(self, f"Xóa tài khoản {a.get('email')}?\n\nTool đóng phiên Chrome và xóa phiên đăng nhập của tài khoản này "
                         "trên máy. Prompt đang chờ sẽ được chia cho tài khoản khác. Video đã tải vẫn giữ nguyên."):
            self.post("/api/accounts/delete", {"id": a["id"]}, ok_message=lambda r: f"Đã xóa tài khoản {r.get('email')}.")
