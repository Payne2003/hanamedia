"""Bảng màu Qt (QSS) theo cùng tông với web/style.css; có sáng/tối theo state.theme."""

DARK = dict(bg="#0b0c16", panel="#111322", panel2="#171a2c", border="#272b43", text="#edf0fa", muted="#858ba7",
            accent="#a47cff", accent_text="#0b0c16", success="#32d4a0", danger="#ff8595", warn="#ffcc66", input="#0d0f1c")
LIGHT = dict(bg="#f4f5fa", panel="#ffffff", panel2="#f9f9fd", border="#d9dbe7", text="#151826", muted="#5d6178",
             accent="#6b4fe0", accent_text="#ffffff", success="#0f9e74", danger="#d23a52", warn="#a86b00", input="#ffffff")


def palette(name):
    return LIGHT if name == "light" else DARK


def stylesheet(name="dark"):
    c = palette(name)
    return f"""
QWidget {{ color: {c['text']}; font-size: 13px; }}
QMainWindow, QDialog, QMessageBox, QInputDialog, QStackedWidget, QAbstractScrollArea {{ background: {c['bg']}; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QAbstractItemView {{ background: {c['panel']}; selection-background-color: {c['accent']}; selection-color: {c['accent_text']}; }}
QMenu, QToolTip {{ background: {c['panel']}; color: {c['text']}; border: 1px solid {c['border']}; }}
QFrame#sidebar {{ background: {c['panel']}; border-right: 1px solid {c['border']}; }}
QFrame#sidebar QPushButton {{ text-align: left; padding: 9px 12px; border: 0; border-radius: 8px; background: transparent; color: {c['muted']}; }}
QFrame#sidebar QPushButton:checked {{ background: {c['accent']}; color: {c['accent_text']}; font-weight: 600; }}
QFrame#sidebar QPushButton:hover:!checked {{ background: {c['panel2']}; color: {c['text']}; }}
QLabel#brand {{ font-size: 16px; font-weight: 700; padding: 8px 6px 14px 6px; background: transparent; }}
QFrame.card, QFrame#card {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QLabel {{ background: transparent; }}
QLabel#h1 {{ font-size: 18px; font-weight: 700; }}
QLabel#h2 {{ font-size: 15px; font-weight: 700; }}
QLabel#muted, QLabel[muted="true"] {{ color: {c['muted']}; }}
QLabel#error {{ color: {c['danger']}; }}
QLabel#ok {{ color: {c['success']}; }}
QPushButton {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 7px; padding: 6px 12px; }}
QPushButton:hover {{ border-color: {c['accent']}; }}
QPushButton:disabled {{ color: {c['muted']}; border-color: {c['border']}; }}
QPushButton[primary="true"] {{ background: {c['accent']}; border-color: {c['accent']}; color: {c['accent_text']}; font-weight: 600; }}
QPushButton[danger="true"] {{ color: {c['danger']}; border-color: {c['danger']}; }}
QPushButton[tab="true"] {{ padding: 5px 10px; }}
QPushButton[tab="true"]:checked {{ background: {c['panel2']}; color: {c['success']}; border-color: {c['success']}; }}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {c['input']}; border: 1px solid {c['border']}; border-radius: 7px; padding: 5px 7px;
    selection-background-color: {c['accent']}; selection-color: {c['accent_text']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus {{ border-color: {c['accent']}; }}
QTableWidget, QTreeWidget, QListWidget {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 8px;
    gridline-color: {c['border']}; alternate-background-color: {c['panel2']}; }}
QHeaderView::section {{ background: {c['panel2']}; color: {c['muted']}; border: 0; border-bottom: 1px solid {c['border']}; padding: 6px; }}
QTabWidget::pane {{ border: 1px solid {c['border']}; border-radius: 8px; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {c['muted']}; padding: 7px 12px; border: 0; }}
QTabBar::tab:selected {{ color: {c['text']}; border-bottom: 2px solid {c['accent']}; }}
QProgressBar {{ background: {c['input']}; border: 1px solid {c['border']}; border-radius: 6px; text-align: center; height: 14px; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 5px; }}
QGroupBox {{ border: 1px solid {c['border']}; border-radius: 10px; margin-top: 14px; padding: 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {c['muted']}; }}
QScrollArea {{ border: 0; }}
QFrame#banner {{ background: {c['panel2']}; border: 1px solid {c['warn']}; border-radius: 8px; }}
QFrame#toast {{ background: {c['panel']}; border: 1px solid {c['success']}; border-radius: 10px; }}
QFrame#toast[error="true"] {{ border-color: {c['danger']}; }}
QCheckBox, QRadioButton {{ background: transparent; spacing: 6px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {c['muted']}; background: {c['input']}; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator {{ border-radius: 3px; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ border-color: {c['border']}; }}
"""
