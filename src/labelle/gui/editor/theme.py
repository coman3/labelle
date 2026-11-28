"""A modern light/dark theme for the editor, built on Qt's Fusion style."""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QGuiApplication, QPalette
from PyQt6.QtWidgets import QApplication

from labelle.lib.constants import ICON_DIR


@dataclass(frozen=True)
class Theme:
    dark: bool
    window: str
    surface: str
    surface_alt: str
    border: str
    text: str
    text_muted: str
    accent: str
    accent_text: str
    canvas: str
    paper: str
    ink: str
    guide: str
    selection: str
    danger: str


LIGHT = Theme(
    dark=False,
    window="#eef0f4",
    surface="#ffffff",
    surface_alt="#f6f7fa",
    border="#d5d9e2",
    text="#1d2330",
    text_muted="#687085",
    accent="#4f5bd5",
    accent_text="#ffffff",
    canvas="#dfe3ea",
    paper="#ffffff",
    ink="#111111",
    guide="#e0368c",
    selection="#4f5bd5",
    danger="#d93838",
)

DARK = Theme(
    dark=True,
    window="#16181d",
    surface="#1f2229",
    surface_alt="#262a33",
    border="#343946",
    text="#e7e9ef",
    text_muted="#9097a8",
    accent="#7c86ff",
    accent_text="#0f1117",
    canvas="#0f1115",
    paper="#fbfbf8",
    ink="#111111",
    guide="#ff5fae",
    selection="#7c86ff",
    danger="#ff6464",
)


def system_prefers_dark() -> bool:
    hints = QGuiApplication.styleHints()
    if hints is not None:
        return hints.colorScheme() == Qt.ColorScheme.Dark
    return False


def _palette(t: Theme) -> QPalette:
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: t.window,
        QPalette.ColorRole.WindowText: t.text,
        QPalette.ColorRole.Base: t.surface,
        QPalette.ColorRole.AlternateBase: t.surface_alt,
        QPalette.ColorRole.ToolTipBase: t.surface,
        QPalette.ColorRole.ToolTipText: t.text,
        QPalette.ColorRole.Text: t.text,
        QPalette.ColorRole.Button: t.surface,
        QPalette.ColorRole.ButtonText: t.text,
        QPalette.ColorRole.Highlight: t.accent,
        QPalette.ColorRole.HighlightedText: t.accent_text,
        QPalette.ColorRole.PlaceholderText: t.text_muted,
        QPalette.ColorRole.Link: t.accent,
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.WindowText,
    ):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(t.text_muted))
    return p


def stylesheet(t: Theme) -> str:
    chevron = (
        ICON_DIR / f"chevron-down-{'dark' if t.dark else 'light'}.svg"
    ).as_posix()
    return f"""
    QMainWindow, QDialog {{ background: {t.window}; }}
    QToolTip {{
        background: {t.surface}; color: {t.text}; border: 1px solid {t.border};
        padding: 4px 6px; border-radius: 6px;
    }}
    QToolBar {{
        background: {t.surface}; border: none; border-bottom: 1px solid {t.border};
        padding: 6px 8px; spacing: 4px;
    }}
    QToolBar::separator {{ background: {t.border}; width: 1px; margin: 4px 6px; }}
    QToolButton {{
        border: 1px solid transparent; border-radius: 8px; padding: 5px;
        color: {t.text};
    }}
    QToolButton:hover {{ background: {t.surface_alt}; border-color: {t.border}; }}
    QToolButton:checked {{ background: {t.surface_alt}; border-color: {t.accent}; }}
    QToolButton:disabled {{ color: {t.text_muted}; }}
    QPushButton {{
        background: {t.surface}; color: {t.text}; border: 1px solid {t.border};
        border-radius: 8px; padding: 6px 12px;
    }}
    QPushButton:hover {{ border-color: {t.accent}; }}
    QPushButton:checked {{ background: {t.accent}; color: {t.accent_text}; }}
    QPushButton:disabled {{ color: {t.text_muted}; }}
    QPushButton#accent {{
        background: {t.accent}; color: {t.accent_text}; border: none;
        font-weight: 600; padding: 8px 18px;
    }}
    QPushButton#accent:hover {{ background: {QColor(t.accent).lighter(110).name()}; }}
    QPushButton#accent:disabled {{
        background: {t.border}; color: {t.text_muted};
    }}
    QDockWidget {{ color: {t.text_muted}; font-weight: 600; }}
    QDockWidget::title {{
        background: {t.surface}; padding: 8px 12px; border-bottom: 1px solid {t.border};
        text-transform: uppercase;
    }}
    QDockWidget > QWidget {{ background: {t.surface}; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{
        background: {t.surface}; border: none;
    }}
    QTabWidget::pane {{ border: none; background: {t.surface}; }}
    QTabBar::tab {{
        background: transparent; color: {t.text_muted}; padding: 8px 14px;
        border-bottom: 2px solid transparent; font-weight: 600;
    }}
    QTabBar::tab:selected {{ color: {t.text}; border-bottom-color: {t.accent}; }}
    QGroupBox {{
        border: 1px solid {t.border}; border-radius: 10px; margin-top: 14px;
        padding: 10px 8px 8px 8px; background: {t.surface_alt};
    }}
    QGroupBox::title {{
        subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {t.text_muted};
        font-weight: 600;
    }}
    QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
        background: {t.surface}; color: {t.text}; border: 1px solid {t.border};
        border-radius: 6px; padding: 4px 6px; selection-background-color: {t.accent};
    }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox::down-arrow {{ image: url({chevron}); width: 12px; height: 12px; }}
    QSpinBox::up-button, QSpinBox::down-button,
    QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
        border: none; width: 16px; background: transparent;
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
    QComboBox:focus {{ border-color: {t.accent}; }}
    QListWidget {{
        background: {t.surface}; border: 1px solid {t.border}; border-radius: 8px;
        padding: 4px;
    }}
    QListWidget::item {{ padding: 6px; border-radius: 6px; }}
    QListWidget::item:selected {{ background: {t.accent}; color: {t.accent_text}; }}
    QStatusBar {{
        background: {t.surface}; color: {t.text_muted};
        border-top: 1px solid {t.border};
    }}
    QStatusBar QLabel {{ color: {t.text_muted}; padding: 0 8px; }}
    QLabel#hint {{ color: {t.text_muted}; }}
    QLabel#chip {{
        border-radius: 9px; padding: 2px 10px; background: {t.surface_alt};
        border: 1px solid {t.border}; color: {t.text};
    }}
    QLabel#chip[state="ok"] {{ border-color: #2fa36b; color: #2fa36b; }}
    QLabel#chip[state="warn"] {{ border-color: #d99a1e; color: #d99a1e; }}
    QLabel#chip[state="error"] {{ border-color: {t.danger}; color: {t.danger}; }}
    QMenu {{
        background: {t.surface}; color: {t.text}; border: 1px solid {t.border};
        border-radius: 8px; padding: 4px;
    }}
    QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {t.accent}; color: {t.accent_text}; }}
    QMenuBar {{ background: {t.surface}; color: {t.text}; }}
    QMenuBar::item:selected {{ background: {t.surface_alt}; border-radius: 6px; }}
    QGraphicsView {{ border: none; background: {t.canvas}; }}
    """


_current: Theme = LIGHT


def current() -> Theme:
    return _current


def apply(app: QApplication, dark: bool | None = None) -> Theme:
    global _current
    if dark is None:
        dark = system_prefers_dark()
    _current = DARK if dark else LIGHT
    app.setStyle("Fusion")
    app.setPalette(_palette(_current))
    app.setStyleSheet(stylesheet(_current))
    return _current
