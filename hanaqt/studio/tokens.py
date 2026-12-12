"""HanaMedia AI Video Studio V3.0 — Centralized Design System Tokens.

Shared single source of truth across:
1. Python `QWidget` custom painting (`QPainter`, `QColor`, `QFont`).
2. Qt Style Sheets (`build_studio_qss()`).
3. Qt Quick / QML (`QmlStudioTokens` exposed via `rootContext().setContextProperty("HanaTokens", ...)`).
"""
from __future__ import annotations

from dataclasses import dataclass
from PySide6.QtCore import Property, QObject
from PySide6.QtGui import QColor, QFont, QFontDatabase


@dataclass(frozen=True)
class StudioTokens:
    # Core Surface & Brand Palette (Section 4 Mandatory Specification)
    bg: str = "#101114"
    panel: str = "#181A20"
    border: str = "#2A2D35"
    surface: str = "#22252E"           # Elevated Surface
    surface_hover: str = "#2B2F3B"
    surface_active: str = "#323746"
    border_strong: str = "#3B404E"

    primary: str = "#7C5CFC"
    primary_hover: str = "#9278FF"
    primary_active: str = "#6847EB"
    primary_soft: str = "rgba(124, 92, 252, 0.16)"
    primary_soft_hex: str = "#241F3D"
    primary_border: str = "#5A43B5"

    text_primary: str = "#F3F4F6"
    text_secondary: str = "#9297A3"
    text_disabled: str = "#585D6B"

    success: str = "#22C55E"
    success_soft: str = "#13291E"
    warning: str = "#F59E0B"
    warning_soft: str = "#2B2111"
    error: str = "#EF4444"
    error_soft: str = "#2C1619"
    info: str = "#3B82F6"
    info_soft: str = "#152238"

    # HanaMedia Official Brand Triad (used subtly on Preset E — HanaMedia Signature)
    hana_cobalt: str = "#0266EB"
    hana_orange: str = "#FD780F"
    hana_crimson: str = "#F90217"

    # Typography Scale (11, 12, 13, 14, 16, 18, 20, 24)
    font_ui_candidates: tuple[str, ...] = ("Inter", "Segoe UI", "Noto Sans", "DejaVu Sans")
    font_mono_candidates: tuple[str, ...] = ("JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono")
    font_sizes: tuple[int, ...] = (11, 12, 13, 14, 16, 18, 20, 24)
    fs_xs: int = 11
    fs_sm: int = 12
    fs_base: int = 13
    fs_md: int = 14
    fs_lg: int = 16
    fs_xl: int = 18
    fs_2xl: int = 20
    fs_3xl: int = 24

    # Standardized Line Heights (multiplier * 100 for QSS/metrics)
    line_height_tight: float = 1.25
    line_height_normal: float = 1.45
    line_height_relaxed: float = 1.60

    # Spacing Scale (4, 8, 12, 16, 20, 24, 32)
    spacing: tuple[int, ...] = (4, 8, 12, 16, 20, 24, 32)
    sp_1: int = 4
    sp_2: int = 8
    sp_3: int = 12
    sp_4: int = 16
    sp_5: int = 20
    sp_6: int = 24
    sp_8: int = 32

    # Border Radius Scale (4, 6, 8, 12)
    radii: tuple[int, ...] = (4, 6, 8, 12)
    r_xs: int = 4
    r_sm: int = 6
    r_md: int = 8
    r_lg: int = 12

    # Micro-interaction timing (120–220 ms)
    anim_fast_ms: int = 130
    anim_normal_ms: int = 170
    anim_panel_ms: int = 200

    def qcolor(self, attr_or_hex: str) -> QColor:
        val = getattr(self, attr_or_hex, attr_or_hex)
        return QColor(str(val))

    def resolve_ui_font_family(self) -> str:
        try:
            fams = set(QFontDatabase.families())
            for cand in self.font_ui_candidates:
                if cand in fams:
                    return cand
        except Exception:
            pass
        return "Segoe UI"

    def resolve_mono_font_family(self) -> str:
        try:
            fams = set(QFontDatabase.families())
            for cand in self.font_mono_candidates:
                if cand in fams:
                    return cand
        except Exception:
            pass
        return "Consolas"

    def ui_font(self, size_px: int = 13, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
        clamped = min(self.font_sizes, key=lambda s: abs(s - int(size_px)))
        f = QFont(self.resolve_ui_font_family())
        f.setPixelSize(clamped)
        f.setWeight(weight)
        return f

    def mono_font(self, size_px: int = 12, bold: bool = False) -> QFont:
        clamped = min(self.font_sizes, key=lambda s: abs(s - int(size_px)))
        f = QFont(self.resolve_mono_font_family())
        f.setStyleHint(QFont.StyleHint.Monospace)
        f.setPixelSize(clamped)
        f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Medium)
        return f


STUDIO_TOKENS = StudioTokens()


class QmlStudioTokens(QObject):
    """QObject wrapper exposing `STUDIO_TOKENS` directly into Qt Quick / QML."""

    def __init__(self, tokens: StudioTokens = STUDIO_TOKENS, parent: QObject | None = None):
        super().__init__(parent)
        self._t = tokens

    bg = Property(str, lambda self: self._t.bg, constant=True)
    panel = Property(str, lambda self: self._t.panel, constant=True)
    border = Property(str, lambda self: self._t.border, constant=True)
    borderStrong = Property(str, lambda self: self._t.border_strong, constant=True)
    surface = Property(str, lambda self: self._t.surface, constant=True)
    surfaceHover = Property(str, lambda self: self._t.surface_hover, constant=True)
    primary = Property(str, lambda self: self._t.primary, constant=True)
    primaryHover = Property(str, lambda self: self._t.primary_hover, constant=True)
    primarySoft = Property(str, lambda self: self._t.primary_soft_hex, constant=True)
    textPrimary = Property(str, lambda self: self._t.text_primary, constant=True)
    textSecondary = Property(str, lambda self: self._t.text_secondary, constant=True)
    textDisabled = Property(str, lambda self: self._t.text_disabled, constant=True)
    success = Property(str, lambda self: self._t.success, constant=True)
    warning = Property(str, lambda self: self._t.warning, constant=True)
    error = Property(str, lambda self: self._t.error, constant=True)
    info = Property(str, lambda self: self._t.info, constant=True)
    fontUi = Property(str, lambda self: self._t.resolve_ui_font_family(), constant=True)
    fontMono = Property(str, lambda self: self._t.resolve_mono_font_family(), constant=True)
    radiusSm = Property(int, lambda self: self._t.r_sm, constant=True)
    radiusMd = Property(int, lambda self: self._t.r_md, constant=True)


def build_studio_qss(t: StudioTokens = STUDIO_TOKENS, *, down_arrow_path: str = "", up_arrow_path: str = "") -> str:
    """Generate unified QSS stylesheet strictly from `STUDIO_TOKENS`."""
    ui_stack = '"Inter", "Segoe UI", "Noto Sans", sans-serif'
    mono_stack = '"JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace'
    arrow_down_rule = f'image: url("{down_arrow_path}"); width: 12px; height: 12px;' if down_arrow_path else ""
    arrow_up_rule = f'image: url("{up_arrow_path}"); width: 10px; height: 10px;' if up_arrow_path else ""
    arrow_down_sm = f'image: url("{down_arrow_path}"); width: 10px; height: 10px;' if down_arrow_path else ""

    return f"""
/* ================= ROOT & SURFACE HIERARCHY ================= */
QWidget#editorRoot {{
    background: {t.bg};
    color: {t.text_primary};
    font-family: {ui_stack};
    font-size: {t.fs_base}px;
}}
QWidget#editorRoot QWidget {{
    color: {t.text_primary};
    font-family: {ui_stack};
}}
QWidget#editorRoot QMainWindow#studioDockHost {{
    background: {t.bg};
}}
QWidget#editorRoot QMainWindow#studioDockHost::separator {{
    background: {t.border};
    width: 3px;
    height: 3px;
}}
QWidget#editorRoot QMainWindow#studioDockHost::separator:hover {{
    background: {t.primary};
}}
QWidget#editorRoot QLabel {{
    background: transparent;
    color: {t.text_primary};
}}
QWidget#editorRoot QLabel[role="secondary"] {{
    color: {t.text_secondary};
    font-size: {t.fs_sm}px;
}}
QWidget#editorRoot QLabel[role="caption"] {{
    color: {t.text_secondary};
    font-size: {t.fs_xs}px;
}}
QWidget#editorRoot QLabel[role="mono"], QWidget#editorRoot QLabel#studioTimecode {{
    font-family: "Cascadia Mono", "Consolas", "JetBrains Mono", "DejaVu Sans Mono", monospace;
    font-size: {t.fs_sm}px;
    font-weight: 600;
    color: {t.text_primary};
    background: {t.bg};
    border: 1px solid {t.border};
    border-radius: {t.r_sm}px;
    padding: 3px 9px;
}}
QWidget#editorRoot QLabel[role="sectionTitle"] {{
    color: {t.text_primary};
    font-size: {t.fs_md}px;
    font-weight: 600;
}}

/* ================= STUDIO HEADER & PANELS ================= */
QFrame#studioHeaderBar {{
    background: {t.panel};
    border: 1px solid {t.border};
    border-radius: {t.r_md}px;
}}
QFrame#studioSignatureBar {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {t.hana_cobalt}, stop:0.35 {t.primary}, stop:0.7 {t.hana_orange}, stop:1 {t.hana_crimson});
    min-height: 2px;
    max-height: 2px;
    border: none;
}}
QFrame#studioActivityRail {{
    background: {t.panel};
    border: 1px solid {t.border};
    border-radius: {t.r_md}px;
}}
QFrame#studioResolveBar {{
    background: {t.panel};
    border: 1px solid {t.border};
    border-radius: {t.r_md}px;
}}
QFrame#studioPanel {{
    background: {t.panel};
    border: 1px solid {t.border};
    border-radius: {t.r_md}px;
}}
QFrame#studioPanel[elevated="true"] {{
    background: {t.surface};
    border: 1px solid {t.border};
}}
QFrame#studioPanelHeader {{
    background: {t.panel};
    border-bottom: 1px solid {t.border};
    border-top-left-radius: {t.r_md}px;
    border-top-right-radius: {t.r_md}px;
}}
QFrame#studioDockTitleBar {{
    background: #13151B;
    border-bottom: 1px solid {t.border};
}}
QFrame#studioDockTitleBar[activeDock="true"] {{
    background: {t.surface};
    border-bottom: 1px solid {t.primary_border};
}}
QDockWidget {{
    background: {t.panel};
    border: 1px solid {t.border};
    titlebar-close-icon: none;
    titlebar-normal-icon: none;
}}
QWidget#editorRoot QTabBar {{
    background: {t.panel};
    border: none;
    qproperty-drawBase: 0;
}}
QWidget#editorRoot QTabWidget::tab-bar {{
    background: {t.panel};
    alignment: left;
}}
QWidget#editorRoot QTabBar::scroller {{
    background: {t.panel};
    width: 24px;
}}
QWidget#editorRoot QTabBar QToolButton {{
    background: {t.surface};
    color: {t.text_secondary};
    border: 1px solid {t.border};
    border-radius: {t.r_sm}px;
    padding: 1px;
}}
QWidget#editorRoot QTabBar QToolButton:hover {{
    background: {t.surface_hover};
    color: {t.text_primary};
}}
QWidget#editorRoot QTabBar::tab {{
    background: {t.bg};
    color: {t.text_secondary};
    border: 1px solid {t.border};
    border-radius: {t.r_md}px;
    padding: 5px 11px;
    margin: 2px 3px 2px 0px;
    font-size: {t.fs_sm}px;
    font-weight: 600;
}}
QWidget#editorRoot QTabBar::tab:hover:!selected {{
    background: {t.surface};
    color: {t.text_primary};
    border-color: {t.border_strong};
}}
QWidget#editorRoot QTabBar::tab:selected {{
    background: {t.primary_soft_hex};
    color: #FFFFFF;
    border-color: {t.primary};
    border-bottom: 2px solid {t.primary_hover};
}}
QWidget#editorRoot QTabWidget::pane {{
    border: none;
    background: {t.panel};
}}
QWidget#editorRoot QScrollArea, QWidget#editorRoot QScrollArea > QWidget > QWidget {{
    background: {t.panel};
    border: none;
}}

/* ================= STUDIO BUTTON & ICON BUTTON ================= */
QWidget#editorRoot QPushButton, QWidget#editorRoot QToolButton {{
    background: {t.surface};
    color: {t.text_primary};
    border: 1px solid {t.border};
    border-radius: {t.r_sm}px;
    font-size: {t.fs_sm}px;
    font-weight: 600;
}}
QWidget#editorRoot QPushButton {{
    padding: 5px 11px;
}}
QWidget#editorRoot QToolButton {{
    padding: 2px;
}}
QWidget#editorRoot QPushButton:hover, QWidget#editorRoot QToolButton:hover {{
    background: {t.surface_hover};
    border-color: {t.border_strong};
}}
QWidget#editorRoot QPushButton:focus, QWidget#editorRoot QToolButton:focus {{
    border-color: {t.primary};
}}
QWidget#editorRoot QPushButton:pressed, QWidget#editorRoot QToolButton:pressed {{
    background: {t.surface_active};
}}
QWidget#editorRoot QPushButton:checked, QWidget#editorRoot QToolButton:checked,
QWidget#editorRoot QPushButton[selected="true"], QWidget#editorRoot QToolButton[selected="true"] {{
    background: {t.primary_soft_hex};
    color: #DDD6FE;
    border-color: {t.primary};
}}
QWidget#editorRoot QPushButton:disabled, QWidget#editorRoot QToolButton:disabled {{
    background: {t.panel};
    color: {t.text_disabled};
    border-color: {t.border};
}}
QWidget#editorRoot QPushButton[variant="primary"], QWidget#editorRoot QPushButton#edPrimary {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {t.primary}, stop:1 #6344F5);
    color: #FFFFFF;
    border: 1px solid {t.primary_hover};
}}
QWidget#editorRoot QPushButton[variant="primary"]:hover, QWidget#editorRoot QPushButton#edPrimary:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {t.primary_hover}, stop:1 {t.primary});
    border-color: #A78BFA;
}}
QWidget#editorRoot QPushButton[variant="primary"]:pressed {{
    background: {t.primary_active};
}}
QWidget#editorRoot QPushButton[variant="primary"]:disabled {{
    background: {t.primary_soft_hex};
    color: {t.text_disabled};
    border-color: {t.border};
}}
QWidget#editorRoot QPushButton[variant="ghost"], QWidget#editorRoot QToolButton[variant="ghost"],
QWidget#editorRoot QPushButton#edGhost {{
    background: transparent;
    color: {t.text_secondary};
    border: 1px solid transparent;
}}
QWidget#editorRoot QPushButton[variant="ghost"]:hover, QWidget#editorRoot QToolButton[variant="ghost"]:hover,
QWidget#editorRoot QPushButton#edGhost:hover {{
    background: {t.surface};
    color: {t.text_primary};
    border-color: {t.border};
}}
QWidget#editorRoot QPushButton[variant="ghost"]:checked, QWidget#editorRoot QToolButton[variant="ghost"]:checked {{
    background: {t.primary_soft_hex};
    color: {t.text_primary};
    border-color: {t.primary};
}}
QWidget#editorRoot QPushButton[variant="success"], QWidget#editorRoot QPushButton#edApprove {{
    background: {t.success_soft};
    color: #86EFAC;
    border: 1px solid {t.success};
}}
QWidget#editorRoot QPushButton[variant="success"]:hover, QWidget#editorRoot QPushButton#edApprove:hover {{
    background: #183828;
    color: #FFFFFF;
}}
QWidget#editorRoot QPushButton[variant="warning"], QWidget#editorRoot QPushButton#edNoteBtn {{
    background: {t.warning_soft};
    color: #FCD34D;
    border: 1px solid {t.warning};
}}
QWidget#editorRoot QPushButton[variant="danger"] {{
    background: {t.error_soft};
    color: #FCA5A5;
    border: 1px solid {t.error};
}}
QWidget#editorRoot QPushButton[error="true"], QWidget#editorRoot QToolButton[error="true"] {{
    border: 1px solid {t.error};
}}
QWidget#editorRoot QPushButton#edPlayCircle {{
    background: {t.primary};
    color: #FFFFFF;
    border: none;
    border-radius: 17px;
    padding: 0px;
}}
QWidget#editorRoot QPushButton#edPlayCircle:hover {{
    background: {t.primary_hover};
}}
QWidget#editorRoot QPushButton#edSendRound {{
    background: {t.primary};
    color: #FFFFFF;
    border: none;
    border-radius: 14px;
    padding: 0px;
}}
QWidget#editorRoot QPushButton#edSendRound:hover {{
    background: {t.primary_hover};
}}

/* ================= INPUTS, COMBOBOX, SPINBOX ================= */
QWidget#editorRoot QLineEdit,
QWidget#editorRoot QPlainTextEdit,
QWidget#editorRoot QTextEdit,
QWidget#editorRoot QSpinBox,
QWidget#editorRoot QDoubleSpinBox,
QWidget#editorRoot QComboBox {{
    background: {t.bg};
    color: {t.text_primary};
    border: 1px solid {t.border};
    border-radius: {t.r_sm}px;
    padding: 5px 8px;
    font-size: {t.fs_sm}px;
    selection-background-color: {t.primary};
    selection-color: #FFFFFF;
}}
QWidget#editorRoot QLineEdit:hover,
QWidget#editorRoot QPlainTextEdit:hover,
QWidget#editorRoot QComboBox:hover,
QWidget#editorRoot QSpinBox:hover,
QWidget#editorRoot QDoubleSpinBox:hover {{
    border-color: {t.border_strong};
}}
QWidget#editorRoot QLineEdit:focus,
QWidget#editorRoot QPlainTextEdit:focus,
QWidget#editorRoot QTextEdit:focus,
QWidget#editorRoot QComboBox:focus,
QWidget#editorRoot QSpinBox:focus,
QWidget#editorRoot QDoubleSpinBox:focus {{
    border-color: {t.primary};
}}
QWidget#editorRoot QLineEdit[error="true"],
QWidget#editorRoot QComboBox[error="true"],
QWidget#editorRoot QPlainTextEdit[error="true"] {{
    border-color: {t.error};
    background: {t.error_soft};
}}
QWidget#editorRoot QLineEdit:disabled,
QWidget#editorRoot QComboBox:disabled,
QWidget#editorRoot QPlainTextEdit:disabled,
QWidget#editorRoot QSpinBox:disabled,
QWidget#editorRoot QDoubleSpinBox:disabled {{
    background: {t.panel};
    color: {t.text_disabled};
    border-color: {t.border};
}}
QWidget#editorRoot QComboBox::drop-down {{
    border: none;
    width: 22px;
    subcontrol-origin: padding;
    subcontrol-position: center right;
}}
QWidget#editorRoot QComboBox::down-arrow {{
    {arrow_down_rule}
}}
QWidget#editorRoot QComboBox QAbstractItemView {{
    background: {t.panel};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: {t.r_sm}px;
    padding: 4px;
    selection-background-color: {t.primary_soft_hex};
    selection-color: {t.text_primary};
}}
QWidget#editorRoot QAbstractSpinBox {{
    padding-right: 22px;
}}
QWidget#editorRoot QAbstractSpinBox::up-button,
QWidget#editorRoot QAbstractSpinBox::down-button {{
    subcontrol-origin: border;
    width: 18px;
    border: none;
    border-left: 1px solid {t.border};
    background: transparent;
}}
QWidget#editorRoot QAbstractSpinBox::up-button:hover,
QWidget#editorRoot QAbstractSpinBox::down-button:hover {{
    background: {t.surface};
}}
QWidget#editorRoot QAbstractSpinBox::up-arrow {{
    {arrow_up_rule}
}}
QWidget#editorRoot QAbstractSpinBox::down-arrow {{
    {arrow_down_sm}
}}

/* ================= SLIDER, PROGRESS, CHECKBOX, SCROLLBAR, SPLITTER ================= */
QWidget#editorRoot QSlider::groove:horizontal {{
    height: 4px;
    background: {t.surface};
    border-radius: 2px;
}}
QWidget#editorRoot QSlider::sub-page:horizontal {{
    background: {t.primary};
    border-radius: 2px;
}}
QWidget#editorRoot QSlider::handle:horizontal {{
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
    background: {t.text_primary};
    border: 2px solid {t.primary};
}}
QWidget#editorRoot QSlider::handle:horizontal:hover {{
    background: #FFFFFF;
    border-color: {t.primary_hover};
}}
QWidget#editorRoot QProgressBar {{
    background: {t.surface};
    border: 1px solid {t.border};
    border-radius: {t.r_xs}px;
    text-align: center;
    color: {t.text_primary};
    min-height: 10px;
    max-height: 14px;
    font-size: 10px;
}}
QWidget#editorRoot QProgressBar::chunk {{
    background: {t.primary};
    border-radius: 3px;
}}
QWidget#editorRoot QProgressBar[variant="success"]::chunk {{ background: {t.success}; }}
QWidget#editorRoot QProgressBar[variant="warning"]::chunk {{ background: {t.warning}; }}
QWidget#editorRoot QProgressBar[variant="error"]::chunk {{ background: {t.error}; }}

QWidget#editorRoot QCheckBox {{
    color: {t.text_primary};
    spacing: 6px;
    font-size: {t.fs_sm}px;
    background: transparent;
}}
QWidget#editorRoot QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border-radius: {t.r_xs}px;
    border: 1px solid {t.border_strong};
    background: {t.bg};
}}
QWidget#editorRoot QCheckBox::indicator:hover {{
    border-color: {t.primary};
}}
QWidget#editorRoot QCheckBox::indicator:checked {{
    background: {t.primary};
    border-color: {t.primary};
}}

QWidget#editorRoot QScrollArea {{
    background: transparent;
    border: none;
}}
QWidget#editorRoot QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 1px;
}}
QWidget#editorRoot QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 1px 2px;
}}
QWidget#editorRoot QScrollBar::handle:vertical,
QWidget#editorRoot QScrollBar::handle:horizontal {{
    background: {t.border_strong};
    border-radius: 4px;
    min-height: 24px;
    min-width: 24px;
}}
QWidget#editorRoot QScrollBar::handle:vertical:hover,
QWidget#editorRoot QScrollBar::handle:horizontal:hover {{
    background: {t.primary};
}}
QWidget#editorRoot QScrollBar::add-line,
QWidget#editorRoot QScrollBar::sub-line,
QWidget#editorRoot QScrollBar::add-page,
QWidget#editorRoot QScrollBar::sub-page {{
    background: none;
    border: none;
    width: 0px;
    height: 0px;
}}

QWidget#editorRoot QSplitter::handle {{
    background: {t.border};
}}
QWidget#editorRoot QSplitter::handle:horizontal {{
    width: 3px;
}}
QWidget#editorRoot QSplitter::handle:vertical {{
    height: 3px;
}}
QWidget#editorRoot QSplitter::handle:hover {{
    background: {t.primary};
}}

/* ================= CONTEXT MENU & DIALOG ================= */
QMenu#studioContextMenu {{
    background: {t.panel};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: {t.r_md}px;
    padding: 4px;
}}
QMenu#studioContextMenu::item {{
    padding: 6px 14px 6px 10px;
    border-radius: {t.r_xs}px;
    font-size: {t.fs_sm}px;
}}
QMenu#studioContextMenu::item:selected {{
    background: {t.primary_soft_hex};
    color: #FFFFFF;
}}
QMenu#studioContextMenu::item:disabled {{
    color: {t.text_disabled};
}}
QMenu#studioContextMenu::separator {{
    height: 1px;
    background: {t.border};
    margin: 4px 6px;
}}
QDialog#studioDialog {{
    background: {t.panel};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
}}
"""
