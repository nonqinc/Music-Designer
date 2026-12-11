"""色・スタイル。"""
from PySide6.QtGui import QColor

TRACK_COLORS = ["#4F8CFF", "#FF7A59", "#2BB673", "#B07CFF", "#F5B700", "#00B8D9",
                "#FF5C8A", "#8BC34A", "#FF9800", "#7E8CE0", "#26A69A", "#E57373"]


def track_color(i: int) -> QColor:
    return QColor(TRACK_COLORS[i % len(TRACK_COLORS)])


BG = "#1E2128"
PANEL = "#262A33"
PANEL2 = "#2E333D"
TEXT = "#E8EAED"
SUB = "#9AA0A6"
ACCENT = "#4F8CFF"

STYLESHEET = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-family: "Yu Gothic UI", "Meiryo", "Noto Sans CJK JP", sans-serif; font-size: 10pt; }}
QToolBar {{ background: {PANEL}; border: none; spacing: 4px; padding: 4px; }}
QToolButton {{ background: transparent; border-radius: 6px; padding: 4px 8px; color: {TEXT}; }}
QToolButton:hover {{ background: {PANEL2}; }}
QToolButton:checked {{ background: {ACCENT}; color: white; }}
QPushButton {{ background: {PANEL2}; border: 1px solid #3A404C; border-radius: 6px; padding: 5px 10px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: white; }}
QPushButton:disabled {{ color: #5F6570; }}
QPushButton#big {{ font-size: 12pt; padding: 8px 16px; }}
QPushButton#play {{ background: #2BB673; border-color: #2BB673; color: white; font-weight: bold; }}
QPushButton#stop {{ background: #E5484D; border-color: #E5484D; color: white; font-weight: bold; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {PANEL2}; border: 1px solid #3A404C; border-radius: 5px; padding: 3px 6px; }}
QComboBox QAbstractItemView {{ background: {PANEL2}; selection-background-color: {ACCENT}; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: {PANEL}; padding: 8px 18px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {PANEL2}; color: white; }}
QSlider::groove:horizontal {{ height: 4px; background: #3A404C; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {TEXT}; width: 12px; margin: -5px 0; border-radius: 6px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QScrollBar:vertical, QScrollBar:horizontal {{ background: {BG}; width: 12px; height: 12px; }}
QScrollBar::handle {{ background: #4A505C; border-radius: 5px; min-height: 30px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QListWidget {{ background: {PANEL}; border: none; }}
QListWidget::item:selected {{ background: {ACCENT}; }}
QStatusBar {{ background: {PANEL}; color: {SUB}; }}
QMenuBar {{ background: {PANEL}; }}
QMenuBar::item:selected, QMenu::item:selected {{ background: {ACCENT}; }}
QMenu {{ background: {PANEL2}; border: 1px solid #3A404C; }}
QGroupBox {{ border: 1px solid #3A404C; border-radius: 6px; margin-top: 14px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {SUB}; }}
QProgressBar {{ background: {PANEL2}; border: none; border-radius: 4px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QLabel#hint {{ color: {SUB}; }}
"""
