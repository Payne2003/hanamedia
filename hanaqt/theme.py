"""Bảng màu + QSS cho giao diện native HANA MEDIA (concept tối navy/tím, có bản sáng)."""

DARK = dict(
    bg="#101114", side="#14161B", panel="#181A20", panel2="#20232B", border="#2A2D35", border2="#363B47",
    text="#F1F3F5", muted="#A0A7B4", faint="#687082", input="#13151B",
    accent="#6366F1", accent_hover="#818CF8", accent_text="#FFFFFF", accent_fg="#A5B4FC",
    accent_soft="#1E2040", accent_line="#4F46E5",
    success="#22C55E", success_soft="#10291B", success_line="#1E6B3A",
    warn="#F59E0B", warn_soft="#2D220D", warn_line="#8A5A10",
    danger="#EF4444", danger_soft="#2D1418", danger_line="#8A242B",
    info="#3B82F6", info_soft="#12213D", info_line="#2563EB",
)
LIGHT = dict(
    bg="#f3f5fa", side="#ffffff", panel="#ffffff", panel2="#f7f8fc", border="#e2e5ef", border2="#d3d7e4",
    text="#141827", muted="#5f6680", faint="#9aa0b5", input="#ffffff",
    accent="#6d4fe0", accent_hover="#7b60e6", accent_text="#ffffff", accent_fg="#5b3fd0",
    accent_soft="#efebff", accent_line="#cfc3fb",
    success="#0f9e74", success_soft="#e4f7f0", success_line="#a8e3cf",
    warn="#a86b00", warn_soft="#fdf3dc", warn_line="#efd391",
    danger="#d23a52", danger_soft="#fde8eb", danger_line="#f2b5bf",
    info="#2f6fd6", info_soft="#e7f0fd", info_line="#b5cdf3",
)

KINDS = ("ok", "warn", "danger", "info", "accent", "muted")


def palette(name):
    return LIGHT if name == "light" else DARK


def kind_colors(c, kind):
    return {
        "ok": (c["success"], c["success_soft"], c["success_line"]),
        "warn": (c["warn"], c["warn_soft"], c["warn_line"]),
        "danger": (c["danger"], c["danger_soft"], c["danger_line"]),
        "info": (c["info"], c["info_soft"], c["info_line"]),
        "accent": (c["accent_fg"], c["accent_soft"], c["accent_line"]),
    }.get(kind, (c["muted"], c["panel2"], c["border2"]))


def arrow_file(direction, color):
    """Lưu mũi tên (PNG) vào thư mục tạm để QSS dùng làm image: url(...)."""
    import os
    import tempfile
    from . import icons
    folder = os.path.join(tempfile.gettempdir(), "hanamedia-qss")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"chevron-{direction}-{color.lstrip('#')}.png")
    if not os.path.exists(path):
        icons.pixmap("chevron-" + direction, color, 12, 2.0).save(path, "PNG")
    return path.replace("\\", "/")


def stylesheet(name="dark"):
    c = palette(name)
    try:
        down, up = arrow_file("down", c["muted"]), arrow_file("up", c["muted"])
    except Exception:  # không có QApplication (test thuần) → bỏ ảnh mũi tên
        down = up = ""
    pills = "\n".join(
        f'QLabel#pill[kind="{k}"] {{ color: {fg}; background: {bg}; border: 1px solid {line}; }}\n'
        f'QFrame#note[kind="{k}"] {{ background: {bg}; border: 1px solid {line}; }}'
        for k in KINDS for fg, bg, line in [kind_colors(c, k)])
    return f"""
QWidget {{ color: {c['text']}; font-size: 13px; }}
QMainWindow, QDialog, QMessageBox, QInputDialog, QStackedWidget, QAbstractScrollArea {{ background: {c['bg']}; }}
QWidget#body, QWidget#pageInner {{ background: {c['bg']}; }}
QFrame#section QStackedWidget, QFrame#card QStackedWidget {{ background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QAbstractItemView {{ background: {c['panel']}; selection-background-color: {c['accent_soft']}; selection-color: {c['text']}; outline: 0; }}
QMenu, QToolTip {{ background: {c['panel']}; color: {c['text']}; border: 1px solid {c['border2']}; padding: 4px; }}
QMenu::item {{ padding: 6px 14px; border-radius: 5px; }}
QMenu::item:selected {{ background: {c['accent_soft']}; }}
QLabel {{ background: transparent; }}

/* ---------- thanh bên ---------- */
QFrame#sidebar {{ background: {c['side']}; border-right: 1px solid {c['border']}; }}
QLabel#brand {{ font-size: 19px; font-weight: 800; letter-spacing: 0.5px; }}
QLabel#brandSub {{ color: {c['muted']}; font-size: 10px; letter-spacing: 2px; }}
QLabel#navSection {{ color: {c['muted']}; font-size: 10px; font-weight: 700; letter-spacing: 2px; padding: 18px 10px 2px 10px; }}
QFrame#sidebar QPushButton#nav {{ text-align: left; padding: 12px 14px; border: 1px solid transparent; border-radius: 9px;
    background: transparent; color: {c['text']}; font-size: 14px; font-weight: 600; }}
QFrame#sidebar QPushButton#nav:hover:!checked {{ background: {c['panel2']}; }}
QFrame#sidebar QPushButton#nav:checked {{ background: {c['accent_soft']}; border-color: {c['accent_line']}; color: {c['text']};
    border-left: 3px solid {c['accent']}; padding-left: 12px; }}
QLabel#navBadge {{ background: {c['accent_soft']}; color: {c['accent_fg']}; border-radius: 8px; padding: 1px 7px; font-size: 11px; font-weight: 700; }}
QFrame#sideFoot {{ border-top: 1px solid {c['border']}; }}
QLabel#statusDot {{ color: {c['success']}; font-weight: 600; }}
QLabel#statusDot[off="true"] {{ color: {c['danger']}; }}
QLabel#avatar {{ background: {c['accent_soft']}; color: {c['accent_fg']}; border-radius: 9px; font-weight: 800; font-size: 14px; }}
QLabel#userName {{ font-weight: 700; }}

/* ---------- thanh trên ---------- */
QFrame#topbar {{ background: {c['bg']}; border-bottom: 1px solid {c['border']}; }}
QLabel#crumb {{ color: {c['muted']}; }}
QLabel#crumbNow {{ font-weight: 700; }}
QToolButton#topIcon {{ background: transparent; border: 0; border-radius: 7px; padding: 5px; }}
QToolButton#topIcon:hover {{ background: {c['panel2']}; }}

/* ---------- tiêu đề trang ---------- */
QLabel#eyebrow {{ color: {c['accent_fg']}; font-size: 10px; font-weight: 800; letter-spacing: 2px; }}
QLabel#pageTitle {{ font-size: 28px; font-weight: 800; }}
QLabel#pageSub {{ color: {c['muted']}; font-size: 13px; }}

/* ---------- thẻ ---------- */
QFrame.card, QFrame#card, QFrame#section {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QFrame#stat {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QFrame#jobCard {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 14px; }}
QLabel#refThumb {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 6px; }}
QFrame#jobCard:hover {{ border-color: {c['accent_line']}; }}
QPushButton#chip {{ background: {c['panel']}; color: {c['muted']}; border: 1px solid {c['border2']}; border-radius: 13px;
    padding: 4px 12px; font-size: 12px; font-weight: 600; min-height: 16px; }}
QPushButton#chip:hover {{ color: {c['text']}; }}
QPushButton#chip:checked {{ background: {c['accent_soft']}; color: {c['accent_fg']}; border-color: {c['accent_line']}; }}
QFrame#dropZone {{ background: {c['accent_soft']}; border: 1px dashed {c['accent_line']}; border-radius: 10px; }}
QFrame#dropZone:hover {{ border-color: {c['accent']}; }}
QFrame#sceneRow {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 10px; }}
QFrame#subnav {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QLabel#navCaption {{ color: {c['muted']}; font-size: 10px; font-weight: 800; letter-spacing: 2px; }}
QPushButton#subnavItem {{ text-align: left; padding: 9px 10px; border: 1px solid transparent; border-radius: 8px;
    background: transparent; color: {c['text']}; font-size: 12px; font-weight: 600; }}
QPushButton#subnavItem:hover:!checked {{ background: {c['panel2']}; }}
QPushButton#subnavItem:checked {{ background: {c['accent_soft']}; border-color: {c['accent_line']}; border-left: 3px solid {c['accent']}; }}
QLabel#strong {{ font-weight: 700; }}
QDialog#supportDialog {{ background: {c['panel']}; }}
QFrame#bubbleBot {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 10px; }}
QFrame#bubbleUser {{ background: {c['accent_soft']}; border: 1px solid {c['accent_line']}; border-radius: 10px; }}
QFrame#themeCard {{ border: 1px solid {c['border2']}; border-radius: 10px; }}
QFrame#themeCard[current="true"] {{ border: 2px solid {c['accent']}; }}
QLabel#sceneNo {{ color: {c['accent_fg']}; font-size: 15px; font-weight: 800; }}
QLabel#bigPct {{ color: {c['accent_fg']}; font-size: 30px; font-weight: 800; }}
QFrame#refTile {{ background: transparent; border: 1px solid {c['border']}; border-radius: 10px; }}
QPushButton#addTile {{ background: {c['accent_soft']}; border: 1px dashed {c['accent_line']}; border-radius: 10px;
    color: {c['text']}; font-weight: 600; }}
QToolButton#refRemove {{ background: rgba(20, 22, 35, 180); border: 0; border-radius: 11px; padding: 4px; }}
QToolButton#viewToggle {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 8px; padding: 6px; }}
QToolButton#viewToggle:checked {{ background: {c['accent_soft']}; border-color: {c['accent_line']}; }}
QToolButton#topIcon::menu-indicator {{ image: none; width: 0; }}
QPushButton[small="true"] {{ padding: 4px 10px; font-size: 12px; }}
QFrame#tile {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 10px; }}
QFrame#tile[selected="true"] {{ border-color: {c['accent_line']}; background: {c['accent_soft']}; }}
QLabel#statIcon {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 10px; }}
QLabel#statLabel {{ color: {c['muted']}; font-size: 12px; }}
QLabel#statValue {{ font-size: 24px; font-weight: 800; }}
QLabel#statSub {{ color: {c['muted']}; font-size: 11px; }}
QLabel#h1 {{ font-size: 20px; font-weight: 800; }}
QLabel#h2 {{ font-size: 18px; font-weight: 800; }}
QLabel#h3 {{ font-size: 13px; font-weight: 700; }}
QLabel#fieldLabel {{ font-size: 12px; font-weight: 600; }}
QLabel#groupLabel {{ color: {c['muted']}; font-size: 10px; font-weight: 800; letter-spacing: 2px; }}
QLabel#muted, QLabel[muted="true"] {{ color: {c['muted']}; }}
QLabel#small {{ color: {c['muted']}; font-size: 11px; }}
QLabel#error {{ color: {c['danger']}; }}
QLabel#ok {{ color: {c['success']}; }}
QLabel#pill {{ border-radius: 10px; padding: 2px 9px; font-size: 11px; font-weight: 700; }}
QFrame#note {{ border-radius: 9px; }}
QLabel#kv {{ color: {c['muted']}; }}
QLabel#kvValue {{ font-weight: 600; }}
QFrame#hline {{ background: {c['border']}; max-height: 1px; min-height: 1px; border: 0; }}
{pills}

/* ---------- nút ---------- */
QPushButton {{ background: {c['panel']}; border: 1px solid {c['border2']}; border-radius: 8px; padding: 7px 13px; font-weight: 600; }}
QPushButton:hover {{ border-color: {c['accent_line']}; background: {c['panel2']}; }}
QPushButton:disabled {{ color: {c['faint']}; border-color: {c['border']}; background: {c['panel']}; }}
QPushButton[primary="true"] {{ background: {c['accent']}; border-color: {c['accent']}; color: {c['accent_text']}; }}
QPushButton[primary="true"]:hover {{ background: {c['accent_hover']}; }}
QPushButton[primary="true"]:disabled {{ background: {c['accent_soft']}; border-color: {c['accent_line']}; color: {c['muted']}; }}
QPushButton[danger="true"] {{ color: {c['danger']}; border-color: {c['danger_line']}; }}
QPushButton[ghost="true"] {{ background: transparent; border-color: transparent; color: {c['muted']}; }}
QPushButton[tab="true"] {{ padding: 5px 10px; }}
QPushButton[tab="true"]:checked {{ background: {c['accent_soft']}; color: {c['accent_fg']}; border-color: {c['accent_line']}; }}
QFrame#segmented {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 10px; }}
QFrame#segmented QPushButton {{ background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 6px 14px;
    color: {c['muted']}; font-weight: 600; }}
QFrame#segmented QPushButton:hover:!checked {{ color: {c['text']}; }}
QFrame#segmented QPushButton:checked {{ background: {c['accent_soft']}; border-color: {c['accent_line']}; color: {c['accent_fg']}; }}

/* ---------- ô nhập ---------- */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {c['input']}; border: 1px solid {c['border']}; border-radius: 8px; padding: 7px 10px;
    selection-background-color: {c['accent']}; selection-color: {c['accent_text']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {c['accent_line']}; }}
QLineEdit:disabled, QComboBox:disabled, QPlainTextEdit:disabled {{ color: {c['faint']}; }}
QComboBox::drop-down {{ border: 0; width: 24px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url("{down}"); width: 11px; height: 11px; }}
QAbstractSpinBox {{ padding-right: 24px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border; width: 20px; border: 0;
    border-left: 1px solid {c['border']}; background: transparent; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 8px; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 8px; border-top: 1px solid {c['border']}; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {c['panel2']}; }}
QAbstractSpinBox::up-arrow {{ image: url("{up}"); width: 9px; height: 9px; }}
QAbstractSpinBox::down-arrow {{ image: url("{down}"); width: 9px; height: 9px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::down-arrow:disabled {{ image: none; }}
QFrame#compose QLineEdit, QFrame#compose QComboBox, QFrame#compose QAbstractSpinBox {{ padding: 5px 9px; font-size: 12px; }}
QFrame#compose QPlainTextEdit {{ padding: 6px 9px; font-size: 12px; }}
QFrame#compose QLabel#fieldLabel {{ font-size: 11px; font-weight: 500; }}
QFrame#compose QAbstractSpinBox {{ padding-right: 24px; }}
QComboBox QAbstractItemView {{ border: 1px solid {c['border2']}; padding: 4px; }}
QPlainTextEdit#log {{ font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace; font-size: 12px;
    background: {c['input']}; }}

/* ---------- bảng ---------- */
QTableWidget, QTreeWidget, QListWidget {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 10px;
    gridline-color: transparent; alternate-background-color: {c['panel']}; }}
QTableWidget::item, QTreeWidget::item {{ padding: 8px 6px; border-bottom: 1px solid {c['border']}; }}
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {{ background: {c['accent_soft']}; color: {c['text']}; }}
QListWidget::item {{ padding: 7px 6px; border-radius: 6px; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {c['panel2']}; color: {c['muted']}; border: 0; border-bottom: 1px solid {c['border']};
    padding: 8px 6px; font-size: 10px; font-weight: 800; }}
QTableCornerButton::section {{ background: {c['panel2']}; border: 0; }}

/* ---------- tab, thanh cuộn, tiến độ ---------- */
QTabWidget::pane {{ border: 1px solid {c['border']}; border-radius: 10px; top: -1px; background: {c['panel']}; }}
QTabBar {{ background: {c['bg']}; qproperty-drawBase: 0; }}
QTabBar::tab {{ background: {c['panel']}; color: {c['muted']}; padding: 8px 14px; border: 1px solid {c['border']};
    border-bottom: 0; border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 3px; font-weight: 600; }}
QTabBar::tab:selected {{ background: {c['panel2']}; color: {c['text']}; border-color: {c['accent_line']}; border-bottom: 2px solid {c['accent']}; }}
QTabBar::tab:hover:!selected {{ color: {c['text']}; background: {c['panel2']}; }}
QScrollBar:vertical {{ background: {c['bg']}; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['border2']}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: {c['bg']}; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {c['border2']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: 0; width: 0; height: 0; }}
QProgressBar {{ background: {c['panel2']}; border: 0; border-radius: 3px; text-align: center; max-height: 6px; min-height: 6px; color: transparent; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 3px; }}
QProgressBar[kind="ok"]::chunk {{ background: {c['success']}; }}
QProgressBar[kind="warn"]::chunk {{ background: {c['warn']}; }}
QProgressBar[kind="danger"]::chunk {{ background: {c['danger']}; }}
QGroupBox {{ border: 1px solid {c['border']}; border-radius: 10px; margin-top: 14px; padding: 10px; background: {c['panel']}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {c['muted']}; }}
QScrollArea {{ border: 0; background: {c['bg']}; }}
QSlider::groove:horizontal {{ height: 5px; background: {c['panel2']}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {c['accent']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {c['accent_fg']}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}

/* ---------- banner, toast ---------- */
QFrame#banner {{ background: {c['warn_soft']}; border: 1px solid {c['warn_line']}; border-radius: 9px; }}
QFrame#toast {{ background: {c['panel']}; border: 1px solid {c['success_line']}; border-radius: 10px; }}
QFrame#toast[error="true"] {{ border-color: {c['danger_line']}; }}
QCheckBox, QRadioButton {{ background: transparent; spacing: 7px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 15px; height: 15px; border: 1px solid {c['border2']}; background: {c['input']}; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator {{ border-radius: 4px; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ border-color: {c['border']}; }}
"""
