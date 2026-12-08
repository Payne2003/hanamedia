"""Proxy Store: Cửa hàng · Proxy của tôi · Đơn hàng · Quản trị bán hàng (chỉ khi máy chủ xác nhận quyền seller).

Mọi giá, tồn kho, trạng thái đơn, quyền seller đến từ máy chủ bán hàng qua app.py (/api/proxy-store/*); trang này
không tự tính tiền hay tự đánh dấu đã thanh toán. Mật khẩu proxy không bao giờ đến giao diện (chỉ tên đăng nhập che).
"""
import time
import uuid
from html import escape

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QBoxLayout, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QPlainTextEdit, QRadioButton, QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

from .. import icons
from ..base import Page, scroll_page
from ..widgets import (FitStack, Pill, Segmented, StatCard, Stepper, Switch, button, colors, confirm, field, fill, hline,
                       kv_row, label, note, page_header, row, section, stat_row, switch_row, table, themed)

TABS = [("store", "Cửa hàng"), ("mine", "Proxy của tôi"), ("orders", "Đơn hàng"), ("seller", "Quản trị bán hàng")]
STATUS = {"CREATED": ("Mới tạo", "muted"), "PAYMENT_PENDING": ("Chờ thanh toán", "warn"), "PAID": ("Đã thanh toán", "info"),
          "FULFILLING": ("Đang bàn giao", "info"), "DELIVERED": ("Đã bàn giao", "ok"), "EXPIRED": ("Hết hạn giữ hàng", "muted"),
          "CANCELLED": ("Đã hủy", "muted"), "PAYMENT_REVIEW": ("Đang đối soát", "warn"),
          "FULFILLMENT_FAILED": ("Bàn giao lỗi", "danger"), "REFUND_PENDING": ("Chờ hoàn tiền", "warn"),
          "REFUNDED": ("Đã hoàn tiền", "muted")}
PROXY_STATUS = {"active": ("Đang sử dụng", "ok"), "pending": ("Chờ mở lại app", "warn"), "expiring": ("Sắp hết hạn", "warn"),
                "expired": ("Hết hạn", "danger"), "available": ("Khả dụng", "info")}
ORDER_FILTERS = [("all", "Tất cả"), ("pending", "Chờ thanh toán"), ("delivered", "Đã bàn giao"), ("review", "Cần xử lý"),
                 ("closed", "Đã hủy")]
FILTER_STATUSES = {"pending": ("CREATED", "PAYMENT_PENDING"), "delivered": ("DELIVERED",),
                   "review": ("PAYMENT_REVIEW", "FULFILLMENT_FAILED", "REFUND_PENDING", "PAID", "FULFILLING"),
                   "closed": ("CANCELLED", "EXPIRED", "REFUNDED")}
ATTENTION = ("PAYMENT_REVIEW", "FULFILLMENT_FAILED", "REFUND_PENDING")


def money(v):
    try:
        return f"{int(v):,}".replace(",", ".") + " ₫"
    except (TypeError, ValueError):
        return "—"


def day(t):
    return time.strftime("%d/%m/%Y", time.localtime(float(t))) if t else "—"


def left(expires):
    if not expires:
        return "Không giới hạn"
    days = (float(expires) - time.time()) / 86400
    if days < 0:
        return "Đã hết hạn"
    return f"{int(days)} ngày" if days >= 1 else f"{max(1, int(days * 24))} giờ"


def status_pill(status):
    text, kind = STATUS.get(status, (status or "—", "muted"))
    return Pill(text, kind)


def cell(*widgets):
    holder = QWidget()
    h = QHBoxLayout(holder)
    h.setContentsMargins(8, 0, 8, 0)
    h.setSpacing(6)
    for w in widgets:
        h.addWidget(w)
    h.addStretch(1)
    return holder


def fit(t, min_row=48):
    """QTableWidget tự co cột theo chữ, không theo widget trong ô → đo widget để nút / nhãn không bị cắt."""
    from PySide6.QtWidgets import QHeaderView
    header = t.horizontalHeader()
    for col in range(t.columnCount()):
        widths = [t.cellWidget(r, col).sizeHint().width() for r in range(t.rowCount()) if t.cellWidget(r, col)]
        if widths and header.sectionResizeMode(col) != QHeaderView.Stretch:
            header.setSectionResizeMode(col, QHeaderView.Fixed)
            t.setColumnWidth(col, max(widths) + 24)  # QSS (chữ đậm của viên trạng thái) áp sau khi đo
    for r in range(t.rowCount()):
        heights = [t.cellWidget(r, c).sizeHint().height() for c in range(t.columnCount()) if t.cellWidget(r, c)]
        t.setRowHeight(r, max([min_row] + [h + 10 for h in heights]))
    # bảng cao vừa đủ số dòng (trang đã cuộn; không lồng thanh cuộn thứ hai)
    rows = sum(t.rowHeight(r) for r in range(t.rowCount()))
    t.setFixedHeight(max(120, t.horizontalHeader().height() + rows + 6))


def small_button(text, slot, primary=False, enabled=True, tip=None):
    b = button(text, primary=primary, slot=slot, tip=tip)
    b.setProperty("small", True)
    b.setEnabled(enabled)
    return b


class Flag(QLabel):
    """Huy hiệu mã quốc gia (vẽ, không phụ thuộc font emoji của Windows)."""

    def __init__(self, code, size=34):
        super().__init__()
        self.code = (code or "??").upper()[:2]
        self.setFixedSize(size, size)

    def paintEvent(self, _e):
        c = colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(c["accent_line"]), 1))
        p.setBrush(QColor(c["accent_soft"]))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 9, 9)
        f = p.font()
        f.setBold(True)
        f.setPixelSize(int(self.height() * 0.36))
        p.setFont(f)
        p.setPen(QColor(c["accent_fg"]))
        p.drawText(self.rect(), Qt.AlignCenter, self.code)


class Banner(QFrame):
    """Băng đầu trang Cửa hàng: nền chuyển màu tím → navy, chữ HANAMEDIA NETWORK."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(132)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(26, 20, 26, 20)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.eyebrow = label("HANAMEDIA NETWORK", "eyebrow", wrap=False)
        self.title = label("Kết nối ổn định. Quản lý tập trung.", "bannerTitle")
        self.sub = label("Proxy riêng cho tài khoản Muse: mua, kiểm tra và áp dụng ngay trong app. "
                         "Giá và tồn kho cập nhật từ máy chủ bán hàng.", "bannerSub")
        for w in (self.eyebrow, self.title, self.sub):
            col.addWidget(w)
        lay.addLayout(col, 1)
        self.side = QVBoxLayout()
        self.side.setSpacing(6)
        lay.addLayout(self.side)
        themed(self, lambda c: self.setStyleSheet(
            f"QLabel#bannerTitle {{ font-size: 24px; font-weight: 800; color: {c['text']}; }}"
            f"QLabel#bannerSub {{ color: {c['muted']}; font-size: 13px; }}"))

    def paintEvent(self, _e):
        c = colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        g = QLinearGradient(0, 0, self.width(), self.height())
        g.setColorAt(0, QColor(c["accent_soft"]))
        g.setColorAt(0.65, QColor(c["panel"]))
        g.setColorAt(1, QColor(c["info_soft"]))
        p.setPen(QPen(QColor(c["accent_line"]), 1))
        p.setBrush(g)
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 14, 14)
        # vòng tròn mạng lưới mờ bên phải
        p.setPen(QPen(QColor(c["accent_line"]), 1))
        p.setBrush(Qt.NoBrush)
        cx, cy = self.width() - 90, self.height() / 2
        for r in (26, 46, 66):
            p.drawEllipse(QRectF(cx - r, cy - r, 2 * r, 2 * r))


class Timeline(QWidget):
    """Tiến trình đơn: chấm + đường nối, mỗi sự kiện một dòng (trạng thái, ghi chú, thời gian)."""

    def __init__(self):
        super().__init__()
        self.events = []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

    def set_events(self, events):
        self.events = list(events or [])
        self.setMinimumHeight(max(40, 52 * len(self.events)))
        self.updateGeometry()
        self.update()

    def paintEvent(self, _e):
        if not self.events:
            return
        c = colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        step = 52
        for i, ev in enumerate(self.events):
            y = 10 + i * step
            last = i == len(self.events) - 1
            _text, kind = STATUS.get(ev.get("status"), ("", "muted"))
            color = {"ok": c["success"], "warn": c["warn"], "danger": c["danger"], "info": c["info"]}.get(kind, c["accent"])
            if not last:
                p.setPen(QPen(QColor(c["border2"]), 2))
                p.drawLine(9, y + 10, 9, y + step)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color))
            p.drawEllipse(QRectF(3, y, 12, 12))
            f = p.font()
            f.setPixelSize(13)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(c["text"]))
            p.drawText(28, y + 11, STATUS.get(ev.get("status"), (ev.get("status"), ""))[0])
            f.setBold(False)
            f.setPixelSize(11)
            p.setFont(f)
            p.setPen(QColor(c["muted"]))
            when = time.strftime("%H:%M %d/%m", time.localtime(float(ev.get("at") or 0)))
            p.drawText(28, y + 28, f"{when} · {str(ev.get('note') or '')[:60]}")


class Bars(QWidget):
    """Kho theo khu vực: nhãn + thanh ngang + số."""

    def __init__(self):
        super().__init__()
        self.rows = []

    def set_rows(self, rows):
        self.rows = list(rows)
        self.setMinimumHeight(max(30, 34 * len(self.rows)))
        self.updateGeometry()
        self.update()

    def paintEvent(self, _e):
        if not self.rows:
            return
        c = colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        top = max([v for _, v in self.rows] + [1])
        label_w, num_w = 120, 44
        bar_w = max(40, self.width() - label_w - num_w - 12)
        f = p.font()
        f.setPixelSize(12)
        p.setFont(f)
        for i, (name, value) in enumerate(self.rows):
            y = 6 + i * 34
            p.setPen(QColor(c["text"]))
            p.drawText(QRectF(0, y, label_w - 8, 18), Qt.AlignLeft | Qt.AlignVCenter, name)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["panel2"]))
            p.drawRoundedRect(QRectF(label_w, y + 4, bar_w, 10), 5, 5)
            p.setBrush(QColor(c["accent"]))
            p.drawRoundedRect(QRectF(label_w, y + 4, max(6, bar_w * value / top) if value else 0, 10), 5, 5)
            p.setPen(QColor(c["muted"]))
            p.drawText(QRectF(label_w + bar_w + 8, y, num_w, 18), Qt.AlignRight | Qt.AlignVCenter, str(value))


class Responsive(QWidget):
    """Hai cột (chính + phụ) xếp ngang; dưới ngưỡng rộng thì xếp dọc (cho cửa sổ 960×640)."""

    def __init__(self, main, side, side_width=340, breakpoint=1180):
        super().__init__()
        self.lay = QBoxLayout(QBoxLayout.LeftToRight, self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(14)
        self.lay.addWidget(main, 1)
        self.lay.addWidget(side)
        self.side, self.side_width, self.breakpoint = side, side_width, breakpoint
        side.setFixedWidth(side_width)

    def resizeEvent(self, e):
        wide = e.size().width() >= self.breakpoint
        self.lay.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)
        if wide:
            self.side.setFixedWidth(self.side_width)
        else:
            self.side.setMinimumWidth(0)
            self.side.setMaximumWidth(16777215)
        super().resizeEvent(e)


# ---------------------------------------------------------------------------------------------------------------------
class CheckoutDialog(QDialog):
    """Chọn gói › Thanh toán › Nhận proxy. Đơn tạo trên máy chủ (giá máy chủ), một mã chống trùng cho cả hộp thoại."""

    def __init__(self, page, product=None, renew=None):
        super().__init__(page)
        self.page, self.product, self.renew = page, product or {}, renew
        self.order = None
        self.idem = uuid.uuid4().hex
        self.setWindowTitle("Mua proxy" if not renew else "Gia hạn proxy")
        self.setMinimumWidth(760)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)
        head = QHBoxLayout()
        title = label("Gia hạn proxy" if renew else "Thanh toán đơn proxy", "h2", wrap=False)
        head.addWidget(title, 1)
        if page.sandbox:
            head.addWidget(Pill("Môi trường minh họa", "warn"))
        lay.addLayout(head)
        self.stepper = Stepper()
        lay.addWidget(self.stepper)

        body = QHBoxLayout()
        body.setSpacing(14)
        left, ll = section("Thông tin đơn")
        p = self.product
        top = QHBoxLayout()
        top.addWidget(Flag(p.get("country") or (renew or {}).get("country"), 40))
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label(p.get("country_name") or (renew or {}).get("name") or "Proxy", "h3", wrap=False))
        col.addWidget(label(f"{p.get('kind_name', 'IP tĩnh')} · {str(p.get('protocol') or 'http').upper()} · "
                            f"{p.get('duration_days', 30)} ngày" if p else "Gia hạn thêm một chu kỳ cho proxy đang có",
                            "muted", wrap=False))
        top.addLayout(col, 1)
        ll.addLayout(top)
        self.qty = QSpinBox()
        self.qty.setRange(1, max(1, min(20, int(p.get("stock") or 1))))
        self.qty.setEnabled(not renew)
        self.qty.valueChanged.connect(self._summary)
        ll.addWidget(field("Số lượng", self.qty))
        ll.addWidget(label("Phương thức thanh toán", "fieldLabel", wrap=False))
        self.methods = []
        raw_methods = list(getattr(page, "payment_methods", None) or [])
        if not raw_methods:
            raw_methods = [
                {"id": "sandbox", "name": "Cổng SANDBOX (minh họa, không trừ tiền thật)",
                 "mode": "sandbox", "status": "available" if page.sandbox else "disabled", "enabled": bool(page.sandbox)},
                {"id": "bank", "name": "Chuyển khoản ngân hàng", "mode": "production", "status": "unconfigured", "enabled": False},
                {"id": "wallet", "name": "Ví điện tử (MoMo / VNPay)", "mode": "production", "status": "unconfigured", "enabled": False},
            ]
        status_note = {"available": "", "unconfigured": " — chưa cấu hình", "disabled": " — tạm vô hiệu hóa"}
        first_enabled = None
        for item in raw_methods:
            mode = str(item.get("mode") or ("sandbox" if page.sandbox else "production"))
            st_key = str(item.get("status") or ("available" if item.get("enabled") else "unconfigured"))
            is_enabled = bool(item.get("enabled")) and st_key == "available"
            # Không bao giờ bật phương thức production khi máy chủ chưa xác nhận live_payments
            if mode == "production" and not getattr(page, "live_payments", False):
                is_enabled = False
                if st_key == "available":
                    st_key = "unconfigured"
            badge = "[SANDBOX] " if mode == "sandbox" else "[PRODUCTION] "
            suffix = status_note.get(st_key, "")
            r = QRadioButton(f"{badge}{item.get('name') or item.get('id')}{suffix}")
            r.setEnabled(is_enabled)
            r.setProperty("method", str(item.get("id") or ""))
            r.setProperty("mode", mode)
            r.setProperty("status", st_key)
            r.toggled.connect(self._summary)
            self.methods.append(r)
            ll.addWidget(r)
            if is_enabled and first_enabled is None:
                first_enabled = r
        if first_enabled is not None:
            first_enabled.setChecked(True)
        else:
            ll.addWidget(note("Chưa có phương thức thanh toán khả dụng trên máy chủ này. Liên hệ quản trị để cấu hình cổng thanh toán.",
                              "warn", "alert"))
        self.email = QLineEdit()
        self.email.setPlaceholderText("Proxy được bàn giao ngay trong app (Proxy của tôi)")
        self.email.setEnabled(False)
        self.email.setToolTip("Máy chủ hiện chưa gửi email; proxy bàn giao trong app.")
        ll.addWidget(field("Email nhận thông báo", self.email))
        self.terms = QCheckBox("Tôi đồng ý điều khoản sử dụng proxy")
        self.terms.toggled.connect(self._summary)
        ll.addWidget(self.terms)
        ll.addWidget(label("Proxy dùng cho tài khoản của bạn; không chia sẻ / bán lại. Hoàn tiền theo chính sách cửa hàng.", "small"))
        body.addWidget(left, 3)

        right, rl = section("Tóm tắt đơn")
        right.setFixedWidth(280)
        self.kv_unit = kv_row("Đơn giá")
        self.kv_qty = kv_row("Số lượng")
        self.kv_time = kv_row("Thời hạn")
        self.kv_total = kv_row("Tổng thanh toán")
        self.kv_total.value.setObjectName("statValue")
        for w in (self.kv_unit, self.kv_qty, self.kv_time, hline(), self.kv_total):
            rl.addWidget(w)
        rl.addWidget(label("Giá do máy chủ bán hàng xác nhận khi tạo đơn. Kho được giữ 15 phút chờ thanh toán.", "small"))
        rl.addStretch(1)
        self.go = button("Tạo đơn && thanh toán", primary=True, icon="card", slot=self.create)
        self.go.setMinimumHeight(40)
        rl.addWidget(self.go)
        body.addWidget(right)
        lay.addLayout(body)

        self.pay_box, pl = section("Thanh toán")
        self.pay_info = label("", "muted")
        pl.addWidget(self.pay_info)
        self.open_btn = button("Mở trang thanh toán", primary=True, icon="link", slot=self.open_checkout)
        self.check_btn = button("Kiểm tra trạng thái", icon="refresh", slot=self.poll)
        self.cancel_btn = button("Hủy đơn", danger=True, slot=self.cancel_order)
        pl.addWidget(row(self.open_btn, self.check_btn, None, self.cancel_btn, stretch_end=False))
        lay.addWidget(self.pay_box)
        self.pay_box.setVisible(False)
        self.done_note = note("", "ok", "check")
        lay.addWidget(self.done_note)
        self.done_note.setVisible(False)
        lay.addWidget(row(None, button("Đóng", slot=self.accept), stretch_end=False))
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.poll)
        self._steps(0)
        self._summary()

    def _steps(self, at):
        names = ["Chọn gói", "Thanh toán", "Nhận proxy"]
        self.stepper.set_steps([(n, "done" if i < at else "active" if i == at else "waiting") for i, n in enumerate(names)])

    def _unit(self):
        return int(self.product.get("price_vnd") or (self.renew or {}).get("price_vnd") or 0)

    def _summary(self):
        unit, qty = self._unit(), self.qty.value()
        self.kv_unit.value.setText(money(unit) if unit else "Theo giá máy chủ")
        self.kv_qty.value.setText(str(qty))
        self.kv_time.value.setText(f"{self.product.get('duration_days', 30)} ngày")
        self.kv_total.value.setText(money(unit * qty) if unit else "—")
        method = any(m.isEnabled() and m.isChecked() for m in self.methods)
        self.go.setEnabled(self.order is None and self.terms.isChecked() and method)
        self.go.setToolTip("" if method else "Chưa có phương thức thanh toán khả dụng.")

    def create(self):
        items = [{"sku": self.product.get("sku"), "quantity": self.qty.value()}] if not self.renew else None
        body = {"items": items, "idempotency_key": self.idem}
        if self._unit() and not self.renew:
            body["expected_total_vnd"] = self._unit() * self.qty.value()
        if self.renew:
            body["renew_of"] = self.renew.get("entitlement")
        self.go.setEnabled(False)

        def created(res):
            self.page.post("/api/proxy-store/pay", {"id": res["order"]["id"]}, self.show_order, refresh=False)

        def failed(error):
            self.go.setEnabled(True)
            self.page.toast(error, True)
        from ..api import run_async
        run_async(lambda: self.page.api.post("/api/proxy-store/order", body), created, failed)

    def show_order(self, res):
        order = self.order = res.get("order") or res
        self._summary()
        status = order.get("status")
        pay = order.get("payment") or {}
        self.pay_box.setVisible(status in ("CREATED", "PAYMENT_PENDING"))
        if status in ("CREATED", "PAYMENT_PENDING"):
            self._steps(1)
            until = time.strftime("%H:%M", time.localtime(float(order.get("reserve_until") or 0)))
            self.pay_info.setText(f"Mã đơn <b>{order['id']}</b> · {money(order.get('total_vnd'))} · giữ hàng đến {until}. "
                                  f"Mã thanh toán: {pay.get('reference') or '—'}."
                                  + (" <b>SANDBOX: không có giao dịch thật.</b>" if order.get("sandbox") else ""))
            self.pay_info.setTextFormat(Qt.RichText)
            self.timer.start()
        elif status == "DELIVERED":
            self.timer.stop()
            self._steps(2)
            self.page.post("/api/proxy-store/sync", {}, lambda _r: self._delivered(), refresh=False)
        else:
            self.timer.stop()
            text, kind = STATUS.get(status, (status, "muted"))
            self.done_note.text.setText(f"Đơn {order.get('id')}: {text}.")
            self.done_note.setProperty("kind", kind if kind != "muted" else "warn")
            self.done_note.style().unpolish(self.done_note)
            self.done_note.style().polish(self.done_note)
            self.done_note.setVisible(True)
        self.page.orders_dirty = True

    def _delivered(self):
        self.stepper.set_steps([("Chọn gói", "done"), ("Thanh toán", "done"), ("Nhận proxy", "done")])
        self.done_note.text.setText("Proxy đã bàn giao và có trong «Proxy của tôi». Bấm «Áp dụng cho Muse» để dùng.")
        self.done_note.setVisible(True)
        self.page.load_mine()

    def open_checkout(self):
        url = (self.order or {}).get("payment", {}).get("checkout_url") or ""
        if url.startswith("/"):
            url = (self.page.store_state.get("url") or "") + url
        if url.startswith("https://") or url.startswith("http://127.0.0.1") or url.startswith("http://localhost"):
            QDesktopServices.openUrl(QUrl(url))
        else:
            self.page.toast("Đường dẫn thanh toán không hợp lệ.", True)

    def poll(self):
        if self.order:
            self.page.post("/api/proxy-store/order-status", {"id": self.order["id"]}, self.show_order, refresh=False)

    def cancel_order(self):
        if self.order and confirm(self, "Hủy đơn này và trả hàng về kho?"):
            self.page.post("/api/proxy-store/cancel", {"id": self.order["id"]}, self.show_order, "Đã hủy đơn", refresh=False)

    def done(self, result):
        self.timer.stop()
        super().done(result)


class AddProxyDialog(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.setWindowTitle("Thêm proxy ngoài")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Ví dụ: Proxy văn phòng")
        self.proxy = QLineEdit()
        self.proxy.setPlaceholderText("host:port:user:pass  hoặc  http://host:port  /  socks5://host:port")
        self.proxy.setEchoMode(QLineEdit.PasswordEchoOnEdit)
        lay.addWidget(field("Tên gợi nhớ", self.name))
        lay.addWidget(field("Proxy", self.proxy))
        lay.addWidget(note("Mật khẩu proxy lưu trong kho khóa của máy, không hiển thị lại và không ghi log.", "muted", "shield"))
        lay.addWidget(row(None, button("Hủy", slot=self.reject),
                          button("Lưu proxy", primary=True, icon="check", slot=self.accept), stretch_end=False))


class ProductDialog(QDialog):
    def __init__(self, page, product=None):
        super().__init__(page)
        p = product or {}
        self.setWindowTitle("Sản phẩm" if product else "Thêm sản phẩm")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        self.sku = QLineEdit(p.get("sku", ""))
        self.sku.setPlaceholderText("SG-DC-30")
        self.sku.setEnabled(not product)
        self.name = QLineEdit(p.get("name", ""))
        self.country = QLineEdit(p.get("country", ""))
        self.country.setMaxLength(2)
        self.country_name = QLineEdit(p.get("country_name", ""))
        self.protocol = QComboBox()
        for v in ("http", "https", "socks5"):
            self.protocol.addItem(v.upper(), v)
        self.protocol.setCurrentIndex(max(0, self.protocol.findData(p.get("protocol", "http"))))
        self.kind = QComboBox()
        for v, t in (("static", "IP tĩnh"), ("datacenter", "Datacenter"), ("residential", "Residential")):
            self.kind.addItem(t, v)
        self.kind.setCurrentIndex(max(0, self.kind.findData(p.get("kind", "datacenter"))))
        self.days = QSpinBox()
        self.days.setRange(1, 3650)
        self.days.setValue(int(p.get("duration_days") or 30))
        self.price = QSpinBox()
        self.price.setRange(1000, 100_000_000)
        self.price.setSingleStep(1000)
        self.price.setValue(int(p.get("price_vnd") or 100000))
        self.desc = QPlainTextEdit(p.get("description", ""))
        self.desc.setPlaceholderText("Mỗi dòng một đặc điểm (hiện trên thẻ sản phẩm)")
        self.desc.setFixedHeight(80)
        self.visible = Switch(checked=p.get("visible", True) is not False)
        self.featured = Switch(checked=bool(p.get("featured")))
        lay.addWidget(row(field("SKU", self.sku), field("Tên sản phẩm", self.name), stretch_end=False))
        lay.addWidget(row(field("Mã quốc gia", self.country), field("Tên khu vực", self.country_name), stretch_end=False))
        lay.addWidget(row(field("Giao thức", self.protocol), field("Loại", self.kind), field("Thời hạn (ngày)", self.days),
                          field("Giá (VND)", self.price), stretch_end=False))
        lay.addWidget(field("Đặc điểm", self.desc))
        lay.addWidget(switch_row("Hiển thị trong cửa hàng", self.visible))
        lay.addWidget(switch_row("Gói nổi bật", self.featured))
        lay.addWidget(row(None, button("Hủy", slot=self.reject), button("Lưu", primary=True, icon="check", slot=self.accept),
                          stretch_end=False))

    def data(self):
        return {"sku": self.sku.text().strip().upper(), "name": self.name.text().strip(),
                "country": self.country.text().strip().upper(), "country_name": self.country_name.text().strip(),
                "protocol": self.protocol.currentData(), "kind": self.kind.currentData(), "duration_days": self.days.value(),
                "price_vnd": self.price.value(), "description": self.desc.toPlainText().strip(),
                "visible": self.visible.isChecked(), "featured": self.featured.isChecked()}


class ImportDialog(QDialog):
    def __init__(self, page, products, sku=None):
        super().__init__(page)
        self.setWindowTitle("Nhập kho proxy")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        self.sku = QComboBox()
        for p in products:
            self.sku.addItem(f"{p['sku']} · {p['name']}", p["sku"])
        if sku:
            self.sku.setCurrentIndex(max(0, self.sku.findData(sku)))
        self.lines = QPlainTextEdit()
        self.lines.setPlaceholderText("Mỗi dòng một proxy: host:port:user:pass  hoặc  http://host:port")
        self.lines.setMinimumHeight(180)
        lay.addWidget(field("Sản phẩm", self.sku))
        lay.addWidget(field("Danh sách proxy", self.lines))
        lay.addWidget(note("Máy chủ kiểm định dạng, bỏ dòng trùng và mã hóa mật khẩu trước khi lưu kho.", "muted", "shield"))
        lay.addWidget(row(None, button("Hủy", slot=self.reject), button("Nhập kho", primary=True, icon="upload", slot=self.accept),
                          stretch_end=False))


# ---------------------------------------------------------------------------------------------------------------------
class ProxyPage(Page):
    key = "proxy"
    title = "Proxy Store"

    def __init__(self, window):
        super().__init__(window)
        self.tab = "store"
        self.store_state = {}
        self.sandbox = True
        self.live_payments = False
        self.payment_methods = []
        self.products = []
        self.mine = {"items": []}
        self.orders = []
        self.report = {}
        self.admin_orders = []
        self.selected_proxy = None
        self.selected_order = None
        self.orders_dirty = True
        self._loading = set()

        lay = scroll_page(self)
        self.sandbox_chip = Pill("● Môi trường minh họa", "warn")
        self.sandbox_chip.setToolTip("Cổng thanh toán SANDBOX: không có giao dịch thật. Bán hàng thật cần chủ cửa hàng kết nối cổng.")
        self.btn_external = button("Thêm proxy ngoài", icon="plus", slot=self.add_external)
        self.btn_buy_more = button("Mua thêm proxy", primary=True, icon="cart", slot=lambda: self.go("store"))
        self.btn_import = button("Nhập kho", icon="upload", slot=self.import_stock)
        self.btn_product = button("Thêm sản phẩm", primary=True, icon="plus", slot=lambda: self.edit_product(None))
        self.btn_seller = button("Quản trị", icon="lock", slot=self.seller_login,
                                 tip="Đăng nhập quản trị bán hàng (máy chủ kiểm token của chủ cửa hàng)")
        self.header = page_header("Tài nguyên / Proxy Store", "Proxy Store",
                                  "Mua, quản lý và áp dụng proxy cho tài khoản Muse.",
                                  [self.sandbox_chip, self.btn_seller, self.btn_external, self.btn_buy_more, self.btn_import,
                                   self.btn_product])
        lay.addWidget(self.header)
        self.tabs = Segmented(TABS[:3], "store")
        self.tabs.changed.connect(self.go)
        lay.addWidget(row(self.tabs))
        self.stack = FitStack()
        self.pages = {}
        for key, build in (("store", self.build_store), ("mine", self.build_mine), ("orders", self.build_orders),
                           ("seller", self.build_seller)):
            w = QWidget()
            wl = QVBoxLayout(w)
            wl.setContentsMargins(0, 0, 0, 0)
            wl.setSpacing(14)
            build(wl)
            self.pages[key] = w
            self.stack.addWidget(w)
        lay.addWidget(self.stack)
        lay.addStretch(1)
        self.go("store")

    # ---- điều hướng ----
    def go(self, tab):
        if tab == "seller" and not self.store_state.get("seller"):
            tab = "store"
        self.tab = tab
        self.tabs.set_current(tab)
        self.stack.setCurrentWidget(self.pages[tab])
        self.btn_external.setVisible(tab == "mine")
        self.btn_buy_more.setVisible(tab == "mine")
        self.btn_import.setVisible(tab == "seller")
        self.btn_product.setVisible(tab == "seller")
        self.btn_seller.setVisible(tab == "store" and not self.store_state.get("seller"))
        self.load_tab()

    def on_show(self):
        super().on_show()
        self.load_state()

    def load_tab(self):
        if not self.visible_now:
            return
        {"store": self.load_catalog, "mine": self.load_mine, "orders": self.load_orders,
         "seller": self.load_seller}[self.tab]()

    def _get(self, key, path, done, quiet=False):
        if key in self._loading:
            return
        self._loading.add(key)

        def ok(res):
            self._loading.discard(key)
            done(res)

        def fail(error):
            self._loading.discard(key)
            if not quiet:
                self.toast(error, True)
        from ..api import run_async
        run_async(lambda: self.api.get(path), ok, fail)

    def load_state(self):
        def ok(state):
            self.store_state = state
            seller = bool(state.get("seller"))
            self.tabs.set_options(TABS if seller else TABS[:3], self.tab if (seller or self.tab != "seller") else "store")
            self.render_config()
            self.go(self.tab)
        self._get("state", "/api/proxy-store", ok)

    # =================================================================================================================
    # Cửa hàng
    def build_store(self, lay):
        self.banner = Banner()
        self.banner_btn = button("Xem proxy của tôi", icon="globe", slot=lambda: self.go("mine"))
        self.banner.side.addStretch(1)
        self.banner.side.addWidget(self.banner_btn)
        lay.addWidget(self.banner)

        self.config_box, cl = section("Kết nối máy chủ bán hàng",
                                      subtitle="Nhập địa chỉ HTTPS của cửa hàng do chủ cửa hàng cung cấp.")
        self.store_url = QLineEdit()
        self.store_url.setPlaceholderText("https://proxy.ten-mien-cua-ban.vn")
        cl.addWidget(row(self.store_url, button("Lưu & kết nối", primary=True, icon="link", slot=self.save_url),
                         stretch_end=False))
        self.config_note = note("Chưa cấu hình cửa hàng: chưa có sản phẩm để mua. «Proxy của tôi» vẫn dùng được với proxy ngoài.",
                                "warn", "alert")
        cl.addWidget(self.config_note)
        lay.addWidget(self.config_box)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm quốc gia, gói…")
        self.search.addAction(icons.icon("search", colors()["muted"]), QLineEdit.LeadingPosition)
        self.search.setMinimumWidth(180)
        self.search.textChanged.connect(lambda _t: self.render_store())
        self.f_country, self.f_protocol, self.f_kind, self.f_days, self.f_stock = (QComboBox() for _ in range(5))
        for combo in (self.f_country, self.f_protocol, self.f_kind, self.f_days):
            combo.currentIndexChanged.connect(lambda _i: self.render_store())
        self.f_stock.addItem("Còn hàng", "in")
        self.f_stock.addItem("Tất cả tình trạng", "all")
        self.f_stock.currentIndexChanged.connect(lambda _i: self.render_store())
        self.filters = QWidget()
        fl = QHBoxLayout(self.filters)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(8)
        fl.addWidget(self.search, 2)
        for combo in (self.f_country, self.f_protocol, self.f_kind, self.f_days, self.f_stock):
            combo.setMinimumWidth(110)
            fl.addWidget(combo, 1)
        lay.addWidget(self.filters)
        self.count_label = label("", "muted", wrap=False)
        lay.addWidget(self.count_label)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        lay.addWidget(self.grid_host)
        self.store_empty = note("Không có sản phẩm phù hợp bộ lọc.", "muted", "search")
        lay.addWidget(self.store_empty)
        self._cols = 0

    def render_config(self):
        st = self.store_state
        self.sandbox_chip.setVisible(bool(st.get("configured")) and self.sandbox)
        self.config_box.setVisible(not st.get("configured"))
        if st.get("url") and not self.store_url.text():
            self.store_url.setText(st["url"])
        self.filters.setVisible(bool(st.get("configured")))

    def save_url(self):
        self.post("/api/proxy-store/config", {"url": self.store_url.text().strip()},
                  lambda res: (self.store_state.update(res), self.render_config(), self.load_catalog()), "Đã lưu địa chỉ cửa hàng",
                  refresh=False)

    def load_catalog(self):
        if not self.store_state.get("configured"):
            self.products = []
            self.render_store()
            return

        def ok(res):
            self.products = res.get("products") or []
            self.sandbox = bool(res.get("sandbox"))
            self.live_payments = bool(res.get("live_payments"))
            self.payment_methods = list(res.get("payment_methods") or [])
            self.render_config()
            self._fill_filters()
            self.render_store()
        self._get("catalog", "/api/proxy-store/catalog", ok)

    def _fill_filters(self):
        def refill(combo, all_text, values):
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(all_text, "")
            for v, t in values:
                combo.addItem(t, v)
            combo.setCurrentIndex(max(0, combo.findData(current)))
            combo.blockSignals(False)
        ps = self.products
        refill(self.f_country, "Tất cả quốc gia", sorted({(p["country"], p["country_name"]) for p in ps}, key=lambda x: x[1]))
        refill(self.f_protocol, "Mọi giao thức", sorted({(p["protocol"], p["protocol"].upper()) for p in ps}))
        refill(self.f_kind, "Mọi loại", sorted({(p["kind"], p["kind_name"]) for p in ps}))
        refill(self.f_days, "Mọi thời hạn", sorted({(p["duration_days"], f"{p['duration_days']} ngày") for p in ps}))

    def _shown_products(self):
        q = self.search.text().strip().lower()
        out = []
        for p in self.products:
            if q and q not in f"{p['name']} {p['country_name']} {p['country']} {p['sku']}".lower():
                continue
            if self.f_country.currentData() and p["country"] != self.f_country.currentData():
                continue
            if self.f_protocol.currentData() and p["protocol"] != self.f_protocol.currentData():
                continue
            if self.f_kind.currentData() and p["kind"] != self.f_kind.currentData():
                continue
            if self.f_days.currentData() and p["duration_days"] != self.f_days.currentData():
                continue
            if self.f_stock.currentData() == "in" and not p.get("stock"):
                continue
            out.append(p)
        return out

    def _columns(self):
        w = self.stack.width() or self.width()
        return 3 if w >= 1100 else 2 if w >= 680 else 1

    def render_store(self):
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        configured = self.store_state.get("configured")
        shown = self._shown_products() if configured else []
        self._cols = cols = self._columns()
        for i, p in enumerate(shown):
            self.grid.addWidget(self.product_card(p), i // cols, i % cols)
        for c in range(3):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        self.grid_host.setVisible(bool(shown))
        self.store_empty.setVisible(bool(configured) and not shown)
        self.count_label.setVisible(bool(configured))
        self.count_label.setText(f"{len(shown)} gói proxy · giá và tồn kho từ máy chủ bán hàng")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.products and self._columns() != self._cols:
            self.render_store()

    def product_card(self, p):
        frame, lay = section()
        frame.setObjectName("productCard")
        featured = p.get("featured")
        themed(frame, lambda c: frame.setStyleSheet(
            f"QFrame#productCard {{ background: {c['panel']}; border: 1px solid "
            f"{c['accent'] if featured else c['border']}; border-radius: 14px; }}"))
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(Flag(p["country"]))
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label(p["country_name"], "h3", wrap=False))
        col.addWidget(label(f"{p['kind_name']} · {p['protocol'].upper()}", "muted", wrap=False))
        top.addLayout(col, 1)
        stock = int(p.get("stock") or 0)
        top.addWidget(Pill(f"Còn {stock} gói" if stock else "Hết hàng", "ok" if stock > 5 else "warn" if stock else "danger"),
                      0, Qt.AlignTop)
        lay.addLayout(top)
        if featured:
            lay.addWidget(Pill("★ GÓI NỔI BẬT", "accent"))
        lay.addWidget(label(p["name"], "fieldLabel"))
        price = QHBoxLayout()
        price.setSpacing(4)
        value = label(money(p["price_vnd"]), "statValue", wrap=False)
        price.addWidget(value)
        price.addWidget(label(f"/ {p['duration_days']} ngày", "muted", wrap=False), 0, Qt.AlignBottom)
        price.addStretch(1)
        lay.addLayout(price)
        features = [f"Giao thức {p['protocol'].upper()}", f"Thời hạn {p['duration_days']} ngày",
                    "Áp dụng 1 chạm cho Muse"] + [l.strip("•- ") for l in (p.get("description") or "").splitlines() if l.strip()]
        for f in features[:6]:
            line = QHBoxLayout()
            line.setSpacing(6)
            ic = QLabel()
            ic.setFixedSize(14, 14)
            themed(ic, lambda c, ic=ic: ic.setPixmap(icons.pixmap("check", c["success"], 14)))
            line.addWidget(ic)
            line.addWidget(label(f, "small"), 1)
            lay.addLayout(line)
        lay.addStretch(1)
        buy = button("Mua proxy", primary=True, icon="cart", slot=lambda: self.buy(p))
        buy.setEnabled(stock > 0)
        buy.setMinimumHeight(38)
        lay.addWidget(buy)
        return frame

    def buy(self, product, renew=None):
        dialog = CheckoutDialog(self, product, renew)
        dialog.exec()
        self.load_catalog()
        self.orders_dirty = True

    # =================================================================================================================
    # Proxy của tôi
    def build_mine(self, lay):
        self.m_total = StatCard("globe", "Tổng proxy", "0")
        self.m_active = StatCard("zap", "Đang sử dụng", "0")
        self.m_free = StatCard("check", "Khả dụng", "0")
        self.m_expiring = StatCard("clock", "Sắp hết hạn", "0")
        lay.addWidget(stat_row(self.m_total, self.m_active, self.m_free, self.m_expiring))

        self.active_bar = QFrame()
        self.active_bar.setObjectName("note")
        self.active_bar.setProperty("kind", "ok")
        al = QHBoxLayout(self.active_bar)
        al.setContentsMargins(14, 10, 14, 10)
        self.active_icon = QLabel()
        self.active_icon.setFixedSize(18, 18)
        al.addWidget(self.active_icon)
        self.active_text = label("", None)
        self.active_text.setTextFormat(Qt.RichText)
        al.addWidget(self.active_text, 1)
        self.btn_system = button("Ngắt / dùng hệ thống", slot=self.use_system)
        al.addWidget(self.btn_system)
        lay.addWidget(self.active_bar)

        main, ml = section("Danh sách proxy", subtitle="Proxy mua tại cửa hàng và proxy ngoài bạn tự thêm.")
        self.m_table = table(["GÓI / VÙNG", "GIAO THỨC", "ENDPOINT", "TRẠNG THÁI", "CÒN LẠI", "THAO TÁC"], stretch_col=2)
        self.m_table.setAlternatingRowColors(False)
        self.m_table.setShowGrid(False)
        self.m_table.verticalHeader().setDefaultSectionSize(52)
        self.m_table.setMinimumHeight(260)
        self.m_table.itemSelectionChanged.connect(self._pick_proxy)
        ml.addWidget(self.m_table)
        self.m_empty = note("Chưa có proxy. Mua tại tab Cửa hàng hoặc bấm «Thêm proxy ngoài».", "accent", "globe")
        ml.addWidget(self.m_empty)

        side = QWidget()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(14)
        detail, dl = section("Chi tiết cấu hình")
        self.d_name = label("Chọn một proxy trong danh sách", "h3")
        dl.addWidget(self.d_name)
        self.d_endpoint = kv_row("Endpoint")
        self.d_protocol = kv_row("Giao thức")
        self.d_user = kv_row("Tên đăng nhập")
        self.d_pass = kv_row("Mật khẩu")
        self.d_expires = kv_row("Hết hạn")
        self.d_check = kv_row("Kiểm tra gần nhất")
        for w in (self.d_endpoint, self.d_protocol, self.d_user, self.d_pass, self.d_expires, self.d_check):
            w.value.setWordWrap(False)
            dl.addWidget(w)
        self.d_test = button("Kiểm tra kết nối", icon="refresh", slot=lambda: self.check_proxy(self.selected_proxy))
        self.d_renew = button("Gia hạn", icon="clock", slot=lambda: self.renew(self.selected_proxy))
        dl.addWidget(row(self.d_test, self.d_renew))
        dl.addWidget(note("Đổi proxy áp dụng khi mở lại app; không đổi giữa chừng khi Muse đang chạy.", "warn", "alert"))
        self.d_apply = button("Áp dụng cho Muse", primary=True, icon="check", slot=lambda: self.apply(self.selected_proxy))
        self.d_apply.setMinimumHeight(38)
        dl.addWidget(self.d_apply)
        self.d_delete = button("Xóa proxy", danger=True, icon="trash", slot=lambda: self.delete_proxy(self.selected_proxy))
        dl.addWidget(self.d_delete)
        sl.addWidget(detail)
        info, il = section("Thông tin sử dụng")
        il.addWidget(label("• Một proxy dùng chung cho mọi tài khoản Muse của app.\n"
                           "• Mật khẩu proxy lưu trong kho khóa của máy, không hiện lại, không ghi log.\n"
                           "• Kiểm tra kết nối gửi một yêu cầu nhỏ tới điểm kiểm tra qua proxy.\n"
                           "• SOCKS chưa kiểm tra được trong app; HTTP có mật khẩu đi qua cầu nối cục bộ.", "small"))
        sl.addWidget(info)
        sl.addStretch(1)
        lay.addWidget(Responsive(main, side, 330))

    def load_mine(self):
        self._get("mine", "/api/proxies", self.render_mine)
        if self.store_state.get("logged_in") or self.store_state.get("configured") and self.store_state.get("has_license"):
            # đồng bộ proxy đã mua (âm thầm; lỗi mạng không làm phiền)
            from ..api import run_async
            if "sync" not in self._loading:
                self._loading.add("sync")
                run_async(lambda: self.api.post("/api/proxy-store/sync", {}),
                          lambda _r: (self._loading.discard("sync"), self._get("mine2", "/api/proxies", self.render_mine, True)),
                          lambda _e: self._loading.discard("sync"))

    def render_mine(self, data):
        self.mine = data
        items = data.get("items") or []
        count = lambda s: sum(1 for i in items if i["status"] == s)
        self.m_total.set(str(len(items)))
        self.m_active.set(str(count("active") + count("pending")))
        self.m_free.set(str(count("available") + count("expiring")))
        self.m_expiring.set(str(count("expiring") + count("expired")), f"{count('expired')} đã hết hạn" if count("expired") else "")
        selected = next((i for i in items if i["selected"]), None)
        c = colors()
        if selected:
            pending = selected["status"] == "pending"
            self.active_bar.setProperty("kind", "warn" if pending else "ok")
            self.active_icon.setPixmap(icons.pixmap("alert" if pending else "zap", c["warn" if pending else "success"], 18))
            self.active_text.setText(f"<b>{'Đã chọn, chờ mở lại app' if pending else 'Đang dùng cho Muse'}:</b> "
                                     f"{selected['name']} · {selected['endpoint']}")
            self.btn_system.setVisible(True)
        else:
            self.active_bar.setProperty("kind", "info")
            self.active_icon.setPixmap(icons.pixmap("globe", c["info"], 18))
            pending = data.get("pending")
            self.active_text.setText("<b>Muse đang dùng kết nối hệ thống</b>" +
                                     (" · đã đổi cấu hình, mở lại app để áp dụng" if pending else " (không qua proxy)."))
            self.btn_system.setVisible(False)
        self.active_bar.style().unpolish(self.active_bar)
        self.active_bar.style().polish(self.active_bar)

        rows = []
        for i in items:
            text, kind = PROXY_STATUS.get(i["status"], (i["status"], "muted"))
            chk = i.get("check") or {}
            if chk.get("state") == "checking":
                text += " · đang kiểm tra"
            store_item = i["source"] == "store"
            acts = cell(small_button("Kiểm tra", lambda _c=False, x=i: self.check_proxy(x), enabled=chk.get("state") != "checking"),
                        small_button("Áp dụng", lambda _c=False, x=i: self.apply(x), primary=True,
                                     enabled=i["status"] not in ("active", "pending", "expired")),
                        small_button("Gia hạn", lambda _c=False, x=i: self.renew(x), enabled=store_item,
                                     tip="" if store_item else "Chỉ gia hạn được proxy mua tại cửa hàng"))
            name = QWidget()
            nl = QHBoxLayout(name)
            nl.setContentsMargins(8, 0, 8, 0)
            nl.addWidget(Flag(i.get("country") or ("··" if not store_item else "??"), 26))
            nl.setSpacing(8)
            text_w = label(f"<b>{escape(i['name'])}</b><br><span style='font-size:11px'>{escape(i['source_name'])}</span>",
                           None, wrap=False)
            text_w.setTextFormat(Qt.RichText)
            nl.addWidget(text_w, 1)
            rows.append([name, i["scheme"], i["endpoint"], cell(Pill(text, kind)), left(i.get("expires")), acts])
        fill(self.m_table, rows)
        fit(self.m_table, 54)
        self.m_table.setVisible(bool(items))
        self.m_empty.setVisible(not items)
        keep = (self.selected_proxy or {}).get("id")
        pick = next((n for n, i in enumerate(items) if i["id"] == keep), None)
        if pick is None and items:
            pick = next((n for n, i in enumerate(items) if i["selected"]), 0)
        if pick is not None:
            self.m_table.selectRow(pick)
        self._pick_proxy()

    def _pick_proxy(self):
        items = self.mine.get("items") or []
        r = self.m_table.currentRow()
        item = self.selected_proxy = items[r] if 0 <= r < len(items) else None
        for w in (self.d_test, self.d_renew, self.d_apply, self.d_delete):
            w.setEnabled(bool(item))
        if not item:
            self.d_name.setText("Chọn một proxy trong danh sách")
            for w in (self.d_endpoint, self.d_protocol, self.d_user, self.d_pass, self.d_expires, self.d_check):
                w.value.setText("—")
            return
        self.d_name.setText(item["name"])
        self.d_endpoint.value.setText(item["endpoint"])
        self.d_protocol.value.setText(item["scheme"])
        self.d_user.value.setText(item["username"] or "Không dùng")
        self.d_pass.value.setText("••••••••" if item["auth"] else "Không dùng")
        self.d_expires.value.setText(day(item.get("expires")) if item.get("expires") else "Không giới hạn")
        chk = item.get("check") or {}
        state = chk.get("state")
        self.d_check.value.setText("Đang kiểm tra…" if state == "checking" else
                                   f"OK · {chk.get('ms')} ms" if state == "ok" else
                                   (chk.get("error") or "Lỗi")[:40] if state in ("fail", "error") else
                                   (chk.get("error") or "Chưa kiểm tra")[:40])
        self.d_check.value.setToolTip(chk.get("error") or "")
        self.d_renew.setEnabled(item["source"] == "store")
        self.d_apply.setEnabled(item["status"] not in ("active", "pending", "expired"))
        self.d_delete.setEnabled(not item["selected"])

    def add_external(self):
        d = AddProxyDialog(self)
        if d.exec():
            self.post("/api/proxies/save", {"name": d.name.text(), "proxy": d.proxy.text()},
                      lambda _r: self.load_mine(), "Đã thêm proxy", refresh=False)

    def check_proxy(self, item):
        if item:
            self.post("/api/proxies/check", {"id": item["id"]}, lambda _r: (self.load_mine(), QTimer.singleShot(4000, self.load_mine)),
                      "Đang kiểm tra kết nối…", refresh=False)

    def apply(self, item):
        if not item:
            return
        if not confirm(self, f"Dùng «{item['name']}» cho mọi tài khoản Muse?\nThay đổi có hiệu lực khi mở lại app."):
            return
        self.post("/api/proxies/apply", {"id": item["id"]}, lambda _r: self.load_mine(),
                  lambda r: "Đã chọn proxy. Mở lại app để áp dụng." + (" (Muse đang chạy: đợi xong rồi mở lại.)" if r.get("busy") else ""),
                  refresh=False)

    def use_system(self):
        if confirm(self, "Bỏ proxy, dùng kết nối hệ thống cho Muse?\nThay đổi có hiệu lực khi mở lại app."):
            self.post("/api/proxies/system", {}, lambda _r: self.load_mine(), "Đã chọn kết nối hệ thống. Mở lại app để áp dụng.",
                      refresh=False)

    def delete_proxy(self, item):
        if item and confirm(self, f"Xóa «{item['name']}» khỏi danh sách?"):
            self.post("/api/proxies/delete", {"id": item["id"]}, lambda _r: self.load_mine(), "Đã xóa proxy", refresh=False)

    def renew(self, item):
        if not item or item.get("source") != "store" or not item.get("entitlement"):
            return
        product = next((p for p in self.products if p["sku"] == item.get("plan")), None)
        self.buy(product or {"sku": item.get("plan"), "country": item.get("country"), "country_name": item["name"]},
                 renew={"entitlement": item["entitlement"], "name": item["name"], "country": item.get("country"),
                        "price_vnd": (product or {}).get("price_vnd")})

    # =================================================================================================================
    # Đơn hàng
    def build_orders(self, lay):
        self.o_total = StatCard("receipt", "Đơn hàng", "0")
        self.o_done = StatCard("check", "Đã bàn giao", "0")
        self.o_wait = StatCard("clock", "Chờ thanh toán", "0")
        self.o_cancel = StatCard("x", "Đã hủy", "0")
        lay.addWidget(stat_row(self.o_total, self.o_done, self.o_wait, self.o_cancel))
        self.o_filter = Segmented(ORDER_FILTERS, "all")
        self.o_filter.changed.connect(lambda _k: self.render_orders())
        self.o_search = QLineEdit()
        self.o_search.setPlaceholderText("Tìm mã đơn, sản phẩm…")
        self.o_search.addAction(icons.icon("search", colors()["muted"]), QLineEdit.LeadingPosition)
        self.o_search.setFixedWidth(220)
        self.o_search.textChanged.connect(lambda _t: self.render_orders())
        lay.addWidget(row(self.o_filter, None, self.o_search, stretch_end=False))

        main, ml = section("Lịch sử đơn hàng")
        self.o_table = table(["MÃ ĐƠN", "SẢN PHẨM", "TỔNG TIỀN", "NGÀY", "TRẠNG THÁI", "THAO TÁC"], stretch_col=1)
        self.o_table.setAlternatingRowColors(False)
        self.o_table.setShowGrid(False)
        self.o_table.verticalHeader().setDefaultSectionSize(50)
        self.o_table.setMinimumHeight(280)
        self.o_table.itemSelectionChanged.connect(self._pick_order)
        ml.addWidget(self.o_table)
        self.o_empty = note("Chưa có đơn hàng.", "muted", "receipt")
        ml.addWidget(self.o_empty)

        side = QWidget()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(14)
        tl, tll = section("Tiến trình đơn")
        self.o_title = label("Chọn một đơn", "h3")
        tll.addWidget(self.o_title)
        self.timeline = Timeline()
        tll.addWidget(self.timeline)
        sl.addWidget(tl)
        sup, supl = section("Hỗ trợ đơn hàng")
        supl.addWidget(label("Đơn đã thanh toán nhưng chưa nhận proxy, hoặc cần hoàn tiền: gửi mã đơn cho chủ cửa hàng. "
                             "App không tự đánh dấu đã trả tiền; trạng thái chỉ đổi khi máy chủ nhận xác nhận từ cổng thanh toán.",
                             "small"))
        self.o_copy = button("Sao chép mã đơn", icon="copy", slot=self.copy_order)
        supl.addWidget(self.o_copy)
        sl.addWidget(sup)
        sl.addStretch(1)
        lay.addWidget(Responsive(main, side, 320))

    def load_orders(self):
        if not self.store_state.get("configured"):
            self.orders = []
            self.render_orders()
            return

        def ok(res):
            self.orders = res.get("orders") or []
            self.orders_dirty = False
            self.render_orders()
        self._get("orders", "/api/proxy-store/orders", ok)

    def render_orders(self):
        orders = self.orders
        by = lambda *s: sum(1 for o in orders if o["status"] in s)
        self.o_total.set(str(len(orders)))
        self.o_done.set(str(by("DELIVERED")))
        self.o_wait.set(str(by("CREATED", "PAYMENT_PENDING")))
        self.o_cancel.set(str(by("CANCELLED", "EXPIRED", "REFUNDED")))
        f = self.o_filter.current()
        q = self.o_search.text().strip().lower()
        shown = [o for o in orders if (f == "all" or o["status"] in FILTER_STATUSES.get(f, ()))
                 and (not q or q in (o["id"] + " " + " ".join(i["name"] for i in o.get("items") or [])).lower())]
        self.shown_orders = shown
        rows = []
        for o in shown:
            items = o.get("items") or []
            product = ", ".join(f"{i['name']} ×{i['quantity']}" for i in items) + (" (gia hạn)" if o.get("renew_of") else "")
            acts = []
            if o["status"] in ("CREATED", "PAYMENT_PENDING"):
                acts.append(small_button("Thanh toán", lambda _c=False, x=o: self.resume(x), primary=True))
                acts.append(small_button("Hủy", lambda _c=False, x=o: self.cancel(x)))
            else:
                acts.append(small_button("Chi tiết", lambda _c=False, n=len(rows): self.o_table.selectRow(n)))
            rows.append([o["id"], product, money(o["total_vnd"]), day(o["created"]), cell(status_pill(o["status"])), cell(*acts)])
        fill(self.o_table, rows)
        fit(self.o_table, 50)
        self.o_table.setVisible(bool(shown))
        self.o_empty.setVisible(not shown)
        self.o_empty.text.setText("Chưa kết nối cửa hàng." if not self.store_state.get("configured") else
                                  "Chưa có đơn hàng." if not orders else "Không có đơn phù hợp bộ lọc.")
        keep = (self.selected_order or {}).get("id")
        pick = next((n for n, o in enumerate(shown) if o["id"] == keep), 0 if shown else None)
        if pick is not None:
            self.o_table.selectRow(pick)
        self._pick_order()

    def _pick_order(self):
        shown = getattr(self, "shown_orders", [])
        r = self.o_table.currentRow()
        o = self.selected_order = shown[r] if 0 <= r < len(shown) else None
        self.o_copy.setEnabled(bool(o))
        self.o_title.setText(f"{o['id']} · {STATUS.get(o['status'], (o['status'],))[0]}" if o else "Chọn một đơn")
        self.timeline.set_events((o or {}).get("events") or [])

    def resume(self, order):
        product = next((p for p in self.products if p["sku"] == (order.get("items") or [{}])[0].get("sku")), {})
        d = CheckoutDialog(self, product or {"sku": "", "price_vnd": order["total_vnd"]})
        d.terms.setChecked(True)
        d.idem = None
        d.show_order({"order": order})
        if order["status"] == "CREATED":
            self.post("/api/proxy-store/pay", {"id": order["id"]}, d.show_order, refresh=False)
        d.exec()
        self.load_orders()

    def cancel(self, order):
        if confirm(self, f"Hủy đơn {order['id']}?"):
            self.post("/api/proxy-store/cancel", {"id": order["id"]}, lambda _r: self.load_orders(), "Đã hủy đơn", refresh=False)

    def copy_order(self):
        if self.selected_order:
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(self.selected_order["id"])
            self.toast("Đã sao chép mã đơn")

    # =================================================================================================================
    # Quản trị bán hàng (chỉ hiện khi máy chủ cấp phiên seller)
    def build_seller(self, lay):
        self.s_revenue = StatCard("chart", "Doanh thu", "0 ₫", "Chỉ tính đơn đã xác nhận thanh toán")
        self.s_orders = StatCard("receipt", "Đơn hàng", "0")
        self.s_stock = StatCard("server", "Proxy trong kho", "0")
        self.s_pending = StatCard("alert", "Chờ xử lý", "0")
        lay.addWidget(stat_row(self.s_revenue, self.s_orders, self.s_stock, self.s_pending))
        self.s_sandbox = note("Môi trường minh họa (SANDBOX): doanh thu là số liệu giả lập, không phải tiền thật. "
                              "Bán thật cần kết nối cổng thanh toán chính thức trên máy chủ.", "warn", "alert")
        lay.addWidget(self.s_sandbox)
        main, ml = section("Danh mục sản phẩm", button("Đăng xuất quản trị", slot=self.seller_logout))
        self.s_table = table(["SKU", "SẢN PHẨM", "KHU VỰC", "GIÁ", "TỒN KHO", "HIỂN THỊ", "THAO TÁC"], stretch_col=1)
        self.s_table.setAlternatingRowColors(False)
        self.s_table.setShowGrid(False)
        self.s_table.verticalHeader().setDefaultSectionSize(48)
        self.s_table.setMinimumHeight(240)
        ml.addWidget(self.s_table)
        follow, fl = section("Đơn hàng cần theo dõi")
        self.s_follow = table(["MÃ ĐƠN", "KHÁCH", "TỔNG", "TRẠNG THÁI", "THAO TÁC"], stretch_col=1)
        self.s_follow.setAlternatingRowColors(False)
        self.s_follow.setShowGrid(False)
        self.s_follow.verticalHeader().setDefaultSectionSize(46)
        self.s_follow.setMinimumHeight(180)
        fl.addWidget(self.s_follow)
        self.s_follow_empty = note("Không có đơn cần xử lý.", "ok", "check")
        fl.addWidget(self.s_follow_empty)
        ml.addWidget(follow)

        side = QWidget()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(14)
        region, rl = section("Kho theo khu vực")
        self.bars = Bars()
        rl.addWidget(self.bars)
        sl.addWidget(region)
        sec, scl = section("Bảo mật bán hàng")
        scl.addWidget(label("• Quyền quản trị do máy chủ kiểm (token chủ cửa hàng), không theo vai trò trên máy.\n"
                            "• Mật khẩu proxy trong kho được mã hóa; danh sách / báo cáo không chứa mật khẩu.\n"
                            "• Mọi thao tác ghi nhật ký kiểm toán trên máy chủ.", "small"))
        sl.addWidget(sec)
        sl.addStretch(1)
        lay.addWidget(Responsive(main, side, 320))

    def seller_login(self):
        token, ok = QInputDialog.getText(self, "Quản trị bán hàng", "Token quản trị của chủ cửa hàng:", QLineEdit.Password)
        if ok and token.strip():
            self.post("/api/proxy-store/seller-login", {"admin_token": token.strip()},
                      lambda res: (self.store_state.update(res), self.load_state(), QTimer.singleShot(300, lambda: self.go("seller"))),
                      "Đã đăng nhập quản trị", refresh=False)

    def seller_logout(self):
        self.post("/api/proxy-store/seller-logout", {}, lambda res: (self.store_state.update(res), self.load_state()),
                  "Đã đăng xuất quản trị", refresh=False)

    def load_seller(self):
        def ok(res):
            self.report = res.get("report") or {}
            self.render_seller()
        self._get("report", "/api/proxy-store/admin/report", ok)

        def ok_orders(res):
            self.admin_orders = res.get("orders") or []
            self.render_follow()
        self._get("admin_orders", "/api/proxy-store/admin/orders", ok_orders)

    def render_seller(self):
        r = self.report
        self.s_revenue.set(money(r.get("revenue_vnd") or 0))
        self.s_orders.set(str(r.get("orders") or 0))
        stock = r.get("stock") or {}
        self.s_stock.set(str(stock.get("available", 0)), f"{stock.get('reserved', 0)} đang giữ · {stock.get('allocated', 0)} đã bán")
        self.s_pending.set(str(r.get("pending") or 0))
        self.s_sandbox.setVisible(bool(r.get("sandbox", True)))
        rows = []
        for p in r.get("products") or []:
            acts = cell(small_button("Sửa", lambda _c=False, x=p: self.edit_product(x)),
                        small_button("Nhập kho", lambda _c=False, x=p: self.import_stock(x["sku"])))
            rows.append([p["sku"], p["name"], f"{p['country_name']} ({p['country']})", money(p["price_vnd"]),
                         str(p.get("stock") or 0), cell(Pill("Hiện" if p["visible"] else "Ẩn", "ok" if p["visible"] else "muted")),
                         acts])
        fill(self.s_table, rows)
        fit(self.s_table, 48)
        self.bars.set_rows([(f"{x['country_name']}", int(x["available"] or 0)) for x in r.get("regions") or []])

    def render_follow(self):
        watch = [o for o in self.admin_orders if o["status"] in ATTENTION + ("PAYMENT_PENDING", "PAID", "FULFILLING")]
        rows = []
        for o in watch[:50]:
            acts = []
            if o["status"] == "FULFILLMENT_FAILED":
                acts.append(small_button("Bàn giao lại", lambda _c=False, x=o: self.admin_retry(x), primary=True))
            if o["status"] in ("PAYMENT_REVIEW", "FULFILLMENT_FAILED", "PAID"):
                acts.append(small_button("Hoàn tiền", lambda _c=False, x=o: self.admin_refund(x)))
            rows.append([o["id"], str(o.get("customer") or "")[:24], money(o["total_vnd"]), cell(status_pill(o["status"])),
                         cell(*acts) if acts else "—"])
        fill(self.s_follow, rows)
        fit(self.s_follow, 46)
        self.s_follow.setVisible(bool(rows))
        self.s_follow_empty.setVisible(not rows)

    def edit_product(self, product):
        d = ProductDialog(self, product)
        if d.exec():
            self.post("/api/proxy-store/admin/product", d.data(), lambda _r: self.load_seller(), "Đã lưu sản phẩm", refresh=False)

    def import_stock(self, sku=None):
        products = self.report.get("products") or []
        if not products:
            self.toast("Thêm sản phẩm trước khi nhập kho.", True)
            return
        d = ImportDialog(self, products, sku if isinstance(sku, str) else None)
        if d.exec():
            self.post("/api/proxy-store/admin/import", {"sku": d.sku.currentData(), "lines": d.lines.toPlainText()},
                      lambda _r: self.load_seller(),
                      lambda r: f"Nhập {r.get('added', 0)} proxy · trùng {r.get('duplicates', 0)} · lỗi {len(r.get('errors') or [])}",
                      refresh=False)

    def admin_retry(self, order):
        self.post("/api/proxy-store/admin/retry", {"id": order["id"]}, lambda _r: self.load_seller(), "Đã bàn giao lại", refresh=False)

    def admin_refund(self, order):
        reason, ok = QInputDialog.getText(self, "Hoàn tiền", f"Lý do hoàn tiền đơn {order['id']}:")
        if ok and reason.strip():
            self.post("/api/proxy-store/admin/refund", {"id": order["id"], "reason": reason.strip()}, lambda _r: self.load_seller(),
                      "Đã ghi nhận yêu cầu hoàn tiền (chờ cổng thanh toán xác nhận)", refresh=False)
