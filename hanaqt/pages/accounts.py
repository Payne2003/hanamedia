"""Tài khoản Muse (hộp thoại #accounts của bản web).

Bản Qt quản lý danh sách tài khoản: thêm, bật/tắt, credit, chế độ chat, đăng nhập, kiểm tra phiên, bỏ chặn, xóa.
Đăng nhập: mở Chrome riêng của tài khoản (có cửa sổ), điền email rồi NGƯỜI DÙNG tự nhập mã OTP trên Muse.
Không có đăng nhập hàng loạt, không lưu mật khẩu / OTP trong app.
"""
from pathlib import Path
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QGridLayout, QHBoxLayout,
                               QLineEdit, QPlainTextEdit, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .. import icons
from ..api import run_async
from ..base import Page, scroll_page
from ..widgets import (Pill, StatCard, Switch, button, colors, confirm, field, fill, kv_row, label, note, page_header, row, section,
                       stat_row, switch_row, table)

STATES = {"new": "Chưa kiểm tra", "authenticating": "Đang đăng nhập", "ready": "Sẵn sàng", "busy": "Đang chạy",
          "attention": "Cần kiểm tra", "limited": "Hết hạn mức", "reviewing": "Đang mở kiểm tra", "checking": "Đang kiểm tra phiên"}
HEALTH = {"LIVE": "LIVE · phiên OK", "QUOTA_LIMITED": "Hết giới hạn hôm nay", "CHECKING": "Đang kiểm tra",
          "LOGIN_REQUIRED": "Cần đăng nhập", "EXPIRED": "Phiên hết hạn",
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
        until = float(a["limited_until"])
        rem = until - time.time()
        if 0 < rem <= 48 * 3600:
            hrs = int(rem // 3600)
            mins = int((rem % 3600) // 60)
            text += f" · còn {hrs}g {mins}p" if hrs else f" · còn {max(1, mins)}p"
        elif rem > 0:
            text += " · đặt lại " + time.strftime("%d/%m", time.localtime(until))
        else:
            text = "Hạn mức sắp mở lại"
    if a.get("state") == "new" and h == "LIVE":
        return "Sẵn sàng", "ok"
    return text, STATE_KIND.get(a.get("state"), "muted")


BADGES = {  # khóa -> (chữ trên nhãn, kiểu màu)
    "LIVE": ("LIVE", "ok"), "BUSY": ("BẬN", "accent"), "LIMIT": ("LIMIT", "warn"), "DIE": ("DIE", "danger"),
    "BLOCK": ("CHẶN", "danger"), "NEW": ("MỚI", "muted"), "OFF": ("TẮT", "muted"), "CHECK": ("KIỂM TRA", "info"),
}


def badge_of(a):
    """Một nhãn duy nhất cho mỗi tài khoản (LIVE / BẬN / LIMIT / DIE / CHẶN / MỚI / TẮT / KIỂM TRA); ưu tiên điều cần xử lý."""
    h = health(a)
    if not a.get("enabled"):
        return "OFF"
    if a.get("video_blocked"):
        return "BLOCK"
    if a.get("state") == "checking" or h == "CHECKING":
        return "CHECK"
    if a.get("state") in LOCKED:
        return "BUSY"
    if h in ("LOGIN_REQUIRED", "EXPIRED") or a.get("state") == "attention":
        return "DIE"
    if a.get("state") == "limited" or h in ("QUOTA_LIMITED", "RATE_LIMITED"):
        return "LIMIT"
    if h == "LIVE" or a.get("state") == "ready":
        return "LIVE"
    return "NEW"


def reopen_text(a):
    """Giờ tài khoản được dùng lại sau khi hết giới hạn ('' nếu không bị giới hạn)."""
    until = float(a.get("limited_until") or 0)
    if not until:
        return ""
    rem = until - time.time()
    if rem <= 0:
        return "Sắp mở lại"
    return time.strftime("%H:%M %d/%m", time.localtime(until)) + (f" (còn {int(rem // 3600)}g {int(rem % 3600 // 60)}p)" if rem <= 48 * 3600 else "")


def quota_text(a):
    """(chữ ô bảng, chú thích) hạn mức do Muse tự báo khi app hỏi trong chat; '—' nếu chưa hỏi."""
    import json as _json
    from runner.muse_quota import summary
    at = float(a.get("quota_at") or 0)
    if not at:
        return "Chưa hỏi", "Bấm «Hỏi hạn mức Muse» hoặc đợi app tự hỏi khi rảnh."
    try:
        info = _json.loads(a.get("quota_info") or "{}")
    except ValueError:
        info = {}
    text = summary(info) or "Muse không báo được số"
    tip = f"Muse tự báo lúc {time.strftime('%H:%M %d/%m', time.localtime(at))} — có thể sai, hãy đối chiếu với giao diện Muse."
    if a.get("quota_reply"):
        tip += "\nTrả lời gốc: " + str(a["quota_reply"])[:300]
    return text, tip


def recent_text(a):
    """Dòng 'Trạng thái gần nhất': lỗi gần nhất nếu có, không thì chi tiết lần kiểm tra."""
    msg = str(a.get("last_error") or a.get("detail") or "").strip()
    when = ago(a.get("last_checked")) if a.get("last_checked") else ""
    return (msg + (f" · {when}" if when and msg else "")) or when or "—"


PROXY_MODES_UI = [
    ("default", "Mặc định (dùng proxy chung của Muse / mạng máy)"),
    ("direct", "Trực tiếp (không dùng proxy)"),
    ("profile", "Chọn từ Proxy của tôi / Proxy đã mua"),
    ("custom", "Nhập proxy riêng cho tài khoản này"),
    ("standby", "Chờ lượt (Chạy theo lượt tự giao proxy khi tới lượt)"),
    ("briefing", "Đang huấn luyện kịch bản (Chạy theo lượt)"),
]


class AccountDialog(QDialog):
    """Chi tiết một tài khoản: bật/tắt, credit dự kiến, chế độ chat, số tab, proxy riêng, kiểm tra phiên, bỏ chặn, xóa."""

    def __init__(self, page, a):
        super().__init__(page)
        self.page, self.a = page, a
        self.setWindowTitle("Tài khoản Muse")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)
        status, kind = status_of(a)
        lay.addWidget(row(label(a.get("email", ""), "h2", wrap=False), None, Pill("● " + status, kind), stretch_end=False))
        h = health(a)
        lay.addWidget(label(f"Phiên: {HEALTH.get(h, h)} · {ago(a.get('last_checked'))}", "small"))
        if a.get("last_error") or a.get("detail"):
            lay.addWidget(label(str(a.get("last_error") or a.get("detail")), "small"))
        lay.addWidget(label(f"Việc: hôm nay {int(a.get('jobs_today') or 0)} · chờ {int(a.get('jobs_assigned') or 0)} · "
                            f"đang chạy {int(a.get('jobs_running') or 0)} · xong {int(a.get('jobs_completed') or 0)} · "
                            f"lỗi {int(a.get('jobs_failed') or 0)}", "small"))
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

        # Proxy riêng cho từng tài khoản Muse
        self.proxy_mode = QComboBox()
        for v, t in PROXY_MODES_UI:
            self.proxy_mode.addItem(t, v)
        cur_mode = a.get("proxy_mode") or "default"
        if cur_mode == "pool":  # chế độ Tự xoay cũ: đã bỏ, vẫn hiện để không tự đổi khi bấm Lưu
            self.proxy_mode.addItem("Tự xoay Pool (đã bỏ — nên chuyển sang Chạy theo lượt)", "pool")
        self.proxy_mode.setCurrentIndex(max(0, self.proxy_mode.findData(cur_mode)))
        self.proxy_profile = QComboBox()
        self._picked_profile = False  # người dùng đã tự chọn proxy khác trong danh sách
        self.proxy_profile.activated.connect(lambda _i: setattr(self, "_picked_profile", True))
        self._populate_profiles(getattr(page, "proxy_profiles", None) or [], a.get("proxy_profile_id") or "")
        self.proxy_input = QLineEdit()
        self.proxy_input.setPlaceholderText("IP:port:user:pass hoặc http://host:port hoặc socks5://host:port")
        cur_custom_ep = a.get("proxy_endpoint") or "" if cur_mode == "custom" else ""
        cur_custom_user = a.get("proxy_username") or "" if cur_mode == "custom" else ""
        self.proxy_custom_info = label(
            (f"Đang dùng: {cur_custom_ep}" + (f" · tài khoản {cur_custom_user}" if cur_custom_user else "")
             + " (để trống ô trên nếu giữ nguyên).") if cur_custom_ep else
            "Mật khẩu proxy được mã hóa trong KeyVault; không lưu dạng rõ.", "small")
        self.proxy_profile_wrap = field("Proxy trong «Proxy của tôi»", self.proxy_profile)
        custom_box = QWidget()
        cbl = QVBoxLayout(custom_box)
        cbl.setContentsMargins(0, 0, 0, 0)
        cbl.setSpacing(4)
        cbl.addWidget(field("Địa chỉ proxy riêng", self.proxy_input))
        cbl.addWidget(self.proxy_custom_info)
        self.proxy_custom_wrap = custom_box

        for w in (self.enabled, self.budget, self.chat, self.threads,
                  self.proxy_mode, self.proxy_profile, self.proxy_input):
            w.setEnabled(not locked)
        lay.addWidget(switch_row("Bật tài khoản", self.enabled))
        lay.addWidget(field("Credit dự kiến", self.budget))
        lay.addWidget(row(field("Chế độ chat", self.chat), field("Số tab", self.threads), stretch_end=False))
        lay.addWidget(field("Proxy riêng của tài khoản", self.proxy_mode))
        lay.addWidget(self.proxy_profile_wrap)
        lay.addWidget(self.proxy_custom_wrap)
        lay.addWidget(label("Đổi proxy sẽ đóng Chrome đang rảnh của tài khoản này và áp dụng ngay ở lần mở kế tiếp.", "small"))
        self.proxy_mode.currentIndexChanged.connect(self._sync_proxy_fields)
        self._sync_proxy_fields()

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

        # Tải mới danh sách Proxy của tôi ở nền để luôn cập nhật (kể cả proxy vừa mua)
        if getattr(page, "api", None) and getattr(page.api, "ready", True):
            run_async(lambda: page.api.get("/api/proxy/profiles"),
                      lambda data: self._populate_profiles((data or {}).get("items") or [], a.get("proxy_profile_id") or ""),
                      lambda _e: None)

    def _populate_profiles(self, items, selected_id=""):
        # Danh sách nhớ sẵn có thể thiếu proxy của tài khoản: ô chọn rơi về dòng đầu, không được coi đó là lựa chọn.
        current_selected = (self._picked_profile and self.proxy_profile.currentData()) or selected_id
        self.proxy_profile.clear()
        if not items:
            self.proxy_profile.addItem("Chưa có proxy trong «Proxy của tôi»", "")
            return
        for item in items:
            ep = str(item.get("endpoint") or "").split("://", 1)[-1]
            user = f" · {item['username']}" if item.get("username") else ""
            tag = " [Hết hạn]" if item.get("status") == "expired" else ""
            self.proxy_profile.addItem(f"{item.get('name') or ep} ({ep}{user}){tag}", item.get("id") or "")
        idx = self.proxy_profile.findData(current_selected)
        if idx >= 0:
            self.proxy_profile.setCurrentIndex(idx)

    def _sync_proxy_fields(self):
        mode = self.proxy_mode.currentData() or "default"
        self.proxy_profile_wrap.setVisible(mode == "profile")
        self.proxy_custom_wrap.setVisible(mode == "custom")

    def save(self):
        mode = self.proxy_mode.currentData() or "default"
        pid = self.proxy_profile.currentData() or "" if mode == "profile" else ""
        raw = self.proxy_input.text().strip() if mode == "custom" else ""
        if mode == "profile" and not pid:
            self.page.toast("Chưa chọn proxy trong danh sách «Proxy của tôi».", True)
            return
        if mode == "custom" and not raw and not (self.a.get("proxy_mode") == "custom" and self.a.get("proxy_endpoint")):
            self.page.toast("Nhập địa chỉ proxy riêng (IP:port:user:pass hoặc http://host:port).", True)
            return
        self.page.save(self.a, self.enabled.isChecked(), self.budget.value(),
                       self.chat.currentData(), self.threads.currentData(),
                       proxy_mode=mode, proxy_profile_id=pid, proxy_raw=raw)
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


class BulkProxyDialog(QDialog):
    """Quản lý & nhập Proxy hàng loạt (Proxy Pool): dán nhiều dòng proxy, kiểm tra sống/chết song song,
    xóa proxy chết và chia 1-1 hoặc bật Chạy theo lượt (N proxy = N tài khoản chạy cùng lúc)."""

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.items = []
        self.setWindowTitle("Proxy hàng loạt & Chạy theo lượt")
        self.setMinimumSize(720, 620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)
        lay.addWidget(label("Proxy hàng loạt & Chạy theo lượt", "h2", wrap=False))
        lay.addWidget(note(
            "Dán nhiều dòng proxy để nhập một lần (mỗi dòng 1 proxy: <b>IP:port:user:pass</b>, <b>IP:port</b>, "
            "<b>http://host:port</b>, <b>socks5://host:port</b> hoặc <b>Tên | IP:port:user:pass</b>). "
            "Mật khẩu được mã hóa trong KeyVault; không cài thêm extension vào Chrome.",
            "accent", "shield",
        ))

        self.setMinimumWidth(860)
        self.resize(900, 660)
        self.prefix = QLineEdit("Proxy")
        self.prefix.setFixedWidth(160)
        self.prefix.setPlaceholderText("Tiền tố tên (vd: VN, US)")
        self.bulk_text = QPlainTextEdit()
        self.bulk_text.setPlaceholderText("Ví dụ:\n45.10.20.30:8080:user1:pass1\n45.10.20.31:8080:user2:pass2\nVN #03 | 103.1.2.3:3128:u3:p3")
        self.bulk_text.setFixedHeight(105)
        lay.addWidget(row(label("Danh sách proxy cần nhập", "fieldLabel"), None,
                          label("Nhãn tên:", "small"), self.prefix, stretch_end=False))
        lay.addWidget(self.bulk_text)
        lay.addWidget(row(
            button("Nhập hàng loạt", primary=True, icon="plus", slot=self.import_bulk),
            button("Tải từ file .txt", icon="upload", slot=self.load_from_file),
            button("Kiểm tra sống/chết tất cả", icon="refresh", slot=self.check_all),
            button("Xóa proxy chết", danger=True, icon="trash", slot=self.delete_failed),
            button("Xóa tất cả", danger=True, icon="trash", slot=self.delete_all),
            None, stretch_end=False,
        ))

        self.summary = label("Đang tải danh sách proxy…", "small")
        lay.addWidget(self.summary)
        self.table = table(["TÊN", "ĐỊA CHỈ", "LOẠI", "TRẠNG THÁI", "THAO TÁC"], stretch_col=1)
        self.table.setMinimumHeight(220)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.cellDoubleClicked.connect(self._row_double_clicked)
        lay.addWidget(self.table, 1)

        self.only_default = QCheckBox("Chỉ chia cho tài khoản đang để Mặc định (giữ nguyên nick đã gắn proxy riêng)")
        self.only_default.setChecked(True)
        lay.addWidget(self.only_default)
        lay.addWidget(row(
            button("Chia 1-1 cho tài khoản", primary=True, icon="users", slot=lambda: self.assign_bulk("profile")),
            button("Chạy theo lượt bằng các proxy này", icon="sparkles", slot=self.open_rotation),
            button("Về Mặc định", icon="refresh", slot=lambda: self.assign_bulk("default")),
            None, button("Đóng", slot=self.accept), stretch_end=False,
        ))

        self._reloading = False
        self._poll = QTimer(self)
        self._poll.setInterval(2500)
        self._poll.timeout.connect(self.reload)
        self._poll.start()
        self.reload()

    def closeEvent(self, event):
        self._poll.stop()
        super().closeEvent(event)

    def done(self, result):  # nút «Đóng» và phím Esc không đi qua closeEvent
        self._poll.stop()
        super().done(result)

    def _row_double_clicked(self, row_idx, _col):
        if 0 <= row_idx < len(self.items):
            self.edit_one(self.items[row_idx])

    def load_from_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn file danh sách proxy", str(Path.home()), "Tệp văn bản (*.txt *.csv);;Tất cả (*.*)"
        )
        if not path:
            return
        try:
            content = Path(path).read_text(encoding="utf-8", errors="replace").strip()
        except OSError as err:
            self.page.toast(f"Không đọc được file: {err}", True)
            return
        if not content:
            self.page.toast("File rỗng, không có dòng proxy nào.", True)
            return
        existing = self.bulk_text.toPlainText().strip()
        self.bulk_text.setPlainText((existing + "\n" + content) if existing else content)
        self.page.toast(f"Đã nạp {len([x for x in content.splitlines() if x.strip()])} dòng từ {Path(path).name}. Bấm «Nhập hàng loạt» để lưu.")

    def reload(self):
        if self._reloading or not getattr(self.page, "api", None):
            return
        self._reloading = True

        def done(data):
            self._reloading = False
            self._render_list(data)

        def fail(err):
            self._reloading = False
            self.summary.setText(f"Không tải được danh sách proxy: {err}")

        run_async(lambda: self.page.api.get("/api/proxies"), done, fail)

    def _render_list(self, data):
        items = self.items = (data or {}).get("items") or []
        self.page.proxy_profiles = items
        ok_n = sum(1 for i in items if (i.get("check") or {}).get("state") == "ok")
        fail_n = sum(1 for i in items if (i.get("check") or {}).get("state") == "failed")
        chk_n = sum(1 for i in items if (i.get("check") or {}).get("state") == "checking")
        self.summary.setText(
            f"Tổng {len(items)} proxy · Sống (OK): {ok_n} · Lỗi: {fail_n}"
            + (f" · Đang kiểm tra: {chk_n}…" if chk_n else "")
            + (" · Bấm «Sửa» hoặc bấm đúp dòng để chỉnh sửa." if items else " · Chưa có proxy nào — dán danh sách ở trên rồi bấm «Nhập hàng loạt».")
        )
        rows = []
        for item in items:
            chk = item.get("check") or {}
            st = chk.get("state") or ""
            if item.get("status") == "expired":
                pill = Pill("● Hết hạn", "danger")
            elif st == "checking":
                pill = Pill("● Đang kiểm…", "info")
            elif st == "ok":
                ms = chk.get("ms")
                pill = Pill(f"● OK ({ms} ms)" if ms is not None else "● OK", "ok")
            elif st == "failed":
                pill = Pill("● Lỗi", "danger")
            else:
                pill = Pill("● Chưa kiểm", "muted")
            if chk.get("error"):
                pill.setToolTip(str(chk["error"]))
            host = str(item.get("endpoint") or "").split("://", 1)[-1]
            if item.get("username"):
                host += f" ({item['username']})"
            chk_btn = button("Kiểm", icon="refresh", slot=lambda _=False, pid=item["id"]: self.check_one(pid))
            chk_btn.setProperty("small", True)
            edit_btn = button("Sửa", icon="pen", slot=lambda _=False, it=dict(item): self.edit_one(it))
            edit_btn.setProperty("small", True)
            del_btn = button("Xóa", danger=True, icon="trash", slot=lambda _=False, pid=item["id"]: self.delete_one(pid))
            del_btn.setProperty("small", True)
            rows.append([item.get("name", ""), host, item.get("scheme", "HTTP"), _cell(pill),
                         row(chk_btn, edit_btn, del_btn, stretch_end=False)])
        fill(self.table, rows)
        self.table.setColumnWidth(4, 240)

    def edit_one(self, item):
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Sửa proxy — {item.get('name') or item.get('endpoint')}")
        dlg.setMinimumWidth(480)
        fl = QVBoxLayout(dlg)
        fl.setContentsMargins(16, 14, 16, 14)
        fl.setSpacing(10)
        name_ed = QLineEdit(str(item.get("name") or ""))
        name_ed.setPlaceholderText("Tên gợi nhớ (vd: VN #01)")
        fl.addWidget(field("Tên proxy", name_ed))
        proxy_ed = QLineEdit()
        proxy_ed.setPlaceholderText(
            f"Để trống nếu giữ nguyên ({item.get('endpoint')}). Hoặc nhập mới: IP:port:user:pass / http://…"
        )
        fl.addWidget(field("Địa chỉ & tài khoản proxy mới (tùy chọn)", proxy_ed))
        fl.addWidget(label(
            "Mật khẩu cũ được mã hóa an toàn trong KeyVault nên không hiển thị lại. "
            "Chỉ đổi tên thì để trống ô địa chỉ proxy ở trên.",
            "small",
        ))
        save_btn = button("Lưu thay đổi", primary=True, icon="check", slot=dlg.accept)
        fl.addWidget(row(None, button("Hủy", slot=dlg.reject), save_btn, stretch_end=False))
        if dlg.exec() != QDialog.Accepted:
            return
        payload = {"id": item["id"], "name": name_ed.text().strip()}
        raw_proxy = proxy_ed.text().strip()
        if raw_proxy:
            payload["proxy"] = raw_proxy
        self.page.post("/api/proxies/save", payload, done=lambda _r: (self.reload(), self.page.window.refresh()),
                       refresh=False, ok_message="Đã cập nhật proxy.")

    def import_bulk(self):
        text = self.bulk_text.toPlainText().strip()
        if not text:
            return self.page.toast("Dán ít nhất 1 dòng proxy vào ô bên trên.", True)

        def done(res):
            self.bulk_text.clear()
            self.reload()
            self.page.window.refresh()
            err_n = int((res or {}).get("error_count") or 0)
            dup_n = int((res or {}).get("duplicates") or 0)
            add_n = int((res or {}).get("added_count") or 0)
            parts = [f"Đã thêm {add_n} proxy"]
            if dup_n:
                parts.append(f"bỏ qua {dup_n} trùng")
            if err_n:
                first_err = ((res or {}).get("errors") or [{}])[0]
                parts.append(f"{err_n} dòng lỗi (dòng {first_err.get('line')}: {first_err.get('error', '')})")
            self.page.toast(" · ".join(parts) + ".", err_n > 0 and add_n == 0)

        self.page.post("/api/proxies/bulk-import", {"text": text, "prefix": self.prefix.text().strip() or "Proxy"},
                       done=done, refresh=False)

    def check_all(self):
        self.page.post("/api/proxies/check-all", {}, done=lambda _r: self.reload(), refresh=False,
                       ok_message=lambda r: f"Đang kiểm tra {r.get('queued', 0)} proxy trong nền…")

    def check_one(self, pid):
        self.page.post("/api/proxies/check", {"id": pid}, done=lambda _r: self.reload(), refresh=False)

    def delete_one(self, pid):
        if not confirm(self, "Xóa proxy này khỏi danh sách?"):
            return
        self.page.post("/api/proxies/delete", {"id": pid}, done=lambda _r: (self.reload(), self.page.window.refresh()),
                       refresh=False, ok_message="Đã xóa proxy.")

    def delete_failed(self):
        if not confirm(self, "Xóa mọi proxy đang lỗi (kiểm tra không đạt) khỏi danh sách?\n"
                             "Proxy đang gắn tài khoản được giữ lại."):
            return

        def done(r):
            self.reload()
            self.page.window.refresh()
            self.page.toast(
                f"Đã xóa {r.get('deleted', 0)} proxy lỗi"
                + (f" (giữ lại {r['skipped']} proxy đang gắn tài khoản)" if r.get("skipped") else "") + "."
            )
        self.page.post("/api/proxies/delete-failed", {}, done=done, refresh=False)

    def delete_all(self):
        if not self.items:
            return self.page.toast("Danh sách proxy đang trống.")
        if not confirm(self, f"Xóa toàn bộ {len(self.items)} proxy chưa gắn tài khoản?"):
            return

        def done(r):
            self.reload()
            self.page.window.refresh()
            self.page.toast(
                f"Đã xóa {r.get('deleted', 0)} proxy"
                + (f" (giữ lại {r['skipped']} proxy đang gắn tài khoản)" if r.get("skipped") else "") + "."
            )
        self.page.post("/api/proxies/delete-all", {}, done=done, refresh=False)

    def open_rotation(self):
        RotationDialog(self.page, getattr(self.page, "rotation", None),
                       [i for i in self.items if i.get("status") != "expired"]).exec()

    def assign_bulk(self, mode):
        only_def = mode == "profile" and self.only_default.isChecked()  # ô tích chỉ nói về việc chia proxy
        label_map = {
            "profile": "chia 1-1 proxy từ danh sách",
            "default": "đặt về Mặc định",
        }
        if not confirm(self, f"Áp dụng {label_map.get(mode, mode)} cho các tài khoản Muse đang rảnh?"):
            return

        def done(r):
            self.reload()
            self.page.window.refresh()
            msg = f"Đã cập nhật {r.get('updated', 0)} tài khoản"
            if r.get("skipped_busy"):
                msg += f" · bỏ qua {len(r['skipped_busy'])} tài khoản đang chạy"
            if r.get("skipped_existing"):
                msg += f" · giữ nguyên {r['skipped_existing']} nick đã có proxy riêng"
            self.page.toast(msg + ".")

        self.page.post("/api/proxies/assign-accounts", {"mode": mode, "only_default": only_def}, done=done)


def turn_text(a, rotation):
    """Cột PROXY / IP khi Chạy theo lượt: «▶ Đang chạy lượt · proxy» hoặc «Chờ lượt #3»."""
    label_ = str(a.get("proxy_label") or "Mặc định")
    if not (rotation or {}).get("on") or not a.get("enabled"):
        return label_
    if a.get("proxy_mode") == "briefing":
        return f"⏳ {label_} (chưa nhận prompt)"
    if a.get("proxy_mode") != "standby":
        return f"▶ Đang chạy lượt · {label_}"
    queue = rotation.get("queue") or []
    if a.get("id") in queue:
        return f"Chờ lượt #{queue.index(a['id']) + 1}"
    return "Chờ lượt (hết hạn mức / cần đăng nhập)"


def rotation_text(rotation, accounts):
    """Dòng tóm tắt trên bảng: lượt đang chạy, hàng chờ, đã hết hạn mức, số video 7 ngày của cả nhóm."""
    week = sum(int((a.get("capacity") or {}).get("week_done") or 0) for a in accounts)
    caps = [(a.get("capacity") or {}) for a in accounts if a.get("enabled")]
    learned = [c["per_week"] for c in caps if c.get("week_exact")]
    tail = f" · 7 ngày qua cả nhóm tạo <b>{week}</b> video"
    if learned:
        tail += f" · mỗi tài khoản ~<b>{round(sum(learned) / len(learned))}</b> video/tuần (học từ lần chạm hạn mức)"
    if not (rotation or {}).get("on"):
        return ("<b>Chạy theo lượt: TẮT</b> — mọi tài khoản bật đều chạy cùng lúc. Bấm «Chạy theo lượt» để chỉ cho chạy "
                "5 tài khoản (hoặc số proxy bạn có), hết hạn mức thì tự đổi sang tài khoản kế tiếp." + tail)
    proxies = len(rotation.get("proxies") or [])
    return (f"<b>Chạy theo lượt: BẬT</b> — {rotation.get('slots')} lượt"
            + (f" (mỗi lượt giữ 1 trong {proxies} proxy)" if proxies else " (dùng proxy Mặc định)")
            + f" · đang chạy <b>{len(rotation.get('running') or [])}</b> · chờ lượt <b>{len(rotation.get('queue') or [])}</b>"
            + (f" · đang huấn luyện kịch bản <b>{len(rotation.get('briefing') or [])}</b>" if rotation.get("briefing") else "")
            + f" · đã hết hạn mức <b>{len(rotation.get('spent') or [])}</b>"
            + (" · <b>huấn luyện kịch bản: BẬT</b>" if rotation.get("brief_id") else "") + tail)


class RotationDialog(QDialog):
    """Bật/tắt Chạy theo lượt: chọn số tài khoản chạy cùng lúc hoặc chọn proxy (mỗi proxy = 1 lượt)."""

    def __init__(self, page, rotation, proxies):
        super().__init__(page)
        self.page = page
        rotation = rotation or {}
        self.setWindowTitle("Chạy theo lượt")
        self.setMinimumWidth(620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)
        lay.addWidget(label("Chạy theo lượt — chỉ N tài khoản chạy cùng lúc", "h2", wrap=False))
        lay.addWidget(note(
            "Ví dụ 20 tài khoản, 5 proxy: tài khoản 1–5 chạy, mỗi cái giữ 1 proxy. Tài khoản nào Muse báo hết hạn mức thì "
            "<b>ngay lập tức</b> nhường lượt và proxy cho tài khoản kế tiếp còn hạn mức (6, 7, …), cứ thế tới hết danh sách; "
            "còn 1–5 tài khoản thì chỉ chừng đó cái chạy. Prompt của kịch bản đang chạy được chia lại cho tài khoản vừa vào "
            "lượt nên kịch bản chạy liền mạch. Tài khoản hết hạn mức được mở lại thì xếp lại vào hàng chờ.",
            "accent", "users"))
        self.on = QCheckBox("Bật Chạy theo lượt")
        self.on.setChecked(bool(rotation.get("on")) or not rotation)
        lay.addWidget(self.on)
        self.slots = QSpinBox()
        self.slots.setRange(1, 50)
        self.slots.setValue(int(rotation.get("slots") or 5))
        lay.addWidget(field("Số tài khoản chạy cùng lúc (khi không chọn proxy)", self.slots))
        lay.addWidget(label("Proxy dùng cho các lượt (tích bao nhiêu proxy = bấy nhiêu tài khoản chạy cùng lúc):", "fieldLabel"))
        self.checks = []
        chosen = set(rotation.get("proxies") or [])
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        for p in proxies:
            state = (p.get("check") or {}).get("state")
            c = QCheckBox(f"{p.get('name')} · {p.get('endpoint')}" + (" · chết" if state == "failed" else " · sống" if state == "ok" else ""))
            c.setChecked(p.get("id") in chosen)
            c.setProperty("pid", p.get("id"))
            bl.addWidget(c)
            self.checks.append(c)
        if not proxies:
            bl.addWidget(label("Chưa có proxy nào. Mở «Proxy hàng loạt» để nhập; không có proxy thì các lượt dùng proxy Mặc định.", "muted"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(box)
        scroll.setMaximumHeight(220)
        lay.addWidget(scroll)
        lay.addWidget(label("Huấn luyện kịch bản (mọi tài khoản vào lượt — cả tài khoản vào thay — phải học xong mới tạo video):",
                            "fieldLabel"))
        self.brief = QPlainTextEdit()
        self.brief.setPlaceholderText("Bấm «Lấy từ kịch bản đang chờ» để app soạn bản huấn luyện từ kịch bản đang chạy "
                                      "(lời dẫn + các cảnh đánh số). Để trống = không huấn luyện, vào lượt là tạo video ngay.")
        self.brief.setFixedHeight(130)
        self._brief_known = False  # đã tải bản đang lưu, hoặc người dùng đã sửa / xóa
        self.brief.textChanged.connect(lambda: setattr(self, "_brief_known", True))
        lay.addWidget(self.brief)
        lay.addWidget(row(button("Lấy từ kịch bản đang chờ", icon="sparkles", slot=self.draft),
                          button("Xóa bản huấn luyện", icon="trash", slot=self.clear_brief), None, stretch_end=False))
        page.post("/api/accounts/rotation/brief", {}, done=self._got_brief, refresh=False)
        lay.addWidget(row(button("Lưu và chia lượt lại", primary=True, icon="check", slot=self.save),
                          None, button("Đóng", slot=self.reject), stretch_end=False))

    def _got_brief(self, r):
        if not self._brief_known:  # tải chậm: không ghi đè phần người dùng vừa gõ
            self.brief.setPlainText(r.get("text") or "")
            self._brief_known = True

    def clear_brief(self):
        self.brief.clear()
        self._brief_known = True

    def draft(self):
        self.page.post("/api/accounts/rotation/brief", {"draft": True},
                       done=lambda r: self.brief.setPlainText(r.get("draft") or ""), refresh=False)

    def save(self):
        pids = [c.property("pid") for c in self.checks if c.isChecked()]
        body = {"on": self.on.isChecked(), "slots": self.slots.value(), "proxies": pids}
        if self._brief_known:  # chưa tải được bản đang lưu thì không gửi: gửi rỗng = xóa bản huấn luyện
            body["brief"] = self.brief.toPlainText().strip()

        def done(r):
            rot = r.get("rotation") or {}
            self.page.toast(("Đã bật Chạy theo lượt: " + f"{rot.get('slots')} tài khoản chạy cùng lúc, "
                             f"{len(rot.get('queue') or [])} tài khoản chờ lượt.") if body["on"] else "Đã tắt Chạy theo lượt.")
            self.accept()
        self.page.post("/api/accounts/rotation", body, done=done, refresh=True)


class AccountsPage(Page):
    key = "accounts"
    title = "Tài khoản Muse"

    def __init__(self, window):
        super().__init__(window)
        self._sig = None
        self._shown_accounts = []
        self._checks = {}  # id tài khoản -> QCheckBox (cột chọn)
        self._selected = set()  # id các tài khoản đang được chọn (giữ nguyên khi bảng vẽ lại)
        self.accounts = []
        self.proxy_profiles = []
        self._loading_proxies = False
        lay = scroll_page(self)
        lay.addWidget(page_header("Muse / Account management", "Tài khoản Muse",
                                  "Mỗi tài khoản có phiên Chrome & proxy riêng · Không lưu mật khẩu."))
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
                          button("Kiểm tra giới hạn", icon="shield", slot=self.check_limits),
                          button("Hỏi hạn mức Muse", icon="sparkles", slot=self.ask_quota),
                          button("Chạy theo lượt", primary=True, icon="users", slot=self.open_rotation),
                          button("Proxy hàng loạt", icon="globe", slot=self.open_bulk_proxy),
                          button("Huấn luyện Muse", primary=True, icon="sparkles", slot=self.open_training), None, stretch_end=False))

        self.table = table(["", "STT", "EMAIL / TÀI KHOẢN MUSE", "LƯỢT TẠO", "HẠN MỨC (MUSE BÁO)", "PROXY / IP", "TÌNH TRẠNG", "MỞ LẠI", "TRẠNG THÁI GẦN NHẤT", "THAO TÁC"], stretch_col=8)
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(54)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setMinimumHeight(240)
        self.table.cellDoubleClicked.connect(self._row_double_clicked)
        self.rot_note = note("", "accent", "users")
        lay.addWidget(self.rot_note)
        self.rotation = {}
        self.sel_label = label("", "muted", wrap=False)
        lay.addWidget(self.sel_label)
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
                          "Bấm Chi tiết (hoặc bấm đúp dòng tài khoản) để gắn proxy riêng cho từng nick trước khi chạy.", "muted", "shield"))
        self.kv_check = kv_row("Phiên kiểm tra")
        self.kv_credit = kv_row("Credit sử dụng", label("Chỉ số dự kiến", "kvValue", wrap=False))
        self.kv_data = kv_row("Dữ liệu", label("Lưu cục bộ", "kvValue", wrap=False))
        for w in (self.kv_check, self.kv_credit, self.kv_data):
            sl.addWidget(w)
        bottom.addWidget(safe, 1)
        lay.addLayout(bottom)
        lay.addStretch(1)

    def on_show(self):
        super().on_show()
        self._load_proxy_profiles()

    def _load_proxy_profiles(self):
        if self._loading_proxies or not getattr(self, "api", None):
            return
        self._loading_proxies = True

        def done(data):
            self._loading_proxies = False
            self.proxy_profiles = (data or {}).get("items") or []

        def fail(_e):
            self._loading_proxies = False

        run_async(lambda: self.api.get("/api/proxies"), done, fail)

    def _row_double_clicked(self, row_idx, _col):
        if 0 <= row_idx < len(self._shown_accounts):
            self.open_detail(self._shown_accounts[row_idx])

    def on_state(self, state):
        super().on_state(state)
        accounts = self.accounts = state.get("accounts") or []
        self.rotation = state.get("rotation") or {}
        self.rot_note.text.setText(rotation_text(self.rotation, accounts))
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
        self._shown_accounts = shown
        sig = repr([(badge_of(a), a.get("id"), a.get("state"), a.get("health"), a.get("enabled"), a.get("budget"), a.get("chat_mode"),
                     a.get("threads"), a.get("proxy_mode"), a.get("proxy_profile_id"), a.get("proxy_endpoint"), a.get("proxy_label"),
                     a.get("last_checked"), a.get("jobs_assigned"), a.get("jobs_completed"), a.get("jobs_today"), a.get("jobs_failed"),
                     a.get("limited_until"), a.get("video_blocked"), a.get("detail"), a.get("last_error"), a.get("quota_at")) for a in shown]
                   + [self.rotation.get("on"), self.rotation.get("queue")])
        if sig == self._sig:
            return
        self._sig = sig
        self.empty.setVisible(not accounts)
        self.table.setVisible(bool(accounts))
        rows = []
        self._checks = {}
        for n, a in enumerate(shown, 1):
            badge_key = badge_of(a)
            badge_text, kind = BADGES[badge_key]
            pill = Pill(badge_text, kind)
            status, _kind = status_of(a)
            h = health(a)
            pill.setToolTip(" · ".join(x for x in (status, HEALTH.get(h, h), ago(a.get("last_checked"))) if x))
            needs_login = h in ("LOGIN_REQUIRED", "EXPIRED") or a.get("state") in ("new", "attention")
            needs_check = h in ("UNKNOWN", "NETWORK_ERROR")
            free = a.get("state") not in LOCKED + ("checking",)
            detail_btn = button("Chi tiết", icon="chevron-right", slot=lambda _=False, a=a: self.open_detail(a))
            detail_btn.setProperty("small", True)
            detail_btn.setToolTip("Cấu hình proxy riêng, credit, chế độ chat, số tab của tài khoản này.")
            # Tài khoản mới (chưa kiểm tra) KHÔNG cần bấm đăng nhập: tới lượt chạy, bộ chạy tự mở Chrome đăng nhập.
            # Chỉ phiên hết hạn / cần đăng nhập lại mới hiện nút Đăng nhập nổi bật.
            only_new = needs_login and a.get("state") == "new" and h not in ("LOGIN_REQUIRED", "EXPIRED")
            if only_new and free:
                primary_btn = button("Đăng nhập trước", icon="user", slot=lambda _=False, a=a: self.login(a))
                primary_btn.setProperty("small", True)
                primary_btn.setToolTip("Không bắt buộc: tới lượt chạy, app tự mở Chrome đăng nhập tài khoản này.\n"
                                       "Bấm nếu muốn đăng nhập sẵn trước (bạn tự nhập mã OTP trên cửa sổ Muse).")
                act_cell = row(primary_btn, detail_btn, stretch_end=False)
            elif needs_login and free:
                primary_btn = button("Đăng nhập", primary=True, icon="user", slot=lambda _=False, a=a: self.login(a))
                primary_btn.setProperty("small", True)
                primary_btn.setToolTip("Mở Chrome của tài khoản này, điền email; bạn tự nhập mã OTP trên cửa sổ Muse.")
                act_cell = row(primary_btn, detail_btn, stretch_end=False)
            elif needs_check and free:
                primary_btn = button("Kiểm tra", icon="refresh", slot=lambda _=False, a=a: self.check(a))
                primary_btn.setProperty("small", True)
                primary_btn.setToolTip("Kiểm tra lại phiên Muse của tài khoản này.")
                act_cell = row(primary_btn, detail_btn, stretch_end=False)
            else:
                act_cell = None
            turn_btn = self._turn_button(a, free)
            if act_cell is None:
                act_cell = row(turn_btn, detail_btn, stretch_end=False) if turn_btn else _cell(detail_btn)
            elif turn_btn:
                act_cell.layout().insertWidget(0, turn_btn)
            check = QCheckBox()
            check.setToolTip("Chọn tài khoản này")
            check.setChecked(a.get("id") in self._selected)
            check.toggled.connect(lambda on, i=a.get("id"): self._toggle_selected(i, on))
            self._checks[a.get("id")] = check
            today, total = int(a.get("jobs_today") or 0), int(a.get("jobs_completed") or 0)
            waiting, failed = int(a.get("jobs_assigned") or 0), int(a.get("jobs_failed") or 0)
            cap, dl = a.get("capacity") or {}, a.get("download") or {}
            per_day = f" / ~{cap['per_day']}" if cap.get("exact") else (f" / ≥{cap['per_day']}" if cap.get("per_day") else "")
            runs = label(f"Hôm nay {today}{per_day}", "kvValue", wrap=False)
            runs.setToolTip("Số video tải xong hôm nay / số video ước lượng tạo được mỗi ngày (học từ những ngày Muse báo hết "
                            "hạn mức; «≥» là chưa từng chạm hạn mức nên mới biết cận dưới).")
            sub = label(f"Tổng {total} · chờ {waiting} · lỗi {failed}", "muted", wrap=False)
            runs_cell = QWidget()
            rl = QVBoxLayout(runs_cell)
            rl.setContentsMargins(8, 2, 8, 2)
            rl.setSpacing(0)
            rl.addWidget(runs)
            rl.addWidget(sub)
            if dl:
                kind = {"ok": "ok", "fail": "danger", "flaky": "warn"}.get(dl.get("status"), "muted")
                dl_lbl = Pill(f"Tải: {dl.get('label')}" + (f" {dl.get('ok')}/{dl.get('total')}" if dl.get("total") else ""), kind)
                dl_lbl.setToolTip("Kiểm tra trên máy, không tốn lượt: 10 lượt gần nhất (48 giờ) — video báo xong phải có tệp thật; "
                                  "hai lượt gần nhất đều hỏng là Không tải được." + (f"\nLỗi gần nhất: {dl['reason']}" if dl.get("reason") else ""))
                rl.addWidget(dl_lbl)
            proxy_text = turn_text(a, self.rotation)
            q_text, q_tip = quota_text(a)
            from runner.muse_capacity import capacity_text
            c_text = capacity_text(cap)
            if c_text:
                q_tip = f"Theo dữ liệu chạy thật: {c_text} (độ tin cậy: {cap.get('confidence')})\n" + q_tip
                q_text = f"{c_text}\nMuse báo: {q_text}"
            q_label = label(q_text, "muted", wrap=True)
            q_label.setToolTip(q_tip)
            rows.append([_cell(check), str(n), a.get("email", ""), runs_cell, q_label, proxy_text, _cell(pill),
                         reopen_text(a) or "—", recent_text(a), act_cell])
        fill(self.table, rows)
        for r_, a in enumerate(shown):
            item = self.table.item(r_, 2)
            if item:
                f = item.font()
                f.setBold(True)
                item.setFont(f)
            p_item = self.table.item(r_, 5)
            if p_item:
                tip = " · ".join(x for x in (a.get("proxy_name"), a.get("proxy_endpoint"), a.get("proxy_username")) if x)
                if tip:
                    p_item.setToolTip(tip)
        hh = self.table.horizontalHeader()
        for col, width in ((0, 40), (1, 48), (3, 150), (4, 210), (5, 170), (6, 100), (7, 150), (9, 270)):
            hh.setSectionResizeMode(col, hh.ResizeMode.Fixed)
            self.table.setColumnWidth(col, width)
        hh.setSectionResizeMode(2, hh.ResizeMode.Interactive)
        self.table.setColumnWidth(2, 230)
        for i in range(len(rows)):
            self.table.setRowHeight(i, 52)
        self.table.setFixedHeight(min(560, self.table.horizontalHeader().height() + 6 + 52 * len(rows)))

    def _turn_button(self, a, free):
        """Chạy theo lượt: nút làm tay — cho vào lượt ngay (lấy proxy) hoặc nhường lượt cho tài khoản kế tiếp."""
        if not self.rotation.get("on") or not a.get("enabled") or not free:
            return None
        if a.get("proxy_mode") == "standby":
            if a.get("id") not in (self.rotation.get("queue") or []):
                return None
            b = button("Vào lượt", icon="zap", slot=lambda _=False, a=a: self.promote(a))
            b.setToolTip("Cho tài khoản này chạy ngay. Hết chỗ thì lấy lượt và proxy của tài khoản đang chạy bạn đã tích chọn "
                         "(tích đúng 1 tài khoản), không chọn thì lấy của tài khoản cuối lượt.")
        else:
            b = button("Nhường lượt", icon="refresh", slot=lambda _=False, a=a: self.demote(a))
            b.setToolTip("Đưa tài khoản này về hàng chờ; lượt và proxy của nó giao ngay cho tài khoản kế tiếp còn hạn mức.")
        b.setProperty("small", True)
        return b

    def open_rotation(self):
        RotationDialog(self, self.rotation, [p for p in self.proxy_profiles if p.get("status") != "expired"]).exec()

    def promote(self, a):
        running = set(self.rotation.get("running") or [])
        donors = [x["id"] for x in self.selected_accounts() if x["id"] in running]
        body = {"id": a["id"]}
        if len(donors) == 1:
            body["from_id"] = donors[0]
        self.post("/api/accounts/rotation/promote", body,
                  ok_message=f"{a.get('email')} đã vào lượt chạy" + (" (lấy proxy của tài khoản đã chọn)." if "from_id" in body else "."))

    def demote(self, a):
        self.post("/api/accounts/rotation/demote", {"id": a["id"]},
                  ok_message=f"{a.get('email')} đã nhường lượt; tài khoản kế tiếp nhận proxy.")

    def _toggle_selected(self, account_id, on):
        (self._selected.add if on else self._selected.discard)(account_id)
        self.sel_label.setText(f"Đã chọn {len(self._selected)} tài khoản" if self._selected else "")

    def selected_accounts(self):
        ids = {a.get("id") for a in self.accounts}
        return [a for a in self.accounts if a.get("id") in self._selected and a.get("id") in ids]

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

    def save(self, a, enabled, budget, chat, threads, done=None, proxy_mode=None, proxy_profile_id="", proxy_raw=""):
        payload = {"id": a["id"], "enabled": enabled, "budget": budget, "chat_mode": chat, "threads": threads}
        if proxy_mode is not None:
            payload.update(proxy_mode=proxy_mode, proxy_profile_id=proxy_profile_id, proxy_raw=proxy_raw)
        self.post("/api/accounts/update", payload,
                  done=done, ok_message="Đã lưu cấu hình & proxy của tài khoản.")

    def login(self, a):
        self.post("/api/login", {"id": a["id"]}, ok_message="Đang mở Chrome của tài khoản. Nhập mã OTP trực tiếp trên cửa sổ Muse "
                                                           "(tool chờ tối đa 5 phút), xong tool tự nhận phiên.")

    def check(self, a):
        self.post("/api/accounts/check", {"id": a["id"]}, ok_message=lambda r: (
            "Đang kiểm tra phiên Muse của tài khoản này." if r.get("queued") else
            "Tài khoản đang chạy: không kiểm tra để khỏi chen vào tác vụ." if r.get("busy") else "Tài khoản đã có trong hàng kiểm tra."))

    def open_training(self):
        TrainingDialog(self).exec()

    def open_bulk_proxy(self):
        BulkProxyDialog(self).exec()
        self._load_proxy_profiles()

    def check_all(self):
        self.post("/api/accounts/check-all", {}, ok_message=lambda r: (
            f"Đã xếp hàng kiểm tra {r.get('queued')} tài khoản" + (f", bỏ qua {len(r['busy'])} tài khoản đang chạy" if r.get("busy") else "") + "."))

    def check_limits(self):
        self.post("/api/accounts/check-limits", {}, ok_message=lambda r: (
            (f"Đã mở lại {r.get('released')} tài khoản hết giới hạn · " if r.get("released") else "")
            + f"Đang kiểm tra giới hạn ngày cho {r.get('queued', 0)} tài khoản"
            + (f" (bỏ qua {len(r['busy'])} đang bận)" if r.get("busy") else "") + "."))

    def ask_quota(self):
        chosen = [a["id"] for a in self.selected_accounts()]
        body = {"ids": chosen} if chosen else {}
        self.post("/api/accounts/ask-quota", body, ok_message=lambda r: (
            f"Đã xếp hàng hỏi hạn mức cho {r.get('queued', 0)} tài khoản"
            + (" đã chọn" if chosen else " đang bật")
            + ". Muse trả lời xong, cột Hạn mức tự cập nhật (tài khoản đang bận sẽ được hỏi khi rảnh)."))

    def unblock(self, a):
        if confirm(self, "Bỏ chặn tài khoản này? Chỉ bỏ chặn khi chắc chắn tài khoản đã tạo được video trên Muse, "
                         "nếu không prompt gửi tới sẽ lại bị từ chối."):
            self.post("/api/accounts/unblock", {"id": a["id"]}, ok_message="Đã bỏ chặn tài khoản.")

    def delete(self, a):
        if confirm(self, f"Xóa tài khoản {a.get('email')}?\n\nTool đóng phiên Chrome và xóa phiên đăng nhập của tài khoản này "
                         "trên máy. Prompt đang chờ sẽ được chia cho tài khoản khác. Video đã tải vẫn giữ nguyên."):
            self.post("/api/accounts/delete", {"id": a["id"]}, ok_message=lambda r: f"Đã xóa tài khoản {r.get('email')}.")
