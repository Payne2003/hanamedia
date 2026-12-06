"""Hộp thoại Hỗ trợ (giống #supportPanel của bản web): câu hỏi thường gặp / trợ lý AI qua POST /api/support/chat, Zalo hỗ trợ.

Mỗi câu hỏi chỉ gửi khi người dùng bấm Gửi; không tự gửi lại khi lỗi. Không gửi mật khẩu, khóa API hay OTP.
"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLineEdit, QScrollArea, QToolButton, QVBoxLayout, QWidget

from runner.paths import DISPLAY_NAME
from . import icons
from .api import run_async
from .widgets import Pill, button, colors, label, note

QUICK = ("Video đang chạy báo lỗi thì làm gì?", "Cách thêm tài khoản Muse?", "Kích hoạt bản quyền thế nào?")


class SupportDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.history = []
        self.busy = False
        self.setWindowTitle(f"Hỗ trợ {DISPLAY_NAME}")
        self.setModal(True)
        self.resize(520, 640)
        self.setObjectName("supportDialog")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(3)
        col.addWidget(label("SUPPORT CENTER", "eyebrow", wrap=False))
        col.addWidget(label(f"Hỗ trợ {DISPLAY_NAME}", "pageTitle", wrap=False))
        self.quota = label("", "pageSub")
        col.addWidget(self.quota)
        head.addLayout(col, 1)
        close = QToolButton()
        close.setObjectName("viewToggle")
        close.setIcon(icons.icon("x", colors()["text"]))
        close.clicked.connect(self.reject)
        head.addWidget(close, 0, Qt.AlignTop)
        lay.addLayout(head)
        self.online = Pill("", "ok")
        lay.addWidget(self.online)
        self.msgs = QWidget()
        self.msgs_lay = QVBoxLayout(self.msgs)
        self.msgs_lay.setContentsMargins(0, 0, 4, 0)
        self.msgs_lay.setSpacing(10)
        self.msgs_lay.addStretch(1)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setWidget(self.msgs)
        lay.addWidget(self.area, 1)
        self.quick = QWidget()
        ql = QHBoxLayout(self.quick)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.setSpacing(6)
        for q in QUICK:
            b = button(q, slot=lambda _=False, q=q: self.send(q))
            b.setObjectName("chip")
            ql.addWidget(b)
        ql.addStretch(1)
        lay.addWidget(self.quick)
        lay.addWidget(note("Bạn có thể chuyển sang Zalo khi cần hỗ trợ trực tiếp. Không gửi mật khẩu, khóa API hay mã OTP.", "accent", "help"))
        self.input = QLineEdit()
        self.input.setPlaceholderText("Nhập câu hỏi…")
        self.input.setMaxLength(1000)
        self.input.returnPressed.connect(lambda: self.send(self.input.text()))
        self.send_btn = button("Gửi", primary=True, icon="send", slot=lambda: self.send(self.input.text()))
        r = QHBoxLayout()
        r.addWidget(self.input, 1)
        r.addWidget(self.send_btn)
        lay.addLayout(r)
        line = QFrame()
        line.setObjectName("sideFoot")
        line.setFixedHeight(1)
        lay.addWidget(line)
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(button("Sao chép nhật ký", icon="copy", slot=self.copy_logs))
        foot.addWidget(button("Hỗ trợ trực tiếp", primary=True, icon="message", slot=self.zalo))
        lay.addLayout(foot)
        self._quota(((window.state or {}).get("content") or {}).get("support"))
        self.add("bot", f"Xin chào! Mình là trợ lý {DISPLAY_NAME}. Bạn đang gặp khó khăn ở bước tạo video, tài khoản Muse hay cài đặt?")
        QTimer.singleShot(50, self.input.setFocus)

    def _quota(self, info):
        ai = bool((info or {}).get("ai"))
        self.online.set(f"● Trợ lý AI · còn {info.get('remaining')} lượt hôm nay" if ai else "● Câu hỏi thường gặp & Zalo",
                        "ok" if ai else "accent")
        if not info:
            self.quota.setText("Câu hỏi thường gặp · Zalo hỗ trợ")
            return
        self.quota.setText(f"FAQ & trợ lý AI · {info.get('limit')} lượt mỗi ngày" if ai else "Câu hỏi thường gặp · Zalo hỗ trợ")

    def add(self, who, text, tag=""):
        bubble = QFrame()
        bubble.setObjectName("bubbleUser" if who == "user" else "bubbleBot")
        bl = QVBoxLayout(bubble)
        bl.setContentsMargins(14, 11, 14, 11)
        bl.setSpacing(4)
        if who != "user":
            bl.addWidget(label(f"{DISPLAY_NAME} Assistant" + (f" · {tag}" if tag else ""), "strong", wrap=False))
        body = label(text)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bl.addWidget(body)
        holder = QHBoxLayout()
        holder.setContentsMargins(0, 0, 0, 0)
        if who == "user":
            holder.addStretch(1)
        holder.addWidget(bubble, 4)
        if who != "user":
            holder.addStretch(1)
        wrap = QWidget()
        wrap.setLayout(holder)
        self.msgs_lay.insertWidget(self.msgs_lay.count() - 1, wrap)
        QTimer.singleShot(30, lambda: self.area.verticalScrollBar().setValue(self.area.verticalScrollBar().maximum()))
        return wrap

    def send(self, text):
        text = str(text or "").strip()
        if not text or self.busy:
            return
        self.busy = True
        self.send_btn.setEnabled(False)
        self.input.clear()
        self.quick.hide()
        self.add("user", text)
        typing = self.add("bot", "Đang trả lời…")
        history = list(self.history)

        def ok(r):
            typing.deleteLater()
            self.busy = False
            self.send_btn.setEnabled(True)
            tag = "Câu hỏi thường gặp" if r.get("source") == "faq" else f"Zalo {r.get('zalo')}" if r.get("source") == "zalo" else ""
            self.add("bot", str(r.get("answer") or ""), tag)
            self.history = (self.history + [{"role": "user", "text": text}, {"role": "model", "text": r.get("answer") or ""}])[-12:]
            self._quota(r)

        def fail(e):
            typing.deleteLater()
            self.busy = False
            self.send_btn.setEnabled(True)
            self.add("bot", (str(e) or "Không gửi được câu hỏi.") + " Bấm «Hỗ trợ trực tiếp» để chat Zalo.")
        run_async(lambda: self.window.api.post("/api/support/chat", {"message": text, "history": history}), ok, fail)

    def zalo(self):
        run_async(lambda: self.window.api.post("/api/support/zalo", {}), lambda _r: self.window.toast("Đã mở Zalo hỗ trợ trong trình duyệt."),
                  lambda e: self.window.toast(e, True))

    def copy_logs(self):
        page = self.window.pages.get("settings")
        if page is not None:
            page.copy_logs()
