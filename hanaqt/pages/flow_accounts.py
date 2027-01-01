"""Google Flow profiles shared with Claim Studio."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QInputDialog, QLineEdit

from ..base import Page, scroll_page
from ..settings_store import prefs
from ..widgets import StatCard, button, confirm, fill, label, page_header, row, stat_row, table


def selected_profiles():
    ids = str(prefs.get("claim-flow-selection", "1")).split(",")
    return {i for i in range(1, 11) if str(i) in ids}


def save_selection(numbers):
    prefs.set("claim-flow-selection", ",".join(str(i) for i in sorted(numbers)))


def profile_names():
    stored = prefs.get_json("flow-profile-names", {})
    return {i: stored[str(i)] for i in range(1, 11) if str(i) in stored}


class FlowAccountsPage(Page):
    key = "flow_accounts"
    title = "Tài khoản Google Flow"

    def __init__(self, window):
        super().__init__(window)
        self.data = {}
        self.checks = {}
        self.pending = set()
        self.loading = False
        self.running = False
        self.signature = None
        layout = scroll_page(self)
        layout.addWidget(page_header("Google Flow", self.title,
                                     "Chọn hồ sơ dùng cho Claim Studio. Đóng cửa sổ đăng nhập trước khi kiểm tra hoặc chạy."))
        self.total = StatCard("users", "Tổng tài khoản", "0")
        self.selected = StatCard("check", "Đã chọn", "0")
        self.busy = StatCard("zap", "Đang chạy", "0")
        self.waiting = StatCard("alert", "Chờ phục hồi", "0")
        layout.addWidget(stat_row(self.total, self.selected, self.busy, self.waiting))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm tên hoặc email")
        self.search.setMaximumWidth(260)
        self.search.setMinimumWidth(170)
        self.search.textChanged.connect(self.render)
        self.add_btn = button("Thêm tài khoản", primary=True, icon="plus", slot=self.add_account)
        self.add_btn.setEnabled(False)
        layout.addWidget(row(self.search, self.add_btn, button("Làm mới", icon="refresh", slot=self.reload),
                             button("Mở Claim Studio", icon="film", slot=lambda: window.show_page("claim_studio"))))
        self.table = table(["CHẠY", "HỒ SƠ / EMAIL", "TRẠNG THÁI", "XONG / LỖI / XEM LẠI", "THAO TÁC"], stretch_col=1)
        self.table.setMinimumHeight(320)
        self.table.verticalHeader().setMinimumSectionSize(52)
        layout.addWidget(self.table)
        self.note = label("Đang tải tài khoản…", "muted")
        layout.addWidget(self.note)
        self.timer = QTimer(self, interval=3000, timeout=self.reload)

    def on_show(self):
        super().on_show()
        self.reload()
        self.timer.start()

    def on_hide(self):
        self.timer.stop()
        super().on_hide()

    def reload(self):
        if self.loading:
            return
        self.loading = True
        self.call(lambda: self.api.get("/api/claim-studio/accounts"), self.loaded,
                  refresh=False, on_error=self.failed)

    def failed(self, error):
        self.loading = False
        self.note.setText(f"Không tải được tài khoản Flow. {error}")

    def loaded(self, result):
        self.loading = False
        self.running = result["running"]
        self.data = {a["id"]: a for a in result["accounts"]}
        self.render()

    def listed(self):
        hidden = set(prefs.get_json("flow-profile-hidden", []))
        existing = {n for n, a in self.data.items() if a["exists"]}
        return ((existing | {1} | set(profile_names())) - hidden) | selected_profiles()

    def select(self, number, checked):
        selected = selected_profiles()
        if checked:
            selected.add(number)
        else:
            selected.discard(number)
        save_selection(selected)
        self.selected.set(len(selected))

    def edit(self, number, adding=False):
        names = profile_names()
        name, ok = QInputDialog.getText(self, f"Flow {number}", "Tên hoặc email tài khoản",
                                       text=names.get(number, f"Flow {number}"))
        if not ok or not name.strip():
            return
        names[number] = name.strip()[:100]
        prefs.set_json("flow-profile-names", names)
        if adding:
            prefs.set_json("flow-profile-hidden", [n for n in prefs.get_json("flow-profile-hidden", []) if n != number])
            self.select(number, True)
        self.render()

    def add_account(self):
        available = sorted(set(self.data) - self.listed())
        if not available:
            return
        items = [f"Flow {n}" + (" · Hồ sơ đã có" if self.data[n]["exists"] else " · Hồ sơ mới") for n in available]
        item, ok = QInputDialog.getItem(self, "Thêm tài khoản", "Chọn hồ sơ Chrome", items, 0, False)
        if ok:
            self.edit(available[items.index(item)], True)

    def remove(self, number):
        if not confirm(self, f"Gỡ Flow {number} khỏi danh sách và bỏ chọn trong Claim? Hồ sơ Chrome vẫn được giữ trên máy."):
            return
        names = profile_names()
        names.pop(number, None)
        prefs.set_json("flow-profile-names", names)
        prefs.set_json("flow-profile-hidden", sorted(set(prefs.get_json("flow-profile-hidden", [])) | {number}))
        self.select(number, False)
        self.checks.pop(number, None)
        self.render()

    def action(self, number, action):
        if number in self.pending:
            return
        self.pending.add(number)
        self.checks.pop(number, None)
        self.render()

        def finish(result):
            self.pending.discard(number)
            if action == "check":
                self.checks[number] = result
            elif action == "login":
                self.toast(f"Đăng nhập Flow {number}, đóng Chrome rồi bấm Kiểm tra.")
            self.reload()
            self.render()

        def failed(error):
            self.pending.discard(number)
            self.toast(str(error), True)
            self.render()

        self.call(lambda: self.api.post("/api/claim-studio/" + action, {"account": number}, timeout=120),
                  finish, refresh=False, on_error=failed)

    def render(self):
        names = profile_names()
        listed = self.listed()
        selected = selected_profiles()
        query = self.search.text().strip().casefold()
        signature = repr((self.data, self.running, self.pending, self.checks, names, listed, selected, query))
        if self.signature == signature:
            return
        self.signature = signature
        self.total.set(len(listed))
        self.selected.set(len(selected))
        self.busy.set(sum(a["state"] in ("running", "delay", "break") for a in self.data.values()))
        self.waiting.set(sum(a["state"] == "waiting" for a in self.data.values()))
        self.add_btn.setEnabled(bool(set(self.data) - listed) and not self.running)
        rows = []
        reasons = []
        states = {"running": "Đang chạy", "delay": "Chờ ảnh tiếp", "break": "Nghỉ giữa đợt", "full": "Đầy lượt tạo",
                  "waiting": "Chờ phục hồi", "checking": "Đang kiểm tra", "stopped": "Đã dừng", "finished": "Đã kết thúc"}
        for n in sorted(listed & self.data.keys()):
            account = self.data[n]
            check = self.checks.get(n, {})
            name = names.get(n, f"Flow {n}")
            if name != f"Flow {n}":
                name = f"Flow {n} · {name}"
            if check.get("email") and check["email"] != name:
                name += "\n" + check["email"]
            if query not in f"Flow {n} {name}".casefold():
                continue
            box = QCheckBox()
            box.setChecked(n in selected)
            box.setEnabled(not self.running)
            box.toggled.connect(lambda value, i=n: self.select(i, value))
            waiting = account["state"] == "waiting"
            if waiting:
                reasons.append(f"Flow {n} — {account['reason']}")
            status = check.get("status") or ("Chưa kiểm tra" if account["exists"] else "Cần đăng nhập")
            if self.running or account["state"] == "checking":
                status = states.get(account["state"], status)
            if n in self.pending:
                status = "Đang xử lý…"
            login = button("Đăng nhập", slot=lambda _, i=n: self.action(i, "login"))
            login.setMinimumWidth(98)
            login.setEnabled(not self.running or waiting)
            check_btn = button("Tiếp tục" if waiting else "Kiểm tra",
                               slot=lambda _, i=n, w=waiting: self.action(i, "resume" if w else "check"))
            check_btn.setEnabled(waiting or not self.running)
            remove = button("Gỡ", danger=True, slot=lambda _, i=n: self.remove(i))
            remove.setEnabled(not self.running)
            actions = row(login, check_btn, button("Sửa tên", slot=lambda _, i=n: self.edit(i)), remove, stretch_end=False)
            for index in range(actions.layout().count()):
                actions.layout().itemAt(index).widget().setProperty("small", True)
            actions.setEnabled(n not in self.pending)
            counts = f"{account['done']} / {account['error']} / {account['review']}"
            rows.append([box, name, status, counts, actions])
        fill(self.table, rows)
        self.note.setText("\n".join(reasons) or ("Thống kê thuộc đợt Claim hiện tại hoặc gần nhất trong phiên này."
                                                 if rows else "Không có tài khoản phù hợp."))
