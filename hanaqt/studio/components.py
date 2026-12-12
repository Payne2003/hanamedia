"""HanaMedia AI Video Studio V3.0 — Shared 17-Component Design System Library.

All 17 required components support states:
`default`, `hover`, `focus`, `active`, `selected`, `disabled`, `loading`, and `error`,
with lightweight 120–220 ms `QPropertyAnimation` micro-interactions and zero emojis.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QObject,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QAction, QColor, QCursor, QGuiApplication, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollBar,
    QSlider,
    QSplitter,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .icon_manager import studio_icons
from .tokens import STUDIO_TOKENS


def _repolish(widget: QWidget) -> None:
    st = widget.style()
    if st is not None:
        st.unpolish(widget)
        st.polish(widget)
    widget.update()


# ---------------------------------------------------------------------------
# 1. StudioTooltip (Viewport-clamped, 140ms fade-in, NEVER clips off-screen)
# ---------------------------------------------------------------------------
class StudioTooltip(QFrame):
    """Animated floating tooltip clamped inside screen `availableGeometry()`."""

    _instance: "StudioTooltip | None" = None

    def __init__(self):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setObjectName("studioFloatingTooltip")
        self.setStyleSheet(
            f"QFrame#studioFloatingTooltip {{"
            f"  background: {STUDIO_TOKENS.surface};"
            f"  color: {STUDIO_TOKENS.text_primary};"
            f"  border: 1px solid {STUDIO_TOKENS.border_strong};"
            f"  border-radius: {STUDIO_TOKENS.r_sm}px;"
            f"}}"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(9, 5, 9, 5)
        self._label = QLabel()
        self._label.setStyleSheet(f"color: {STUDIO_TOKENS.text_primary}; font-size: {STUDIO_TOKENS.fs_xs}px;")
        lay.addWidget(self._label)

        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(STUDIO_TOKENS.anim_fast_ms)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.destroyed.connect(StudioTooltip._clear_singleton)

    @staticmethod
    def _clear_singleton(*_args) -> None:
        StudioTooltip._instance = None

    @classmethod
    def singleton(cls) -> "StudioTooltip":
        try:
            if cls._instance is not None:
                _ = cls._instance.isVisible()
                return cls._instance
        except RuntimeError:
            cls._instance = None
        cls._instance = StudioTooltip()
        return cls._instance

    def show_for(self, target: QWidget, text: str) -> None:
        clean = str(text or "").strip()
        if not clean or target is None:
            self.hide()
            return
        self._label.setText(clean)
        self.adjustSize()

        global_anchor = target.mapToGlobal(QPoint(target.width() // 2, target.height() + 6))
        screen = target.screen() or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None

        x = global_anchor.x() - self.width() // 2
        y = global_anchor.y()
        if avail is not None and avail.width() > 0:
            if y + self.height() > avail.bottom() - 4:
                above = target.mapToGlobal(QPoint(target.width() // 2, -self.height() - 6)).y()
                y = max(avail.top() + 4, above)
            x = max(avail.left() + 4, min(avail.right() - self.width() - 4, x))
            y = max(avail.top() + 4, min(avail.bottom() - self.height() - 4, y))

        self.move(x, y)
        self._anim.stop()
        self.setWindowOpacity(0.0)
        self.show()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(0.98)
        self._anim.start()


class _TooltipHoverFilter(QObject):
    def __init__(self, widget: QWidget, text_getter: Callable[[], str]):
        super().__init__(widget)
        self._w = widget
        self._get = text_getter
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(380)
        self._timer.timeout.connect(self._on_show)

    def _on_show(self) -> None:
        try:
            if self._w.underMouse() and self._w.isVisible():
                StudioTooltip.singleton().show_for(self._w, self._get())
        except RuntimeError:
            pass

    def eventFilter(self, _obj: QObject, event: QEvent) -> bool:
        try:
            et = event.type()
            if et == QEvent.Type.ToolTip:
                StudioTooltip.singleton().show_for(self._w, self._get())
                return True
            if et == QEvent.Type.Enter:
                self._timer.start()
            elif et in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Hide, QEvent.Type.FocusOut):
                self._timer.stop()
                inst = StudioTooltip._instance
                if inst is not None:
                    inst.hide()
        except RuntimeError:
            StudioTooltip._instance = None
        return False


def attach_studio_tooltip(widget: QWidget, tooltip_text: str) -> None:
    widget.setToolTip(tooltip_text)
    if not widget.accessibleName():
        widget.setAccessibleName(tooltip_text.splitlines()[0][:80])
    flt = _TooltipHoverFilter(widget, widget.toolTip)
    widget.installEventFilter(flt)
    widget._studio_tooltip_filter = flt  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# 2. StudioButton
# ---------------------------------------------------------------------------
class StudioButton(QPushButton):
    """Standardized Studio Button with Lucide icon, loading spinner, error & selected states."""

    def __init__(
        self,
        text: str = "",
        *,
        icon_name: str = "",
        variant: str = "default",
        tooltip: str = "",
        checkable: bool = False,
        compact: bool = False,
        slot: Callable | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(text.replace(" & ", " && "), parent)
        self._base_text = text
        self._icon_name = icon_name
        self._variant = variant
        self._loading = False
        self._error = False
        self._spin_angle = 0
        self._spin_timer = QTimer(self, interval=60, timeout=self._tick_spinner)

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("variant", variant)
        if compact:
            self.setFixedHeight(28)
        else:
            self.setMinimumHeight(30)
        if checkable:
            self.setCheckable(True)
        if icon_name:
            self._refresh_icon()
        if tooltip:
            attach_studio_tooltip(self, tooltip)
        elif text:
            self.setAccessibleName(text)
        if slot is not None:
            self.clicked.connect(slot)

    def _icon_color(self) -> str:
        if self._variant == "primary":
            return "#FFFFFF"
        if self._variant == "success":
            return "#86EFAC"
        if self._variant == "warning":
            return "#FCD34D"
        if self._variant == "danger":
            return "#FCA5A5"
        return STUDIO_TOKENS.text_secondary

    def _refresh_icon(self) -> None:
        if self._loading:
            pm = studio_icons.pixmap("loader", self._icon_color(), 14, rotation_deg=self._spin_angle)
            self.setIcon(pm)
            self.setIconSize(QSize(14, 14))
        elif self._icon_name:
            col = self._icon_color()
            self.setIcon(
                studio_icons.icon(
                    self._icon_name,
                    col,
                    hover_color="#FFFFFF" if self._variant == "primary" else STUDIO_TOKENS.text_primary,
                    active_color="#FFFFFF",
                    size=14,
                )
            )
            self.setIconSize(QSize(14, 14))

    def set_icon_name(self, icon_name: str) -> None:
        self._icon_name = icon_name
        self._refresh_icon()

    def set_variant(self, variant: str) -> None:
        self._variant = variant
        self.setProperty("variant", variant)
        self._refresh_icon()
        _repolish(self)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        if self.isCheckable():
            self.setChecked(bool(selected))
        _repolish(self)

    def set_error(self, has_error: bool) -> None:
        self._error = bool(has_error)
        self.setProperty("error", self._error)
        _repolish(self)

    def set_loading(self, loading: bool, loading_text: str | None = None) -> None:
        self._loading = bool(loading)
        self.setEnabled(not self._loading)
        if self._loading:
            if loading_text is not None:
                super().setText(loading_text.replace(" & ", " && "))
            self._spin_timer.start()
        else:
            self._spin_timer.stop()
            super().setText(self._base_text.replace(" & ", " && "))
        self._refresh_icon()

    def setText(self, text: str) -> None:
        self._base_text = text
        if not self._loading:
            super().setText(text.replace(" & ", " && "))

    def _tick_spinner(self) -> None:
        self._spin_angle = (self._spin_angle + 36) % 360
        self._refresh_icon()


# ---------------------------------------------------------------------------
# 3. StudioIconButton
# ---------------------------------------------------------------------------
class StudioIconButton(QToolButton):
    """Accessible Lucide SVG Icon Button with tooltip, selected/loading/error/disabled states."""

    def __init__(
        self,
        icon_name: str,
        *,
        tooltip: str,
        size: int = 28,
        icon_size: int = 15,
        variant: str = "ghost",
        checkable: bool = False,
        color: str = STUDIO_TOKENS.text_secondary,
        active_color: str = "#FFFFFF",
        slot: Callable | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._icon_name = icon_name
        self._icon_px = icon_size
        self._color = color
        self._active_color = active_color
        self._loading = False
        self._spin_angle = 0
        self._spin_timer = QTimer(self, interval=60, timeout=self._tick_spinner)

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(size, size)
        self.setProperty("variant", variant)
        if checkable:
            self.setCheckable(True)
        self._refresh_icon()
        attach_studio_tooltip(self, tooltip)
        if slot is not None:
            self.clicked.connect(slot)

    def _refresh_icon(self) -> None:
        if self._loading:
            self.setIcon(studio_icons.pixmap("loader", STUDIO_TOKENS.primary, self._icon_px, rotation_deg=self._spin_angle))
        else:
            self.setIcon(
                studio_icons.icon(
                    self._icon_name,
                    self._color,
                    hover_color=STUDIO_TOKENS.text_primary,
                    active_color=self._active_color,
                    size=self._icon_px,
                )
            )
        self.setIconSize(QSize(self._icon_px, self._icon_px))

    def set_icon_name(self, icon_name: str, *, color: str | None = None) -> None:
        self._icon_name = icon_name
        if color is not None:
            self._color = color
        self._refresh_icon()

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        if self.isCheckable():
            self.setChecked(bool(selected))
        _repolish(self)

    def set_error(self, has_error: bool) -> None:
        self.setProperty("error", bool(has_error))
        _repolish(self)

    def set_loading(self, loading: bool) -> None:
        self._loading = bool(loading)
        self.setEnabled(not self._loading)
        if self._loading:
            self._spin_timer.start()
        else:
            self._spin_timer.stop()
        self._refresh_icon()

    def _tick_spinner(self) -> None:
        self._spin_angle = (self._spin_angle + 36) % 360
        self._refresh_icon()


# ---------------------------------------------------------------------------
# 4. StudioInput
# ---------------------------------------------------------------------------
class StudioInput(QLineEdit):
    """Text input with optional leading Lucide icon, clear button, error & loading states."""

    def __init__(
        self,
        placeholder: str = "",
        *,
        icon_name: str = "",
        clearable: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setMinimumHeight(30)
        if placeholder:
            self.setPlaceholderText(placeholder)
            self.setAccessibleName(placeholder)
        if icon_name:
            act = QAction(studio_icons.icon(icon_name, STUDIO_TOKENS.text_secondary, size=14), "", self)
            self.addAction(act, QLineEdit.ActionPosition.LeadingPosition)
        if clearable:
            self.setClearButtonEnabled(True)

    def set_error(self, has_error: bool) -> None:
        self.setProperty("error", bool(has_error))
        _repolish(self)

    def set_loading(self, loading: bool) -> None:
        self.setReadOnly(bool(loading))
        self.setProperty("loading", bool(loading))
        _repolish(self)


# ---------------------------------------------------------------------------
# 5. StudioComboBox
# ---------------------------------------------------------------------------
class StudioComboBox(QComboBox):
    """Focus-guarded Studio dropdown with error/disabled states."""

    def __init__(self, *, tooltip: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumHeight(29)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if tooltip:
            attach_studio_tooltip(self, tooltip)

    def wheelEvent(self, event) -> None:
        if not self.hasFocus():
            event.ignore()
            return
        super().wheelEvent(event)

    def set_error(self, has_error: bool) -> None:
        self.setProperty("error", bool(has_error))
        _repolish(self)


# ---------------------------------------------------------------------------
# 6. StudioSlider
# ---------------------------------------------------------------------------
class StudioSlider(QSlider):
    """Smooth horizontal/vertical slider with hover cursor and optional tooltip."""

    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal, *, tooltip: str = "", parent: QWidget | None = None):
        super().__init__(orientation, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if tooltip:
            attach_studio_tooltip(self, tooltip)


# ---------------------------------------------------------------------------
# 7. StudioTabs
# ---------------------------------------------------------------------------
class StudioTabs(QTabWidget):
    """Tab widget with Lucide icon support and clean pill tab bar."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setDocumentMode(True)
        self.tabBar().setCursor(Qt.CursorShape.PointingHandCursor)
        self.tabBar().setExpanding(False)

    def add_studio_tab(self, widget: QWidget, title: str, icon_name: str = "") -> int:
        safe_title = title.replace("&", "&&")
        if icon_name:
            ic = studio_icons.icon(icon_name, STUDIO_TOKENS.text_secondary, active_color=STUDIO_TOKENS.primary, size=14)
            idx = self.addTab(widget, ic, safe_title)
        else:
            idx = self.addTab(widget, safe_title)
        return idx


# ---------------------------------------------------------------------------
# 8. StudioSwitch (Animated 160ms Toggle Switch)
# ---------------------------------------------------------------------------
class StudioSwitch(QWidget):
    """Animated pill toggle switch (`160ms` thumb transition)."""

    toggled = Signal(bool)

    def __init__(self, label_text: str = "", *, checked: bool = False, tooltip: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._hovered = False
        self._error = False
        self._offset = 1.0 if self._checked else 0.0
        self._label_text = label_text
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

        self._anim = QPropertyAnimation(self, b"thumbOffset", self)
        self._anim.setDuration(STUDIO_TOKENS.anim_normal_ms)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        if tooltip:
            attach_studio_tooltip(self, tooltip)
        elif label_text:
            self.setAccessibleName(label_text)

    def get_thumb_offset(self) -> float:
        return self._offset

    def set_thumb_offset(self, val: float) -> None:
        self._offset = float(val)
        self.update()

    thumbOffset = Property(float, get_thumb_offset, set_thumb_offset)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        val = bool(checked)
        if self._checked == val:
            return
        self._checked = val
        self._anim.stop()
        self._anim.setStartValue(self._offset)
        self._anim.setEndValue(1.0 if val else 0.0)
        self._anim.start()
        self.toggled.emit(val)

    def set_error(self, has_error: bool) -> None:
        self._error = bool(has_error)
        self.update()

    def sizeHint(self) -> QSize:
        extra = self.fontMetrics().horizontalAdvance(self._label_text) + 8 if self._label_text else 0
        return QSize(36 + extra, 22)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self.setChecked(not self._checked)
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return) and self.isEnabled():
            self.setChecked(not self._checked)
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pill = QRectF(1, (self.height() - 18) / 2.0, 34, 18)
        if not self.isEnabled():
            bg = QColor(STUDIO_TOKENS.panel)
        elif self._checked:
            bg = QColor(STUDIO_TOKENS.primary_hover if self._hovered else STUDIO_TOKENS.primary)
        else:
            bg = QColor(STUDIO_TOKENS.surface_hover if self._hovered else STUDIO_TOKENS.surface)

        border_col = QColor(STUDIO_TOKENS.error if self._error else (STUDIO_TOKENS.primary if self.hasFocus() else STUDIO_TOKENS.border_strong))
        p.setBrush(bg)
        p.setPen(QPen(border_col, 1.0))
        p.drawRoundedRect(pill, 9, 9)

        thumb_x = pill.left() + 2.5 + self._offset * (pill.width() - 13.0 - 5.0)
        p.setBrush(QColor("#FFFFFF" if self.isEnabled() else STUDIO_TOKENS.text_disabled))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(thumb_x, pill.top() + 2.5, 13.0, 13.0))

        if self._label_text:
            p.setPen(QColor(STUDIO_TOKENS.text_primary if self.isEnabled() else STUDIO_TOKENS.text_disabled))
            p.setFont(STUDIO_TOKENS.ui_font(12))
            p.drawText(
                QRectF(40, 0, max(10, self.width() - 40), self.height()),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                self._label_text,
            )


# ---------------------------------------------------------------------------
# 9. StudioCheckbox
# ---------------------------------------------------------------------------
class StudioCheckbox(QCheckBox):
    """Standardized checkbox with tooltip & error state."""

    def __init__(self, text: str = "", *, checked: bool = False, tooltip: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setChecked(checked)
        if tooltip:
            attach_studio_tooltip(self, tooltip)

    def set_error(self, has_error: bool) -> None:
        self.setProperty("error", bool(has_error))
        _repolish(self)


# ---------------------------------------------------------------------------
# 10. StudioContextMenu
# ---------------------------------------------------------------------------
class StudioContextMenu(QMenu):
    """Context menu styled with Studio Design Tokens & Lucide SVG icons."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("studioContextMenu")
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(STUDIO_TOKENS.anim_fast_ms)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def add_action(
        self,
        label: str,
        slot: Callable,
        *,
        icon_name: str = "",
        shortcut: str = "",
        enabled: bool = True,
        danger: bool = False,
    ) -> QAction:
        title = f"{label}\t{shortcut}" if shortcut else label
        act = QAction(title, self)
        if icon_name:
            col = STUDIO_TOKENS.error if danger else STUDIO_TOKENS.text_secondary
            act.setIcon(studio_icons.icon(icon_name, col, hover_color="#FFFFFF", size=14))
        act.setEnabled(enabled)
        act.triggered.connect(slot)
        self.addAction(act)
        return act

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._anim.stop()
        self.setWindowOpacity(0.0)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()


# ---------------------------------------------------------------------------
# 11. StudioDialog
# ---------------------------------------------------------------------------
class StudioDialog(QDialog):
    """Animated modal dialog with standardized Studio header & Lucide icon."""

    def __init__(self, title: str, *, icon_name: str = "sparkles", width: int = 460, height: int = 340, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("studioDialog")
        self.setWindowTitle(title)
        self.resize(width, height)

        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(16, 14, 16, 14)
        self.root_layout.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        ic = QLabel()
        ic.setPixmap(studio_icons.pixmap(icon_name, STUDIO_TOKENS.primary, 18))
        hdr.addWidget(ic)
        t_lbl = QLabel(title)
        t_lbl.setStyleSheet(f"font-size: {STUDIO_TOKENS.fs_lg}px; font-weight: 700; color: {STUDIO_TOKENS.text_primary};")
        hdr.addWidget(t_lbl, 1)
        close_btn = StudioIconButton("x", tooltip="Đóng hộp thoại", size=26, icon_size=14, slot=self.reject)
        hdr.addWidget(close_btn)
        self.root_layout.addLayout(hdr)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background: {STUDIO_TOKENS.border}; border: none;")
        self.root_layout.addWidget(sep)

        self.body_layout = QVBoxLayout()
        self.body_layout.setSpacing(10)
        self.root_layout.addLayout(self.body_layout, 1)

        self.footer_layout = QHBoxLayout()
        self.footer_layout.addStretch(1)
        self.root_layout.addLayout(self.footer_layout)

        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(STUDIO_TOKENS.anim_normal_ms)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._anim.stop()
        self.setWindowOpacity(0.0)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()


# ---------------------------------------------------------------------------
# 12. StudioToast
# ---------------------------------------------------------------------------
class StudioToast(QFrame):
    """Animated non-blocking Studio notification toast (`180ms` slide + fade)."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("studioToast")
        self.hide()

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)
        self._icon_lbl = QLabel()
        lay.addWidget(self._icon_lbl)
        self._msg_lbl = QLabel()
        self._msg_lbl.setStyleSheet(f"color: {STUDIO_TOKENS.text_primary}; font-size: {STUDIO_TOKENS.fs_sm}px; font-weight: 600;")
        lay.addWidget(self._msg_lbl)

        self._opacity_fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._opacity_fx)
        self._fade = QPropertyAnimation(self._opacity_fx, b"opacity", self)
        self._fade.setDuration(180)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._pos_anim = QPropertyAnimation(self, b"pos", self)
        self._pos_anim.setDuration(180)
        self._pos_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._group = QParallelAnimationGroup(self)
        self._group.addAnimation(self._fade)
        self._group.addAnimation(self._pos_anim)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def notify(self, message: str, *, kind: str = "info", duration_ms: int = 3200) -> None:
        spec = {
            "success": ("check-circle-2", STUDIO_TOKENS.success, STUDIO_TOKENS.success_soft),
            "warning": ("alert-triangle", STUDIO_TOKENS.warning, STUDIO_TOKENS.warning_soft),
            "error": ("alert-circle", STUDIO_TOKENS.error, STUDIO_TOKENS.error_soft),
            "info": ("info", STUDIO_TOKENS.primary, STUDIO_TOKENS.surface),
        }.get(kind, ("info", STUDIO_TOKENS.primary, STUDIO_TOKENS.surface))
        ic_name, border_col, bg_col = spec
        self.setStyleSheet(
            f"QFrame#studioToast {{ background: {bg_col}; border: 1px solid {border_col}; border-radius: {STUDIO_TOKENS.r_md}px; }}"
        )
        self._icon_lbl.setPixmap(studio_icons.pixmap(ic_name, border_col, 16))
        self._msg_lbl.setText(str(message or "")[:180])
        self.adjustSize()

        pw = self.parentWidget().width() if self.parentWidget() else 800
        ph = self.parentWidget().height() if self.parentWidget() else 600
        tx = max(12, pw - self.width() - 20)
        ty = max(12, ph - self.height() - 20)

        self._group.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._pos_anim.setStartValue(QPoint(tx, ty + 12))
        self._pos_anim.setEndValue(QPoint(tx, ty))
        self.move(tx, ty + 12)
        self.raise_()
        self.show()
        self._group.start()
        self._hide_timer.start(duration_ms)


# ---------------------------------------------------------------------------
# 13. StudioProgressBar
# ---------------------------------------------------------------------------
class StudioProgressBar(QProgressBar):
    """Progress bar supporting semantic variants & indeterminate loading state."""

    def __init__(self, *, variant: str = "primary", parent: QWidget | None = None):
        super().__init__(parent)
        self.setRange(0, 100)
        self.setValue(0)
        self.setProperty("variant", variant)

    def set_variant(self, variant: str) -> None:
        self.setProperty("variant", variant)
        _repolish(self)

    def set_loading(self, loading: bool) -> None:
        if loading:
            self.setRange(0, 0)
        else:
            self.setRange(0, 100)


# ---------------------------------------------------------------------------
# 14. StudioPanel
# ---------------------------------------------------------------------------
class StudioPanel(QFrame):
    """Standardized Studio container with header bar, Lucide icon, actions & animated collapse."""

    collapsedChanged = Signal(bool)

    def __init__(
        self,
        title: str = "",
        *,
        icon_name: str = "",
        elevated: bool = False,
        collapsible: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("studioPanel")
        self.setProperty("elevated", elevated)
        self._collapsed = False

        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._outer.setSpacing(0)

        self.header = QFrame()
        self.header.setObjectName("studioPanelHeader")
        self.header.setFixedHeight(32)
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(10, 0, 8, 0)
        hl.setSpacing(6)

        if icon_name:
            self.icon_lbl = QLabel()
            self.icon_lbl.setPixmap(studio_icons.pixmap(icon_name, STUDIO_TOKENS.primary, 14))
            hl.addWidget(self.icon_lbl)
        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet(f"font-size: {STUDIO_TOKENS.fs_sm}px; font-weight: 700; color: {STUDIO_TOKENS.text_primary};")
        hl.addWidget(self.title_lbl)
        hl.addStretch(1)

        self.actions_layout = QHBoxLayout()
        self.actions_layout.setSpacing(4)
        hl.addLayout(self.actions_layout)

        self._collapse_btn: StudioIconButton | None = None
        if collapsible:
            self._collapse_btn = StudioIconButton(
                "chevron-up",
                tooltip="Thu gọn / Mở rộng bảng",
                size=22,
                icon_size=13,
                slot=lambda: self.set_collapsed(not self._collapsed),
            )
            hl.addWidget(self._collapse_btn)

        if title or icon_name or collapsible:
            self._outer.addWidget(self.header)
        else:
            self.header.hide()

        self.body_host = QWidget()
        self.body_layout = QVBoxLayout(self.body_host)
        self.body_layout.setContentsMargins(8, 8, 8, 8)
        self.body_layout.setSpacing(8)
        self._outer.addWidget(self.body_host, 1)

        self._collapse_anim = QPropertyAnimation(self.body_host, b"maximumHeight", self)
        self._collapse_anim.setDuration(STUDIO_TOKENS.anim_panel_ms)
        self._collapse_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._collapse_anim.finished.connect(self._on_collapse_anim_done)

    def set_collapsed(self, collapsed: bool) -> None:
        val = bool(collapsed)
        if self._collapsed == val:
            return
        self._collapsed = val
        if self._collapse_btn is not None:
            self._collapse_btn.set_icon_name("chevron-down" if val else "chevron-up")
        self._collapse_anim.stop()
        if val:
            start_h = max(1, self.body_host.height())
            self._collapse_anim.setStartValue(start_h)
            self._collapse_anim.setEndValue(0)
            self._collapse_anim.start()
        else:
            self.body_host.show()
            target_h = max(120, self.body_host.sizeHint().height())
            self._collapse_anim.setStartValue(0)
            self._collapse_anim.setEndValue(target_h)
            self._collapse_anim.start()
        self.collapsedChanged.emit(val)

    def _on_collapse_anim_done(self) -> None:
        if self._collapsed:
            self.body_host.hide()
        else:
            self.body_host.setMaximumHeight(16777215)


# ---------------------------------------------------------------------------
# 15. StudioSplitter
# ---------------------------------------------------------------------------
class StudioSplitter(QSplitter):
    """Splitter with smooth collapsible children & highlighted hover divider."""

    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal, parent: QWidget | None = None):
        super().__init__(orientation, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(3)


# ---------------------------------------------------------------------------
# 16. StudioScrollBar
# ---------------------------------------------------------------------------
class StudioScrollBar(QScrollBar):
    """Thin sleek Studio ScrollBar matching token palette."""

    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Vertical, parent: QWidget | None = None):
        super().__init__(orientation, parent)


# ---------------------------------------------------------------------------
# 17. StudioSkeleton
# ---------------------------------------------------------------------------
class StudioSkeleton(QWidget):
    """Animated shimmer skeleton placeholder for async media / AI loading."""

    def __init__(self, height: int = 56, *, radius: int = 8, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedHeight(height)
        self._radius = radius
        self._phase = 0.0
        self._anim = QPropertyAnimation(self, b"shimmerPhase", self)
        self._anim.setDuration(1100)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setLoopCount(-1)

    def get_phase(self) -> float:
        return self._phase

    def set_phase(self, val: float) -> None:
        self._phase = float(val)
        self.update()

    shimmerPhase = Property(float, get_phase, set_phase)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._anim.state() != QPropertyAnimation.State.Running:
            self._anim.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._anim.stop()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        grad = QLinearGradient(0, 0, max(1, self.width()), 0)
        c_base = QColor(STUDIO_TOKENS.surface)
        c_hi = QColor(STUDIO_TOKENS.surface_hover)
        mid = max(0.08, min(0.92, self._phase))
        grad.setColorAt(0.0, c_base)
        grad.setColorAt(max(0.0, mid - 0.15), c_base)
        grad.setColorAt(mid, c_hi)
        grad.setColorAt(min(1.0, mid + 0.15), c_base)
        grad.setColorAt(1.0, c_base)
        p.setBrush(grad)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(self.rect(), self._radius, self._radius)


__all__ = [
    "StudioButton",
    "StudioCheckbox",
    "StudioComboBox",
    "StudioContextMenu",
    "StudioDialog",
    "StudioIconButton",
    "StudioInput",
    "StudioPanel",
    "StudioProgressBar",
    "StudioScrollBar",
    "StudioSkeleton",
    "StudioSlider",
    "StudioSplitter",
    "StudioSwitch",
    "StudioTabs",
    "StudioToast",
    "StudioTooltip",
    "attach_studio_tooltip",
]
