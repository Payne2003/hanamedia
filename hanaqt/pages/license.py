"""Bản quyền & phân quyền (licenseView): kích hoạt máy khách, sổ tài khoản Super Admin, thu hồi, máy khách online."""
import datetime as dt
import time

from PySide6.QtCore import QDate, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QFormLayout, QFrame, QGridLayout,
                               QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPlainTextEdit, QRadioButton, QSpinBox,
                               QVBoxLayout, QWidget)

from runner.paths import DISPLAY_NAME
from .. import icons
from ..api import run_async
from ..base import Page, scroll_page
from ..widgets import (Pill, StatCard, button, card, colors, confirm, fill, kv_row, label, note, page_header, row, section, stat_row,
                       table)

STATES = {"not_enforced": "Chưa bật khóa bản quyền", "owner": "Super Admin", "active": "Đang hoạt động",
          "expiring": "Sắp hết hạn", "expired": "Hết hạn", "missing": "Chưa kích hoạt", "invalid": "Key không hợp lệ",
          "wrong_device": "Sai máy", "clock": "Sai đồng hồ", "not_started": "Chưa tới ngày bắt đầu", "revoked": "Đã thu hồi",
          "offline": "Mất kiểm tra"}
ACCOUNT_STATES = {"active": "Đang hoạt động", "expiring": "Sắp hết hạn", "expired": "Hết hạn", "locked": "Đã khóa"}
CLIENT_STATES = {"active": "Đang dùng", "expiring": "Sắp hết hạn", "expired": "Hết hạn", "revoked": "Đã thu hồi",
                 "offline": "Mất kiểm tra", "wrong_device": "Sai máy", "clock": "Sai đồng hồ", "not_started": "Chưa bắt đầu"}


STATE_KIND = {"not_enforced": "accent", "owner": "ok", "active": "ok", "expiring": "warn", "expired": "danger", "missing": "warn",
              "invalid": "danger", "wrong_device": "danger", "clock": "danger", "not_started": "warn", "revoked": "danger",
              "offline": "warn"}
STATE_SHORT = {"not_enforced": "Chưa bật khóa", "owner": "Hoạt động", "active": "Hoạt động", "missing": "Chưa kích hoạt",
               "invalid": "Key lỗi", "not_started": "Chưa bắt đầu", "offline": "Mất kiểm tra"}
ACCOUNT_KIND = {"active": "ok", "expiring": "warn", "expired": "danger", "locked": "muted"}


def style_table(t):
    t.setShowGrid(False)
    t.setAlternatingRowColors(False)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    t.verticalHeader().setDefaultSectionSize(44)


def cell(widget):
    holder = QWidget()
    h = QHBoxLayout(holder)
    h.setContentsMargins(8, 0, 8, 0)
    h.addWidget(widget)
    h.addStretch(1)
    return holder


class BarChart(QWidget):
    """Biểu đồ cột doanh thu theo tháng (dữ liệu thật từ /api/license)."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(120)
        self.data = []

    def set_data(self, data):
        self.data = data
        self.setToolTip("\n".join(f"{m}: {vnd(v)}" for m, v in data))
        self.update()

    def paintEvent(self, _e):
        if not self.data:
            return
        c = colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height() - 18
        top = max(v for _m, v in self.data) or 1
        n = len(self.data)
        gap = 8
        bw = (w - gap * (n - 1)) / n
        for i, (_m, v) in enumerate(self.data):
            bh = max(4, h * v / top)
            r = QRectF(i * (bw + gap), h - bh, bw, bh)
            g = QLinearGradient(0, r.top(), 0, r.bottom())
            g.setColorAt(0, QColor(c["accent"]))
            g.setColorAt(1, QColor(c["accent_soft"]))
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(r, 3, 3)
        f = QFont(self.font())
        f.setPointSizeF(max(7.0, f.pointSizeF() * 0.8))
        p.setFont(f)
        p.setPen(QColor(c["muted"]))
        p.drawText(QRectF(0, h + 3, w / 2, 14), Qt.AlignLeft, self.data[0][0])
        if n > 1:
            p.drawText(QRectF(w / 2, h + 3, w / 2, 14), Qt.AlignRight, self.data[-1][0])
        p.end()


def dmy(d):
    return "/".join(reversed(d.split("-"))) if d else "—"


def vnd(n):
    return f"{int(n or 0):,}".replace(",", ".") + " đ"


def when(t):
    return time.strftime("%d/%m/%Y %H:%M", time.localtime(float(t))) if t else ""


def add_months(start, months):
    y, m, d = map(int, start.split("-"))
    total = y * 12 + (m - 1) + months
    y, m = divmod(total, 12)
    m += 1
    last = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(y, m, min(d, last)).isoformat()


class LicensePage(Page):
    key = "license"
    title = "Bản quyền"

    def __init__(self, window):
        super().__init__(window)
        self.data = None
        self.editing = None
        self.plan = "1y"
        lay = scroll_page(self)
        self.history_btn = button("Lịch sử", icon="clock", slot=self._to_history)
        self.head_add = button("Thêm tài khoản", primary=True, icon="plus", slot=lambda: self._new_account())
        self.history_btn.hide()
        self.head_add.hide()
        lay.addWidget(page_header("Administration", "Bản quyền & phân quyền",
                                  "Quản lý kích hoạt, gói bản quyền, tài khoản và quyền truy cập.", [self.history_btn, self.head_add]))
        self.st_state = StatCard("shield", "Bản quyền máy này", "—")
        self.st_active = StatCard("users", "Khách đang hoạt động", "—")
        self.st_expiring = StatCard("clock", "Sắp hết hạn", "—")
        self.st_online = StatCard("monitor", "Máy đang online", "—")
        lay.addWidget(stat_row(self.st_state, self.st_active, self.st_expiring, self.st_online))
        self.banner = note("", "ok", "shield")
        lay.addWidget(self.banner)
        cols = QHBoxLayout()
        cols.setSpacing(14)
        self.left = QVBoxLayout()
        self.left.setSpacing(14)
        right = QVBoxLayout()
        right.setSpacing(14)
        cols.addLayout(self.left, 3)
        cols.addLayout(right, 2)
        self.cols = cols
        lay.addLayout(cols)

        # ---- máy này: Chi tiết bản quyền ----
        box, bl = section("Chi tiết bản quyền")
        self.chip = Pill("", "muted")
        self.kv = {}
        for key in ("Tên", "Vai trò", "Trạng thái", "Gói", "Hết hạn", "Quota video", "Mã máy"):
            w = kv_row(key, self.chip if key == "Trạng thái" else None)
            self.kv[key] = w
            bl.addWidget(w)
        self.machine = label("", wrap=False)  # mã đầy đủ để sao chép
        self.message = label("", "small")
        bl.addWidget(self.message)
        self.copy_btn = button("Sao chép mã máy", icon="copy", slot=lambda: self._copy(self.machine.text(), "Đã sao chép mã máy."))
        bl.addWidget(self.copy_btn)
        self.key_input = QLineEdit()
        self.key_input.setPlaceholderText("Dán mã kích hoạt hoặc key người bán gửi")
        self.activate_row = row(self.key_input, button("Kích hoạt", primary=True, icon="key",
                                                      slot=lambda: self.activate(self.key_input.text().strip())), stretch_end=False)
        bl.addWidget(self.activate_row)
        self.new_key_btn = button("Kích hoạt key mới", icon="key", slot=self._show_activate)
        bl.addWidget(self.new_key_btn)
        self.remove_btn = button("Gỡ key khỏi máy này", danger=True, slot=self.deactivate)
        self.online_text = label("", "small")
        self.check_btn = button("Kiểm tra & cập nhật key", icon="refresh", slot=self.check)
        self.check_btn.setToolTip("Tải key mới nhất Super Admin vừa cấp (đổi role, quyền, gia hạn) và kiểm tra thu hồi.")
        bl.addWidget(row(self.remove_btn, self.check_btn))
        bl.addWidget(self.online_text)
        self.issuer_init = button("Dành cho Super Admin: khởi tạo khóa ký trên máy này", slot=self.init_signing)
        bl.addWidget(self.issuer_init)
        right.addWidget(box)
        self.chart_box, cl = section("Doanh thu theo tháng")
        self.chart = BarChart()
        cl.addWidget(self.chart)
        self.revenue = label("", "small")
        cl.addWidget(self.revenue)
        right.addWidget(self.chart_box)
        self.hist_box, self.hist_lay = section("Lịch sử & nhật ký")
        right.addWidget(self.hist_box)
        right.addStretch(1)
        self.chart_box.hide()
        self.hist_box.hide()

        # ---- khu Super Admin ----
        self.issuer = QWidget()
        il = QVBoxLayout(self.issuer)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(12)
        self.trust = QWidget()
        tl_ = QVBoxLayout(self.trust)
        tl_.setContentsMargins(0, 0, 0, 0)
        tl_.addWidget(note("Khóa công khai của bạn chưa được gắn cứng vào app. Gửi chuỗi dưới đây cho người đóng gói app.", "warn", "alert"))
        self.public_key = QLineEdit()
        self.public_key.setReadOnly(True)
        tl_.addWidget(row(self.public_key, button("Sao chép", icon="copy", slot=lambda: self._copy(
            self.public_key.text(), "Đã sao chép khóa công khai.")), stretch_end=False))
        self.scope = label("", "muted")
        self.stats = label("", "h2")
        il.addWidget(self.trust)
        il.addWidget(self.scope)
        self.stats.hide()

        # thu hồi online
        self.revoke_box, rl = card()
        self.revoke_chip = label("", wrap=False)
        rl.addWidget(row(label("Thu hồi online", "h2", wrap=False), None, self.revoke_chip, stretch_end=False))
        self.revoke_text = label("", "muted")
        rl.addWidget(self.revoke_text)
        self.revoke_publish = button("Đăng danh sách thu hồi", slot=self.publish)
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("Token GitHub (chỉ quyền ghi kho phát hành thu hồi)")
        self.token_remove = button("Xóa token", danger=True, slot=self.remove_token)
        rl.addWidget(row(self.revoke_publish, self.token, button("Lưu token", slot=self.save_token), self.token_remove, stretch_end=False))

        # máy khách online
        self.clients_box, cl = card()
        self.clients_chip = label("", wrap=False)
        cl.addWidget(row(label("Máy khách online", "h2", wrap=False), None, self.clients_chip,
                         button("⟳ Làm mới", slot=self.load_clients), stretch_end=False))
        self.clients_text = label("", "muted")
        cl.addWidget(self.clients_text)
        self.clients_enable = button("Bật theo dõi máy khách", primary=True, slot=self.enable_clients)
        self.clients_republish = button("Đăng lại key cho máy khách", slot=self.republish)
        # đặt cùng lúc một vai trò AI Skill Center cho MỌI khách (User / Viewer) rồi đăng lại key; nhân sự giữ nguyên
        self.clients_skill = QComboBox()
        for value, text in (("", "Vai trò Skill Center: giữ nguyên"), ("skill_content", "Mọi khách → Content"),
                            ("skill_editor", "Mọi khách → Edit"), ("skill_dev", "Mọi khách → Dev"),
                            ("skill_viewer", "Mọi khách → Chỉ xem")):
            self.clients_skill.addItem(text, value)
        self.clients_skill.setToolTip("Áp dụng cho tài khoản role User / Operator và Viewer / Support (chưa khóa). "
                                      "Manager, Admin giữ vai trò đã chọn riêng.")
        cl.addWidget(row(self.clients_enable, self.clients_skill, self.clients_republish))
        self.beacon_timer = QTimer(self, interval=2000, timeout=self._poll_beacon)
        self.clients_table = table(["", "Tài khoản", "Mã máy", "Phiên bản", "HĐH", "Bản quyền", "Video", "Lần cuối"], stretch_col=1)
        self.clients_table.setMinimumHeight(200)
        cl.addWidget(self.clients_table)
        self.clients_timer = QTimer(self, interval=60000, timeout=self.load_clients)

        # danh sách tài khoản
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm tài khoản…")
        self.search.setFixedWidth(200)
        self.search.addAction(icons.icon("search", colors()["muted"]), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self.render_rows)
        self.add_btn = button("Thêm", icon="plus", slot=lambda: self._new_account())
        box, al = section("Danh sách tài khoản", self.search, self.add_btn)
        self.rows = table(["TÀI KHOẢN", "VAI TRÒ", "TRẠNG THÁI", "HẾT HẠN", "GÓI", "QUOTA", "THIẾT BỊ", "THAO TÁC"], stretch_col=0)
        style_table(self.rows)
        al.addWidget(self.rows)
        self.rows_empty = label("Chưa có tài khoản nào. Bấm «Thêm tài khoản» để tạo key cho khách.", "muted")
        self.rows_empty.hide()
        al.addWidget(self.rows_empty)
        il.addWidget(box)
        box, ml = section("Ma trận phân quyền")
        self.matrix = table(["QUYỀN"], stretch_col=0)
        style_table(self.matrix)
        ml.addWidget(self.matrix)
        il.addWidget(box)
        il.addWidget(self.revoke_box)
        il.addWidget(self.clients_box)

        # form chi tiết
        box, fl = card()
        self.form_title = label("Thêm tài khoản mới", "h2")
        fl.addWidget(self.form_title)
        form = QFormLayout()
        self.ld_name = QLineEdit()
        self.ld_email = QLineEdit()
        self.ld_role = QComboBox()
        self.ld_role.currentIndexChanged.connect(self._role_changed)
        self.ld_skill = QComboBox()
        self.ld_skill_label = label("Vai trò AI Skill Center", wrap=False)
        self.plans = QWidget()
        self.plan_group = QButtonGroup(self)
        self.plans_lay = QGridLayout(self.plans)
        self.plans_lay.setContentsMargins(0, 0, 0, 0)
        self.ld_start = QDateEdit()
        self.ld_start.setCalendarPopup(True)
        self.ld_start.setDisplayFormat("dd/MM/yyyy")
        self.ld_start.dateChanged.connect(lambda _d: self._expiry(None))
        self.ld_expires = QDateEdit()
        self.ld_expires.setCalendarPopup(True)
        self.ld_expires.setDisplayFormat("dd/MM/yyyy")
        self.ld_devices = QPlainTextEdit()
        self.ld_devices.setPlaceholderText("Mỗi dòng một mã máy (trống = mọi máy)")
        self.ld_devices.setMaximumHeight(80)
        self.ld_quota = QSpinBox()
        self.ld_quota.setRange(0, 10_000_000)
        self.ld_quota.setSpecialValueText("Không giới hạn")
        self.ld_amount = QSpinBox()
        self.ld_amount.setRange(0, 2_000_000_000)
        self.ld_amount.setSingleStep(10000)
        self.amount_label = label("Số tiền thu (VNĐ)", wrap=False)
        self.perms = QGroupBox("Quyền")
        self.perms_lay = QGridLayout(self.perms)
        self.perm_boxes = {}
        form.addRow("Tên", self.ld_name)
        form.addRow("Email", self.ld_email)
        form.addRow("Role", self.ld_role)
        form.addRow(self.ld_skill_label, self.ld_skill)
        form.addRow("Gói", self.plans)
        form.addRow("Bắt đầu", self.ld_start)
        form.addRow("Hết hạn", self.ld_expires)
        form.addRow("Thiết bị", self.ld_devices)
        form.addRow("Quota video", self.ld_quota)
        form.addRow(self.amount_label, self.ld_amount)
        fl.addLayout(form)
        fl.addWidget(self.perms)
        self.save_btn = button("💾 Lưu & tạo key", primary=True, slot=self.save)
        self.renew_btn = button("↻ Gia hạn", slot=lambda: self.renew(self.editing))
        self.lock_btn = button("🔒 Khóa", slot=self.lock)
        self.delete_btn = button("Xóa", danger=True, slot=lambda: self.delete(self.editing))
        fl.addWidget(row(self.save_btn, self.renew_btn, self.lock_btn, self.delete_btn))
        self.revoke_note = label("", "muted")
        fl.addWidget(self.revoke_note)
        self.key_box = QGroupBox("Key gửi khách")
        kl = QFormLayout(self.key_box)
        self.short = QLineEdit()
        self.short.setReadOnly(True)
        self.short_note = label("", "muted")
        self.long_key = QPlainTextEdit()
        self.long_key.setReadOnly(True)
        self.long_key.setMaximumHeight(90)
        kl.addRow("Mã kích hoạt ngắn", row(self.short, button("📋", slot=lambda: self._copy(self.short.text(), "Đã sao chép mã kích hoạt ngắn.")), stretch_end=False))
        kl.addRow(self.short_note)
        kl.addRow("Key đầy đủ", self.long_key)
        kl.addRow(row(button("📋 Sao chép key đầy đủ", slot=lambda: self._copy(self.long_key.toPlainText(), "Đã sao chép key."))))
        self.key_box.hide()
        fl.addWidget(self.key_box)
        il.addWidget(box)

        self.renew_box, ml = section("Lịch sử gia hạn")
        self.renewals = table(["LÚC", "TÀI KHOẢN", "GÓI", "HẾT HẠN", "SỐ TIỀN"], stretch_col=1)
        style_table(self.renewals)
        self.renewals.setMinimumHeight(160)
        ml.addWidget(self.renewals)
        ml.addWidget(label("Audit logs", "h2"))
        self.audit = label("", "small")
        self.audit.setTextInteractionFlags(Qt.TextSelectableByMouse)
        ml.addWidget(self.audit)
        il.addWidget(self.renew_box)
        self.left.addWidget(self.issuer)
        self.left.addStretch(1)
        lay.addStretch(1)
        self.issuer.hide()

    # ---- phụ trợ giao diện ----
    def _to_history(self):
        bar = self.renew_box
        while bar is not None and not hasattr(bar, "ensureWidgetVisible"):
            bar = bar.parentWidget()
        if bar is not None:
            bar.ensureWidgetVisible(self.renew_box, 0, 40)

    def _new_account(self):
        if self.data and (self.data.get("status") or {}).get("issuer"):
            self.fill_form(None)
            self.ld_name.setFocus()

    def _show_activate(self):
        self.activate_row.show()
        self.new_key_btn.hide()
        self.key_input.setFocus()

    def _history(self, events):
        while self.hist_lay.count() > 1:
            item = self.hist_lay.takeAt(1)
            if item.widget():
                item.widget().deleteLater()
        if not events:
            self.hist_lay.addWidget(label("Chưa có nhật ký.", "muted"))
            return
        plans = (self.data or {}).get("plans") or {}
        for e in events[:4]:
            tile = QFrame()
            tile.setObjectName("sceneRow")
            tl = QHBoxLayout(tile)
            tl.setContentsMargins(12, 9, 12, 9)
            tl.setSpacing(12)
            ic = QLabel()
            ic.setObjectName("statIcon")
            ic.setFixedSize(30, 30)
            ic.setAlignment(Qt.AlignCenter)
            name = {"create": "check", "renew": "refresh"}.get(e.get("action"), "shield")
            ic.setPixmap(icons.pixmap(name, colors()["accent_fg"], 15))
            tl.addWidget(ic)
            col = QVBoxLayout()
            col.setSpacing(1)
            title = {"create": "Tạo tài khoản", "renew": "Gia hạn thành công"}.get(e.get("action")) or str(e.get("detail") or e.get("action") or "")
            col.addWidget(label(title[:80], "strong", wrap=False))
            sub = " · ".join(x for x in (e.get("name") and f"Tài khoản: {e['name']}", plans.get(e.get("plan"), e.get("plan") or ""),
                                         when(e.get("at"))) if x)
            col.addWidget(label(sub, "small", wrap=False))
            tl.addLayout(col, 1)
            self.hist_lay.addWidget(tile)

    # ---- tải ----
    def on_show(self):
        super().on_show()
        self.load()

    def on_hide(self):
        super().on_hide()
        self.clients_timer.stop()

    def load(self):
        run_async(lambda: self.api.get("/api/license"), self._got, lambda e: self.toast(e or "Không tải được thông tin bản quyền.", True))

    def _copy(self, text, message):
        QApplication.clipboard().setText(text)
        self.toast(message)

    def _got(self, data):
        self.data = data
        st = data.get("status") or {}
        state_text = STATES.get(st.get("state"), st.get("state") or "")
        kind = STATE_KIND.get(st.get("state"), "muted")
        self.chip.set(state_text, kind)
        code = st.get("request_code") or st.get("machine") or ""
        self.machine.setText(code)
        role_name = (data.get("roles") or {}).get(st.get("role"), st.get("role")) or ("Super Admin" if st.get("issuer") else "—")
        values = {"Tên": st.get("name") or "Máy này", "Vai trò": role_name,
                  "Gói": (data.get("plans") or {}).get(st.get("plan"), st.get("plan")) or "—",
                  "Hết hạn": dmy(st.get("expires")) if st.get("expires") else ("Không hạn" if st.get("id") or st.get("issuer") else "—"),
                  "Quota video": f"{st.get('used')}/{st.get('quota')}" if st.get("quota") else "Không giới hạn",
                  "Mã máy": (code[:18] + "…") if len(code) > 19 else code or "—"}
        for k, v in values.items():
            self.kv[k].value.setText(str(v))
        self.kv["Mã máy"].value.setToolTip(code)
        for k in ("Gói", "Quota video"):
            self.kv[k].setVisible(bool(st.get("id")))
        self.st_state.set(STATE_SHORT.get(st.get("state"), state_text), role_name if role_name != "—" else "")
        self.banner.text.setText((st.get("message") or state_text) + " Mã máy và khóa được kiểm tra bởi backend, "
                                 "không lưu khóa trong giao diện.")
        self.banner.setProperty("kind", "ok" if kind == "ok" else "warn" if kind in ("warn", "danger") else "accent")
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)
        can_activate = bool(st.get("enforced")) and st.get("state") != "owner"
        self.activate_row.setVisible(can_activate and not st.get("id"))
        self.new_key_btn.setVisible(can_activate and bool(st.get("id")))
        self.remove_btn.setVisible(bool(st.get("id")))
        online = bool(st.get("online_check")) and bool(st.get("id"))
        self.check_btn.setVisible(online)
        self.online_text.setVisible(online)
        self.message.setText((st.get("message") or "") + (
            " · Tool gửi tín hiệu hoạt động cho người bán mỗi 10 phút (tên tài khoản, mã máy, phiên bản app, số video đang chạy; "
            "không gửi prompt, video hay mật khẩu)." if st.get("beacon") else ""))
        err = st.get("check_error")
        self.online_text.setText(f"Kiểm tra thu hồi online lần cuối: {when(st['checked_at'])}" + (f" · lần thử gần nhất lỗi: {err}" if err else "")
                                 if st.get("checked_at") else "Chưa kiểm tra được thu hồi online" + (f": {err}" if err else "") + ".")
        self.issuer_init.setVisible(not st.get("enforced") and not st.get("issuer"))
        self.issuer.setVisible(bool(st.get("issuer")))
        for w in (self.history_btn, self.head_add, self.chart_box, self.hist_box):
            w.setVisible(bool(st.get("issuer")))
        self.cols.setStretch(0, 3 if st.get("issuer") else 0)
        if not st.get("issuer"):
            for card_ in (self.st_active, self.st_expiring, self.st_online):
                card_.set("—", "Chỉ máy Super Admin")
            return
        self.trust.setVisible(not (st.get("issuer_trusted") or st.get("issuer_mode") != "root" or st.get("enforced")))
        self.public_key.setText(st.get("public_key") or "")
        db = data.get("dashboard") or {}
        s, scope = db.get("stats") or {}, db.get("scope") or {}
        roles = data.get("roles") or {}
        delegate = scope.get("mode") == "delegate"
        self.scope.setVisible(delegate)
        if delegate:
            self.scope.setText(f"Bạn đang dùng quyền {roles.get(scope.get('role'))}"
                               f"{' do ' + st['issued_by'] + ' cấp' if st.get('issued_by') else ''}. Bạn cấp được role từ "
                               f"{roles.get(scope.get('role'))} trở xuống, chỉ những quyền mình đang có, hạn tối đa {dmy(scope.get('max_expires'))}."
                               + ("" if scope.get("can_create") else " Tài khoản của bạn không được tạo tài khoản mới.")
                               + ("" if scope.get("can_renew") else " Tài khoản của bạn không được gia hạn."))
        self.add_btn.setEnabled(bool(scope.get("can_create")))
        self.head_add.setEnabled(bool(scope.get("can_create")))
        self.st_active.set(str(s.get("active", 0)), f"Tổng {s.get('total', 0)} tài khoản · {s.get('admins', 0)} Admin")
        self.st_expiring.set(str(s.get("expiring", 0)), "Trong thời hạn cảnh báo")
        self.stats.setText(f"👥 {s.get('total', 0)} tài khoản · 👑 {s.get('admins', 0)} Admin · ⚠ {s.get('expiring', 0)} sắp hết hạn · "
                           f"▶ {s.get('active', 0)} đang hoạt động · 💰 {vnd(s.get('revenue'))}")
        self.render_rows()
        events = db.get("events") or []
        fill(self.renewals, [[when(e.get("at")), e.get("name") or "—",
                              f"{(data.get('plans') or {}).get(e.get('plan'), e.get('plan'))} · {'Tạo mới' if e.get('action') == 'create' else 'Gia hạn'}",
                              dmy(e.get("expires")), vnd(e.get("amount"))]
                             for e in events if e.get("action") in ("create", "renew")])
        perms = [p for p in (data.get("permissions") or {}) if not p.startswith("skill_")]
        self.matrix.setColumnCount(1 + len(roles))
        self.matrix.setHorizontalHeaderLabels(["QUYỀN"] + [str(v).split(" / ")[0].upper() for v in roles.values()])
        fill(self.matrix, [[data["permissions"][p]] + ["✓" if p in (data.get("defaults") or {}).get(r, []) else "—" for r in roles]
                           for p in perms])
        mh = self.matrix.horizontalHeader()
        mh.setSectionResizeMode(0, mh.ResizeMode.Stretch)
        for j in range(1, self.matrix.columnCount()):
            mh.setSectionResizeMode(j, mh.ResizeMode.Fixed)
            self.matrix.setColumnWidth(j, 96)
        for i in range(self.matrix.rowCount()):
            self.matrix.setRowHeight(i, 34)
            for j in range(1, self.matrix.columnCount()):
                it = self.matrix.item(i, j)
                it.setTextAlignment(Qt.AlignCenter)
                it.setForeground(QColor(colors()["success"] if it.text() == "✓" else colors()["muted"]))
        self.matrix.setFixedHeight(self.matrix.horizontalHeader().height() + 6 + 34 * self.matrix.rowCount())
        rev = db.get("revenue") or []
        self.chart.set_data([(str(r.get("month") or ""), float(r.get("total") or 0)) for r in rev][-8:])
        self.chart.setVisible(bool(rev))
        self.revenue.setText(f"Tổng {vnd(s.get('revenue'))} · {sum(int(r.get('count') or 0) for r in rev)} giao dịch" if rev else
                             "Chưa có doanh thu. Nhập số tiền khi tạo hoặc gia hạn tài khoản.")
        self._history(events)
        self.audit.setText("\n".join(f"{when(e.get('at'))}  {e.get('detail') or e.get('action')}" for e in events[:60]) or "Chưa có nhật ký.")
        self._revocation(db.get("revocation") or {}, scope)
        self._clients(db.get("beacon"))
        if not self.editing:
            self.fill_form(None)
        else:
            account = self._find(self.editing)
            self.fill_form(account) if account else self.fill_form(None)
        pending_key = getattr(self, "_pending_key", None)
        if pending_key:
            self._pending_key = None
            self._show_key(*pending_key)

    def _revocation(self, r, scope):
        root = scope.get("mode") == "root"
        self.revoke_note.setText("Bản chạy từ mã nguồn: khóa / xóa chỉ lưu trên máy này." if not r.get("enabled") else
                                 "Khóa hoặc xóa: máy khách ngừng dùng được trong khoảng 1 giờ (hoặc ngay khi mở lại app). Xóa là thu hồi vĩnh viễn."
                                 if root else "Khóa / xóa chỉ lưu trên máy bạn: key đã cấp vẫn chạy tới ngày hết hạn. Muốn chặn ngay, "
                                 "nhờ Super Admin khóa tài khoản đại lý của bạn.")
        self.revoke_box.setVisible(root and bool(r.get("enabled")))
        if not (root and r.get("enabled")):
            return
        bad = bool(r.get("error")) or r.get("pending")
        self.revoke_chip.setText("Chưa cài token" if not r.get("has_token") else "Chưa đăng được" if bad else "Đã đồng bộ")
        self.revoke_text.setText(f"Đang thu hồi {r.get('revoked')} key (đã khóa hoặc đã xóa). Đăng gần nhất: "
                                 f"{when(r['published_at']) if r.get('published_at') else 'chưa đăng lần nào'}"
                                 f"{' (' + str(r.get('count')) + ' key)' if r.get('published_at') else ''}."
                                 + (" Có thay đổi chưa đăng: máy khách đó vẫn dùng được cho tới khi đăng xong." if r.get("pending") else "")
                                 + (f" Lỗi: {r['error']}" if r.get("error") else "") + (f"\nKho: {r['repo']}" if r.get("repo") else ""))
        self.revoke_publish.setVisible(bool(r.get("has_token")))
        self.token_remove.setVisible(bool(r.get("has_token")))

    def _clients(self, info):
        self.clients_box.setVisible(bool(info))
        if not info:
            self.clients_timer.stop()
            return
        enabled = bool(info.get("enabled"))
        self.clients_enable.setVisible(not enabled)
        self.clients_republish.setVisible(enabled)
        self.clients_table.setVisible(enabled)
        if not enabled:
            self.clients_chip.setText("Chưa bật")
            self.clients_text.setText("Bật để thấy máy khách nào đang mở tool, phiên bản app, hạn bản quyền và số video đang chạy. "
                                      "Máy khách gửi nhịp tim mỗi 10 phút, đã mã hóa bằng khóa riêng của bạn.")
            return
        if not self.clients_timer.isActive():
            self.load_clients()
            self.clients_timer.start()

    def load_clients(self):
        if getattr(self, "_loading_clients", False):
            return
        self._loading_clients = True

        def done(r):
            self._loading_clients = False
            rows = r.get("clients") or []
            online = sum(1 for c in rows if c.get("online"))
            self.clients_chip.setText(f"{online} online / {len(rows)} máy")
            self.st_online.set(str(online), f"{len(rows)} máy báo trong 12 giờ")
            self.clients_text.setText(f"Chưa tải được: {r['error']}" if r.get("error") else
                                      "Online = có nhịp tim trong 20 phút gần nhất. Danh sách giữ các máy đã báo trong 12 giờ qua; tự làm mới mỗi phút."
                                      if rows else "Chưa có máy khách nào báo về.")
            roles = (self.data or {}).get("roles") or {}
            fill(self.clients_table, [["●" if c.get("online") else "○", f"{c.get('account')}\n{roles.get(c.get('role'), c.get('role') or '')}",
                                       str(c.get("machine") or "").split(".")[0], c.get("ver") or "", c.get("os") or "",
                                       CLIENT_STATES.get(c.get("state"), c.get("state") or "") + (f"\nđến {dmy(c['expires'])}" if c.get("expires") else ""),
                                       f"{c.get('running') or 0} đang chạy · {c.get('waiting') or 0} chờ", when(c.get("seen"))] for c in rows])

        def fail(e):
            self._loading_clients = False
            self.clients_text.setText(str(e))
        run_async(lambda: self.api.post("/api/license/clients", {}), done, fail)

    # ---- bảng tài khoản ----
    def _find(self, account_id):
        return next((a for a in ((self.data or {}).get("dashboard") or {}).get("accounts") or [] if a.get("id") == account_id), None)

    def render_rows(self):
        if not self.data or not (self.data.get("status") or {}).get("issuer"):
            return
        q = self.search.text().strip().lower()
        accounts = [a for a in self.data["dashboard"].get("accounts") or [] if not q or q in a.get("name", "").lower() or q in a.get("email", "")]
        rows = []
        for i, a in enumerate(accounts):
            actions = row(button("✎", slot=lambda _=False, a=a: self.fill_form(a), tip="Xem / sửa"),
                          button("↻", slot=lambda _=False, a=a: self.renew(a["id"]), tip="Gia hạn"),
                          button("📋", slot=lambda _=False, a=a: self._copy(a.get("short_code") or a.get("token") or "",
                                                                          f"Đã sao chép {'mã kích hoạt ngắn' if a.get('short_code') else 'key'} của {a.get('name')}."), tip="Sao chép key"),
                          button("✕", danger=True, slot=lambda _=False, a=a: self.delete(a["id"]), tip="Xóa"))
            devices = str(len(a.get("devices") or [])) if a.get("devices") else "Mọi máy"
            rows.append([f"{a.get('name')}\n{a.get('email')}", self.data["roles"].get(a.get("role"), a.get("role")),
                         cell(Pill(ACCOUNT_STATES.get(a.get("state"), a.get("state") or ""), ACCOUNT_KIND.get(a.get("state"), "muted"))),
                         dmy(a.get("expires")), self.data["plans"].get(a.get("plan"), a.get("plan")),
                         f"{a['quota']:,}".replace(",", ".") if a.get("quota") else "∞",
                         devices + (" · quản lý" if a.get("can_issue") else ""), actions])
        fill(self.rows, rows)
        for i in range(len(rows)):
            self.rows.setRowHeight(i, 50)
        self.rows.setMinimumHeight(0)
        self.rows.setFixedHeight(min(520, self.rows.horizontalHeader().height() + 6 + 50 * max(1, len(rows))))
        self.rows_empty.setVisible(not rows)

    # ---- form ----
    def _skill_roles(self):
        return list(self.data.get("skill_roles") or [])

    def _role_changed(self, *_):
        if not self.data or self._filling:
            return
        role = self.ld_role.currentData()
        self._perms((self.data.get("defaults") or {}).get(role, []))

    _filling = False

    def fill_form(self, account):
        d = self.data
        self._filling = True
        self.editing = (account or {}).get("id")
        self.form_title.setText(f"Đang sửa: {account['name']}" if account else "Thêm tài khoản mới")
        scope = d["dashboard"]["scope"]
        self.ld_role.clear()
        for k, v in d["roles"].items():
            if k in scope.get("roles", []):
                self.ld_role.addItem(v, k)
        roles = scope.get("roles") or ["user"]
        want = account.get("role") if account and account.get("role") in roles else ("user" if "user" in roles else roles[-1])
        self.ld_role.setCurrentIndex(max(0, self.ld_role.findData(want)))
        self.ld_name.setText((account or {}).get("name", ""))
        self.ld_email.setText((account or {}).get("email", ""))
        self.plan = (account or {}).get("plan") or "1y"
        while self.plans_lay.count():
            w = self.plans_lay.takeAt(0).widget()
            if w:
                self.plan_group.removeButton(w)
                w.deleteLater()
        for i, (k, v) in enumerate(d["plans"].items()):
            price = (d.get("prices") or {}).get(k)
            r = QRadioButton(f"{v}{' · ' + vnd(price) if price else ''}")
            r.setChecked(k == self.plan)
            r.clicked.connect(lambda _=False, k=k: self._plan(k))
            self.plan_group.addButton(r)
            self.plans_lay.addWidget(r, i // 2, i % 2)
        start = (account or {}).get("start") or dt.date.today().isoformat()
        self.ld_start.setDate(QDate.fromString(start, "yyyy-MM-dd"))
        self.ld_devices.setPlainText("\n".join((account or {}).get("device_codes") or (account or {}).get("devices") or []))
        self.ld_quota.setValue(int((account or {}).get("quota") or 0))
        self.ld_amount.setValue(0 if account else int((d.get("prices") or {}).get(self.plan) or 0))
        self.ld_amount.setVisible(not account)
        self.amount_label.setVisible(not account)
        skill_roles = self._skill_roles()
        self.ld_skill.setVisible(bool(skill_roles))
        self.ld_skill_label.setVisible(bool(skill_roles))
        current = (account or {}).get("permissions")
        if current is None:
            current = [p for p in d["defaults"].get(self.ld_role.currentData(), []) if p in scope.get("permissions", [])]
        self.ld_skill.clear()
        allowed = scope.get("permissions") or list(d["permissions"])
        for k in skill_roles:
            if k in allowed:
                self.ld_skill.addItem(d["permissions"].get(k, k), k)
        chosen = next((p for p in current if p in skill_roles), "skill_viewer" if "skill_viewer" in skill_roles else None)
        self.ld_skill.setCurrentIndex(max(0, self.ld_skill.findData(chosen)))
        self._perms(current)
        self._expiry(account)
        self.renew_btn.setEnabled(bool(account) and bool(scope.get("can_renew")))
        self.lock_btn.setEnabled(bool(account))
        self.delete_btn.setEnabled(bool(account))
        self.lock_btn.setText("🔓 Mở khóa" if (account or {}).get("state") == "locked" else "🔒 Khóa")
        self.save_btn.setText("💾 Lưu thay đổi & tạo key mới" if account else "💾 Lưu & tạo key")
        self.key_box.hide()
        self._filling = False

    def _perms(self, selected):
        d = self.data
        allowed = (d.get("dashboard") or {}).get("scope", {}).get("permissions") or list(d["permissions"])
        for b in self.perm_boxes.values():
            b.deleteLater()
        self.perm_boxes = {}
        # «Cài / đăng nhập Claude Code, Codex» mở cho mọi khách → không cần ô tick
        items = [(k, v) for k, v in d["permissions"].items() if not k.startswith("skill_") and k != "engine_login"]
        for i, (k, v) in enumerate(items):
            b = QCheckBox(v)
            b.setChecked(k in selected and k in allowed)
            b.setEnabled(k in allowed)
            self.perms_lay.addWidget(b, i // 2, i % 2)
            self.perm_boxes[k] = b

    def _plan(self, plan):
        self.plan = plan
        self._expiry(None)
        if self.ld_amount.isVisible():
            self.ld_amount.setValue(int((self.data.get("prices") or {}).get(plan) or 0))

    def _expiry(self, account):
        if self.editing and account is None:
            return
        if account:
            self.ld_expires.setDate(QDate.fromString(account.get("expires") or "", "yyyy-MM-dd"))
            return
        start = self.ld_start.date().toString("yyyy-MM-dd")
        if self.plan == "trial":
            end = (dt.date.fromisoformat(start) + dt.timedelta(days=1)).isoformat()
        else:
            end = add_months(start, {"1m": 1, "1y": 12, "3y": 36}.get(self.plan, 12))
        self.ld_expires.setDate(QDate.fromString(end, "yyyy-MM-dd"))

    def _show_key(self, key, name, short):
        self.key_box.setTitle(f"Key gửi khách: {name}" if name else "Key gửi khách")
        self.long_key.setPlainText(key or "")
        code = (short or {}).get("code") or ""
        self.short.setText(code)
        self.short_note.setText(f"Khách mở {DISPLAY_NAME} → Bản quyền → nhập mã này → Kích hoạt (máy cần có mạng). Mã giữ nguyên khi gia hạn."
                                if code else (short or {}).get("error") or "")
        self.key_box.show()

    # ---- thao tác ----
    def activate(self, key):
        if not key:
            return self.toast("Dán mã kích hoạt người bán gửi.", True)
        self.post("/api/license/activate", {"key": key}, done=lambda _r: (self.key_input.clear(), self.load()),
                  ok_message=lambda r: (r.get("status") or {}).get("message") or "Đã kích hoạt.")

    def deactivate(self):
        if confirm(self, "Gỡ key bản quyền khỏi máy này?"):
            self.post("/api/license/deactivate", {}, done=lambda _r: self.load(), ok_message="Đã gỡ key.")

    def check(self):
        def done(r):
            self.load()
            c = r.get("check") or {}
            if c.get("ok"):
                self.toast(c.get("updated") or "Đã kiểm tra: chưa có key mới. Nếu Super Admin vừa đổi quyền mà vẫn chưa nhận, "
                                              "nhờ Super Admin gửi key mới để dán vào «Kích hoạt key mới».")
            else:
                self.toast("Chưa kiểm tra được: " + str((r.get("check") or {}).get("error")), True)
        self.post("/api/license/check", {}, done=done)

    def init_signing(self):
        if confirm(self, "Khởi tạo khóa Super Admin trên máy này?\n\nChỉ làm trên máy của người bán. Khóa ký được lưu trong thư mục "
                         "dữ liệu: hãy sao lưu và KHÔNG gửi cho ai."):
            self.post("/api/license/init-signing", {"confirm": True}, done=lambda _r: self.load(),
                      ok_message="Đã tạo khóa Super Admin. Sao chép khóa công khai để gắn vào app.")

    def save(self):
        perms = [k for k, b in self.perm_boxes.items() if b.isChecked()]
        if self.ld_skill.isVisible() and self.ld_skill.currentData():
            perms.append(self.ld_skill.currentData())
        body = {"id": self.editing, "name": self.ld_name.text(), "email": self.ld_email.text(), "role": self.ld_role.currentData(),
                "plan": self.plan, "start": self.ld_start.date().toString("yyyy-MM-dd"),
                "expires": self.ld_expires.date().toString("yyyy-MM-dd"), "devices": self.ld_devices.toPlainText(),
                "quota": self.ld_quota.value(), "amount": self.ld_amount.value() if self.ld_amount.isVisible() else 0,
                "permissions": perms}
        old = self._find(self.editing) if self.editing else None
        if old and old.get("name", "").strip() != body["name"].strip() and not confirm(
                self, f"Bạn đang SỬA tài khoản “{old['name']}” thành “{body['name'].strip()}”, KHÔNG tạo tài khoản mới.\n\n"
                      "Muốn thêm khách mới: bấm No rồi bấm “+ Thêm tài khoản”.\n\nVẫn đổi tên tài khoản này?"):
            return

        def done(r):
            self.editing = r["account"]["id"] if old else None
            self._pending_key = (r.get("key"), r["account"].get("name"), r.get("short"))
            self.load()
            short = r.get("short") or {}
            self.toast(("Đã lưu. Máy khách tự nhận thay đổi trong khoảng 5 phút (hoặc khi mở lại app), không cần gửi key mới."
                        if short.get("code") else f"Đã lưu và tạo key mới. {short.get('error') or ''} Gửi key mới cho khách.")
                       if old else f"Đã tạo tài khoản {r['account'].get('name')}. Sao chép mã kích hoạt gửi cho khách.")
        self.post("/api/license/accounts", body, done=done)

    def renew(self, account_id):
        a = self._find(account_id)
        if not a:
            return
        prices = self.data.get("prices") or {}
        plans = list(self.data.get("plans") or {})
        plan, ok = QInputDialog.getItem(self, "Gia hạn", f"Gia hạn “{a['name']}” (hết hạn {dmy(a.get('expires'))}). Chọn gói:",
                                        [f"{k} · {self.data['plans'][k]}" for k in plans], plans.index("1y") if "1y" in plans else 0, False)
        if not ok:
            return
        plan = plan.split(" · ")[0]
        amount, ok = QInputDialog.getInt(self, "Gia hạn", "Số tiền thu (VNĐ). Nhập 0 nếu miễn phí:", int(prices.get(plan) or 0), 0, 2_000_000_000, 10000)
        if not ok:
            return

        def done(r):
            self.editing = r["account"]["id"]
            self._pending_key = (r.get("key"), r["account"].get("name"), r.get("short"))
            self.load()
            short = r.get("short") or {}
            self.toast(f"Đã gia hạn tới {dmy(r['account'].get('expires'))}. " + (
                "Máy khách tự cập nhật trong khoảng 5 phút (hoặc khi mở lại app)." if short.get("code") else
                f"{short.get('error') or ''} Gửi key mới cho khách."))
        self.post("/api/license/renew", {"id": account_id, "plan": plan, "amount": amount}, done=done)

    def _revoke_toast(self, r, done):
        if not r:
            return self.toast(done)
        if r.get("local"):
            return self.toast(done + " " + (r.get("message") or ""))
        if r.get("error"):
            return self.toast(f"{done} Nhưng chưa đăng thu hồi online: {r['error']}", True)
        self.toast(done + " Đã đăng danh sách thu hồi online.")

    def lock(self):
        a = self._find(self.editing)
        if not a:
            return
        self.post("/api/license/lock", {"id": a["id"], "locked": a.get("state") != "locked"}, done=lambda r: (
            self.load(), self._revoke_toast(r.get("revocation"), "Đã khóa tài khoản." if r["account"].get("state") == "locked" else "Đã mở khóa.")))

    def delete(self, account_id):
        a = self._find(account_id)
        if not a or not confirm(self, f"Xóa tài khoản “{a['name']}”?\n\nKey của tài khoản này bị thu hồi vĩnh viễn, không mở lại được "
                                      "(muốn dùng lại phải tạo tài khoản mới)."):
            return

        def done(r):
            if self.editing == account_id:
                self.editing = None
            self.load()
            self._revoke_toast(r.get("revocation"), f"Đã xóa {a['name']}.")
        self.post("/api/license/delete", {"id": account_id, "confirm": True}, done=done)

    def publish(self):
        self.post("/api/license/publish", {}, done=lambda r: (self.load(), self.toast(r["revocation"]["error"], True) if (
            r.get("revocation") or {}).get("error") else self.toast("Đã đăng danh sách thu hồi.")))

    def save_token(self):
        token = self.token.text().strip()
        if not token:
            return self.toast("Dán token GitHub.", True)
        self.token.clear()
        self.post("/api/license/publisher", {"token": token}, done=lambda r: (self.load(), self.toast(
            "Đã lưu token nhưng chưa đăng được: " + r["revocation"]["error"], True) if (r.get("revocation") or {}).get("error")
            else self.toast("Đã lưu token và đăng danh sách thu hồi.")))

    def remove_token(self):
        if confirm(self, "Xóa token GitHub khỏi máy này? Sau đó khóa / xóa tài khoản sẽ không đăng thu hồi online được."):
            self.post("/api/license/publisher", {"token": ""}, done=lambda _r: self.load(), ok_message="Đã xóa token.")

    def enable_clients(self):
        if confirm(self, "Bật theo dõi máy khách online? Tool cấp lại key (giữ nguyên hạn, role, quyền) cho mọi tài khoản đang hoạt động "
                         "và đăng lên kênh tự cập nhật."):
            self.republish()

    def republish(self):
        skill = self.clients_skill.currentData() or None
        if skill and not confirm(self, f"Đặt «{self.clients_skill.currentText().split('→')[-1].strip()}» ở AI Skill Center cho MỌI "
                                       "khách (User / Viewer) rồi đăng lại key? Nhân sự (Manager, Admin) giữ nguyên."):
            return
        # chạy nền: mỗi key đăng lên GitHub mất vài giây, nhiều tài khoản sẽ quá thời gian chờ nếu đợi một lần
        self.post("/api/license/beacon", {"background": True, "skill_role": skill}, refresh=False,
                  done=lambda r: self._show_beacon((r or {}).get("job") or {}))

    def _show_beacon(self, job):
        if job.get("running"):
            total = job.get("total") or 0
            self.clients_republish.setEnabled(False)
            self.clients_enable.setEnabled(False)
            self.clients_republish.setText(f"Đang đăng {job.get('done', 0)}/{total} key…" if total else "Đang cấp lại key…")
            if not self.beacon_timer.isActive():
                self.beacon_timer.start()
            return
        self.beacon_timer.stop()
        self.clients_republish.setEnabled(True)
        self.clients_enable.setEnabled(True)
        self.clients_republish.setText("Đăng lại key cho máy khách")
        if job.get("finished"):
            changed = f" Đã đổi vai trò Skill Center cho {job['changed']} khách." if job.get("changed") else ""
            self.toast(f"Đăng được {job.get('published')}/{job.get('count')} key; lỗi: {job['error']}" if job.get("error") else
                       f"Đã đăng {job.get('published')}/{job.get('count')} key.{changed} Máy khách tự nhận trong khoảng 5 phút.",
                       bool(job.get("error")))
            self.load()

    def _poll_beacon(self):
        if getattr(self, "_polling_beacon", False):
            return
        self._polling_beacon = True

        def done(r):
            self._polling_beacon = False
            self._show_beacon((r or {}).get("job") or {})

        def fail(_e):
            self._polling_beacon = False
        run_async(lambda: self.api.post("/api/license/beacon-status", {}), done, fail)
