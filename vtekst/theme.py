"""The look: colors, fonts, icons and the style sheet of the window.

The direction: a quiet, precise interface, like office stationery. All surfaces are
neutral graphite, the only accent is a yellow marker on the main action. The color lives
in the transcript itself: every speaker has a mark of their own in the margin.

All gaps and sizes are multiples of 4 pixels.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .paths import tmp_dir

ASSETS = Path(__file__).resolve().parent / "assets"

FONT_UI = "IBM Plex Sans"
FONT_MONO = "IBM Plex Mono"
UI_FALLBACK = "Segoe UI"
MONO_FALLBACK = "Consolas"


@dataclass(frozen=True)
class Palette:
    dark: bool
    page: str  # the background of the area with the text
    sidebar: str  # the side panel
    card: str  # the sheet with the transcript, pop-up menus
    control: str  # fields and drop-down lists
    raised: str  # the chosen row, hover
    raised_hover: str
    text: str
    secondary: str
    muted: str
    hairline: str
    hairline_strong: str
    accent: str  # the fill of the main button
    accent_hover: str
    accent_pressed: str
    on_accent: str
    accent_ink: str  # the accent as a line or a frame, with contrast to the background
    negative: str
    selection: str
    speakers: tuple[str, ...]


DARK = Palette(
    dark=True,
    page="#141415",
    sidebar="#0f0f10",
    card="#19191b",
    control="#19191b",
    raised="#232325",
    raised_hover="#2b2b2e",
    text="#ededed",
    secondary="#a1a1a6",
    muted="#85858b",
    hairline="rgba(237, 237, 237, 0.08)",
    hairline_strong="rgba(237, 237, 237, 0.16)",
    accent="#f2c94c",
    accent_hover="#f5d36b",
    accent_pressed="#dbb43a",
    on_accent="#171717",
    accent_ink="#f2c94c",
    negative="#e5484d",
    selection="rgba(242, 201, 76, 0.30)",
    speakers=(
        "#e2b340", "#5b9bd5", "#5fb58a", "#e0715a", "#a78bda",
        "#4fb3b8", "#d98bb5", "#b8946a", "#9db04f", "#8e99a8",
    ),
)

LIGHT = Palette(
    dark=False,
    page="#fafafa",
    sidebar="#f4f4f5",
    card="#ffffff",
    control="#ffffff",
    raised="#e9e9eb",
    raised_hover="#e1e1e4",
    text="#171717",
    secondary="#525252",
    muted="#6b6b6b",
    hairline="rgba(23, 23, 23, 0.08)",
    hairline_strong="rgba(23, 23, 23, 0.18)",
    accent="#f2c94c",
    accent_hover="#eabf3d",
    accent_pressed="#d9ae2b",
    on_accent="#171717",
    accent_ink="#8a6100",
    negative="#c81e1e",
    selection="rgba(242, 201, 76, 0.45)",
    speakers=(
        "#b8860b", "#2f6db5", "#2e8b57", "#c4472d", "#7a5bc0",
        "#1f8a8f", "#b8548a", "#8a6a3d", "#6e8420", "#5f6b7a",
    ),
)


def speaker_color(palette: Palette, speaker: int) -> str:
    return palette.speakers[speaker % len(palette.speakers)]


def load_fonts() -> None:
    for file in sorted((ASSETS / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(file))


def ui_font(size: int = 14, weight: int = 400) -> QFont:
    font = QFont()
    font.setFamilies([FONT_UI, UI_FALLBACK])
    font.setPixelSize(size)
    font.setWeight(QFont.Weight(weight))
    return font


def mono_font(size: int = 12, weight: int = 400) -> QFont:
    font = QFont()
    font.setFamilies([FONT_MONO, MONO_FALLBACK])
    font.setPixelSize(size)
    font.setWeight(QFont.Weight(weight))
    return font


# --------------------------------------------------------------------------- #
# Icons: one set (Lucide), one size, one line width
# --------------------------------------------------------------------------- #


def _svg(name: str, color: str, stroke: float = 1.5) -> bytes:
    text = (ASSETS / "icons" / f"{name}.svg").read_text(encoding="utf-8")
    text = text.replace('stroke="currentColor"', f'stroke="{color}"')
    text = text.replace('stroke-width="2"', f'stroke-width="{stroke}"')
    return text.encode("utf-8")


def pixmap(name: str, color: str, size: int = 16, ratio: float = 2.0, stroke: float = 1.5) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(_svg(name, color, stroke)))
    image = QImage(int(size * ratio), int(size * ratio), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, size * ratio, size * ratio))
    painter.end()
    result = QPixmap.fromImage(image)
    result.setDevicePixelRatio(ratio)
    return result


def icon(name: str, color: str, size: int = 16, disabled: str | None = None) -> QIcon:
    result = QIcon()
    for ratio in (1.0, 2.0, 3.0):
        result.addPixmap(pixmap(name, color, size, ratio))
        if disabled:
            result.addPixmap(pixmap(name, disabled, size, ratio), QIcon.Mode.Disabled)
    return result


def _themed_file(name: str, color: str, tag: str, stroke: float = 1.5) -> str:
    """An icon for the style sheet: a file in the right color, a path with forward slashes."""
    folder = tmp_dir() / "theme"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}-{tag}.svg"
    data = _svg(name, color, stroke)
    if not path.is_file() or path.read_bytes() != data:
        path.write_bytes(data)
    return path.as_posix()


_MARK = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect x="4" y="4" width="56" height="56" rx="14" fill="{bg}"/>
<rect x="15" y="17" width="6" height="30" rx="3" fill="{tick}"/>
<rect x="28" y="19" width="22" height="5" rx="2.5" fill="{line}"/>
<rect x="28" y="29.5" width="16" height="5" rx="2.5" fill="{line}"/>
<rect x="28" y="40" width="22" height="5" rx="2.5" fill="{line}"/>
</svg>"""


def mark_pixmap(size: int, ratio: float = 2.0) -> QPixmap:
    """The logo of the program: a margin with the mark of a speaker and lines of text."""
    svg = _MARK.format(bg="#19191b", tick="#f2c94c", line="#ededed")
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    image = QImage(int(size * ratio), int(size * ratio), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, size * ratio, size * ratio))
    painter.end()
    result = QPixmap.fromImage(image)
    result.setDevicePixelRatio(ratio)
    return result


def app_icon() -> QIcon:
    result = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        result.addPixmap(mark_pixmap(size, 1.0))
    return result


def write_ico(path: Path) -> bool:
    """Saves the logo as .ico, for the item in the right-click menu."""
    return mark_pixmap(256, 1.0).toImage().save(str(path), "ICO")


# --------------------------------------------------------------------------- #
# The style sheet
# --------------------------------------------------------------------------- #


def stylesheet(p: Palette) -> str:
    chevron = _themed_file("chevron-down", p.muted, "dark" if p.dark else "light")
    check = _themed_file("check", p.on_accent, "on-accent", stroke=2.5)
    ui = f'"{FONT_UI}", "{UI_FALLBACK}"'
    mono = f'"{FONT_MONO}", "{MONO_FALLBACK}"'
    return f"""
* {{
    font-family: {ui};
    font-size: 14px;
    color: {p.text};
    outline: none;
}}
QMainWindow, #content {{ background: {p.page}; }}
#sidebar {{ background: {p.sidebar}; border-right: 1px solid {p.hairline}; }}
QLabel {{ background: transparent; }}

QLabel[role="wordmark"] {{ font-size: 16px; font-weight: 600; }}
QLabel[role="title"] {{ font-size: 20px; font-weight: 500; }}
QLabel[role="section"] {{ font-size: 13px; color: {p.secondary}; }}
QLabel[role="label"] {{ color: {p.secondary}; }}
QLabel[role="secondary"] {{ color: {p.secondary}; }}
QLabel[role="muted"] {{ font-size: 13px; color: {p.muted}; }}
QLabel[role="meta"] {{ font-family: {mono}; font-size: 12px; color: {p.muted}; }}
QLabel[role="headline"] {{ font-size: 20px; font-weight: 500; }}
QLabel[role="note"] {{ font-size: 13px; color: {p.secondary}; }}
QLabel[role="error"] {{ color: {p.negative}; }}

/* Кнопки: одна главная, остальные тихие */
QPushButton {{
    border-radius: 8px;
    padding: 0 12px;
    min-height: 32px;
    max-height: 32px;
    font-weight: 500;
    background: {p.control};
    border: 1px solid {p.hairline_strong};
}}
QPushButton:hover {{ background: {p.raised}; }}
QPushButton:pressed {{ background: {p.raised_hover}; }}
QPushButton:focus {{ border: 1px solid {p.accent_ink}; }}
QPushButton:disabled {{ color: {p.muted}; border: 1px solid {p.hairline}; }}

QPushButton[variant="primary"] {{
    min-height: 40px;
    max-height: 40px;
    background: {p.accent};
    color: {p.on_accent};
    border: 1px solid {p.accent};
}}
QPushButton[variant="primary"]:hover {{ background: {p.accent_hover}; border-color: {p.accent_hover}; }}
QPushButton[variant="primary"]:pressed {{ background: {p.accent_pressed}; border-color: {p.accent_pressed}; }}
QPushButton[variant="primary"]:focus {{ border: 1px solid {p.text}; }}
QPushButton[variant="primary"]:disabled {{
    background: {p.raised};
    color: {p.muted};
    border: 1px solid {p.hairline};
}}

QPushButton[variant="ghost"] {{
    background: transparent;
    border: 1px solid transparent;
    padding: 0;
    min-width: 32px;
    max-width: 32px;
}}
QPushButton[variant="ghost"]:hover {{ background: {p.raised}; }}
QPushButton[variant="ghost"]:pressed {{ background: {p.raised_hover}; }}
QPushButton[variant="ghost"]:focus {{ border: 1px solid {p.accent_ink}; }}

QPushButton[variant="stop"] {{
    min-height: 40px;
    max-height: 40px;
    min-width: 40px;
    max-width: 40px;
    padding: 0;
}}

QPushButton[variant="text"] {{
    background: transparent;
    border: 1px solid transparent;
    color: {p.secondary};
    padding: 0 8px;
    min-height: 28px;
    max-height: 28px;
    font-weight: 400;
}}
QPushButton[variant="text"]:hover {{ color: {p.text}; background: {p.raised}; }}
QPushButton[variant="text"]:focus {{ border: 1px solid {p.accent_ink}; }}

/* EN | RU вверху слева */
QPushButton[variant="language"] {{
    background: transparent;
    border: 1px solid transparent;
    color: {p.muted};
    padding: 0 6px;
    min-height: 24px;
    max-height: 24px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton[variant="language"]:hover {{ color: {p.text}; }}
QPushButton[variant="language"][current="true"] {{ color: {p.text}; background: {p.raised}; }}
QPushButton[variant="language"]:focus {{ border: 1px solid {p.accent_ink}; }}

/* Списки выбора */
QComboBox {{
    min-height: 30px;
    max-height: 30px;
    border-radius: 8px;
    padding: 0 8px 0 10px;
    background: {p.control};
    border: 1px solid {p.hairline_strong};
}}
QComboBox:hover {{ background: {p.raised}; }}
QComboBox:focus {{ border: 1px solid {p.accent_ink}; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox::down-arrow {{ image: url("{chevron}"); width: 16px; height: 16px; }}
QComboBox QAbstractItemView {{
    background: {p.card};
    border: 1px solid {p.hairline_strong};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {p.raised};
    selection-color: {p.text};
}}
QComboBox QAbstractItemView::item {{
    min-height: 28px;
    padding: 0 8px;
    border-radius: 4px;
}}
QComboBox QAbstractItemView::item:selected {{ background: {p.raised}; color: {p.text}; }}

/* Флажки */
QCheckBox {{ spacing: 8px; color: {p.secondary}; min-height: 28px; }}
QCheckBox:hover {{ color: {p.text}; }}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    background: {p.control};
    border: 1px solid {p.hairline_strong};
}}
QCheckBox::indicator:checked {{
    background: {p.accent};
    border: 1px solid {p.accent};
    image: url("{check}");
}}
QCheckBox:focus {{ color: {p.text}; }}
QCheckBox::indicator:focus {{ border: 1px solid {p.accent_ink}; }}

/* Имена говорящих: выглядят как текст, пока на них не наведёшь */
QLineEdit[role="speaker"] {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 0 4px;
    min-height: 24px;
    max-height: 24px;
    font-size: 13px;
    font-weight: 500;
    selection-background-color: {p.selection};
    selection-color: {p.text};
}}
QLineEdit[role="speaker"]:hover {{ background: {p.raised}; }}
QLineEdit[role="speaker"]:focus {{ background: {p.control}; border: 1px solid {p.accent_ink}; }}

/* Список файлов */
QListWidget {{
    background: transparent;
    border: none;
}}
QListWidget::item {{ background: transparent; border: none; padding: 0; margin: 0; }}
#row {{ border-radius: 8px; border: 1px solid transparent; background: transparent; }}
#row[hovered="true"] {{ background: {p.raised}; }}
#row[selected="true"] {{ background: {p.raised}; border: 1px solid {p.hairline}; }}
#row QLabel[role="name"] {{ font-size: 14px; }}
#row QLabel[role="status"] {{ font-size: 12px; color: {p.muted}; }}
#row QLabel[role="status"][state="error"] {{ color: {p.negative}; }}
#row QLabel[role="status"][state="active"] {{ color: {p.secondary}; }}

QProgressBar {{
    background: transparent;
    border: none;
    min-height: 2px;
    max-height: 2px;
}}
QProgressBar::chunk {{ background: {p.accent_ink}; border-radius: 1px; }}

/* Лист с расшифровкой */
QTextEdit#sheet {{
    background: {p.card};
    border: 1px solid {p.hairline};
    border-radius: 12px;
    selection-background-color: {p.selection};
    selection-color: {p.text};
}}

/* Полосы прокрутки: тонкие и тихие */
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 4px 2px 4px 2px; }}
QScrollBar::handle:vertical {{ background: {p.hairline_strong}; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {p.muted}; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px 4px 2px 4px; }}
QScrollBar::handle:horizontal {{ background: {p.hairline_strong}; border-radius: 4px; min-width: 32px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

/* Меню и подсказки */
QMenu {{
    background: {p.card};
    border: 1px solid {p.hairline_strong};
    border-radius: 8px;
    padding: 4px;
}}
QMenu::item {{ padding: 6px 12px 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {p.raised}; color: {p.text}; }}
QMenu::item:disabled {{ color: {p.muted}; }}
QMenu::separator {{ height: 1px; background: {p.hairline}; margin: 4px 8px; }}
QMenu::indicator {{ width: 16px; height: 16px; margin-left: 4px; }}
QToolTip {{
    background: {p.raised};
    color: {p.text};
    border: 1px solid {p.hairline_strong};
    border-radius: 4px;
    padding: 4px 8px;
    font-size: 13px;
}}
#divider {{ background: {p.hairline}; min-height: 1px; max-height: 1px; }}
#dropzone {{ border: 1px dashed {p.hairline_strong}; border-radius: 12px; background: transparent; }}
#dropzone[active="true"] {{ border: 1px dashed {p.accent_ink}; background: {p.raised}; }}

/* Поиск по тексту */
QLineEdit[role="search"] {{
    min-height: 30px;
    max-height: 30px;
    border-radius: 8px;
    padding: 0 8px 0 4px;
    background: {p.control};
    border: 1px solid {p.hairline_strong};
    selection-background-color: {p.selection};
    selection-color: {p.text};
}}
QLineEdit[role="search"]:focus {{ border: 1px solid {p.accent_ink}; }}
QLineEdit[role="search"][invalid="true"] {{ border: 1px solid {p.negative}; }}
QLineEdit[role="time"] {{
    min-height: 30px;
    max-height: 30px;
    border-radius: 8px;
    padding: 0 8px;
    background: {p.control};
    border: 1px solid {p.hairline_strong};
    selection-background-color: {p.selection};
    selection-color: {p.text};
}}
QLineEdit[role="time"]:focus {{ border: 1px solid {p.accent_ink}; }}
QLineEdit[role="time"][invalid="true"] {{ border: 1px solid {p.negative}; }}

/* Правка абзаца прямо на листе */
QTextEdit#inline {{
    background: {p.control};
    border: 1px solid {p.accent_ink};
    border-radius: 8px;
    padding: 5px 7px;
    selection-background-color: {p.selection};
    selection-color: {p.text};
}}

/* Полоса перемотки */
QSlider {{ background: transparent; }}
QSlider::groove:horizontal {{
    height: 4px;
    border-radius: 2px;
    background: {p.hairline_strong};
}}
QSlider::sub-page:horizontal {{
    height: 4px;
    border-radius: 2px;
    background: {p.accent_ink};
}}
QSlider::handle:horizontal {{
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
    background: {p.text};
}}
QSlider::handle:horizontal:hover {{ background: {p.accent}; }}
"""


ICON_SIZE = QSize(16, 16)


def qcolor(value: str) -> QColor:
    """A color from a token: "#rrggbb" or "rgba(r, g, b, a)"."""
    if value.startswith("rgba"):
        r, g, b, a = (part.strip() for part in value[5:-1].split(","))
        return QColor(int(r), int(g), int(b), int(float(a) * 255))
    return QColor(value)
