"""Small parts of the window: the row of a file, the names of the speakers, drop-down lists."""

from __future__ import annotations

from typing import Any, Sequence

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .formats import default_name
from .i18n import T

ROW_HEIGHT = 52
KIND_ICONS = {"audio": "audio-lines", "video": "film", "document": "file-text", "link": "link"}


def repolish(widget: QWidget) -> None:
    """Applies the styles again after a property of the widget has changed."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def label(text: str = "", role: str | None = None) -> QLabel:
    widget = QLabel(text)
    if role:
        widget.setProperty("role", role)
    return widget


ICON_GAP = "  "  # Qt buttons have no setting for the gap between the icon and the caption


def button(text: str = "", variant: str | None = None, with_icon: bool = False) -> QPushButton:
    widget = QPushButton(ICON_GAP + text if with_icon else text)
    if variant:
        widget.setProperty("variant", variant)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


class ElidedLabel(QLabel):
    """A caption that is shortened with an ellipsis when there is not enough room."""

    def __init__(self, text: str = "", mode: Qt.TextElideMode = Qt.TextElideMode.ElideMiddle):
        super().__init__()
        self._full = text
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._refresh()

    def set_full_text(self, text: str) -> None:
        self._full = text
        self._refresh()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt gives the name
        super().resizeEvent(event)
        self._refresh()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._refresh()

    def _refresh(self) -> None:
        shown = QFontMetrics(self.font()).elidedText(self._full, self._mode, max(self.width(), 0))
        if shown != self.text():
            super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")


class Combo(QComboBox):
    """A drop-down list with values (and not only captions)."""

    def __init__(self, options: Sequence[tuple[Any, str]]):
        super().__init__()
        self.setView(QListView())
        self.setItemDelegate(QStyledItemDelegate(self))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)
        self.setMaxVisibleItems(12)
        for value, text in options:
            self.addItem(text, value)
        # The pop-up list is a separate window; without this it would have square corners
        # with a foreign background around the rounded frame.
        popup = self.view().window()
        popup.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def value(self) -> Any:
        return self.currentData()

    def set_value(self, value: Any) -> None:
        index = self.findData(value)
        if index >= 0:
            self.setCurrentIndex(index)

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()  # the wheel must not change a setting by accident


class FileRow(QFrame):
    """The row of a file in the queue: icon, name, state and a progress bar."""

    clicked = Signal(str)
    remove_requested = Signal(str)
    menu_requested = Signal(str, object)

    def __init__(self, item_id: str, name: str, kind: str):
        super().__init__()
        self.item_id = item_id
        self.kind = kind
        self.setObjectName("row")
        self.setFixedHeight(ROW_HEIGHT)
        self.setProperty("hovered", False)
        self.setProperty("selected", False)

        self.icon = QLabel()
        self.icon.setFixedSize(16, 20)  # the height of the first line, so that the icon is at its middle
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name = ElidedLabel(name)
        self.name.setProperty("role", "name")
        self.name.setFixedHeight(20)
        self.status = ElidedLabel("", Qt.TextElideMode.ElideRight)
        self.status.setProperty("role", "status")
        self.status.setFont(theme.mono_font(12))
        self.status.setFixedHeight(16)

        self.remove = button(variant="ghost")
        self.remove.setFixedSize(24, 24)
        self.remove.setToolTip(T("Убрать из списка", "Remove from the list"))
        self.remove.clicked.connect(lambda: self.remove_requested.emit(self.item_id))
        self.remove.setVisible(False)

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(0)
        text.addWidget(self.name)
        text.addWidget(self.status)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 8, 8)
        layout.setSpacing(10)
        layout.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(text, 1)
        layout.addWidget(self.remove, 0, Qt.AlignmentFlag.AlignVCenter)

        self.bar = QProgressBar(self)
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setVisible(False)

    def apply_palette(self, palette: theme.Palette) -> None:
        self.icon.setPixmap(theme.pixmap(KIND_ICONS.get(self.kind, "file-text"), palette.muted))
        self.remove.setIcon(theme.icon("x", palette.secondary))
        self.remove.setIconSize(QSize(16, 16))

    def set_status(self, text: str, state: str = "") -> None:
        self.status.set_full_text(text)
        if self.status.property("state") != state:
            self.status.setProperty("state", state)
            repolish(self.status)

    def set_progress(self, value: float | None) -> None:
        self.bar.setVisible(value is not None)
        if value is not None:
            self.bar.setValue(int(value * 1000))

    def set_selected(self, selected: bool) -> None:
        if self.property("selected") != selected:
            self.setProperty("selected", selected)
            repolish(self)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.bar.setGeometry(12, self.height() - 4, self.width() - 24, 2)

    def enterEvent(self, event) -> None:  # noqa: N802
        self.setProperty("hovered", True)
        self.remove.setVisible(True)
        repolish(self)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.setProperty("hovered", False)
        self.remove.setVisible(False)
        repolish(self)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.clicked.emit(self.item_id)
        super().mousePressEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        self.clicked.emit(self.item_id)
        self.menu_requested.emit(self.item_id, event.globalPos())


class _NameEdit(QLineEdit):
    """A name field: selects everything when entered, so that the name can be replaced at once."""

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        QTimer.singleShot(0, self.selectAll)


class SpeakerNames(QWidget):
    """The names of the speakers above the sheet: a color mark and an editable name."""

    renamed = Signal(int, str)

    def __init__(self):
        super().__init__()
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(4)
        self._edits: list[QLineEdit] = []
        self.setFixedHeight(24)

    def set_speakers(
        self, speakers: Sequence[int], names: dict[int, str], palette: theme.Palette
    ) -> None:
        while self._layout.count():
            entry = self._layout.takeAt(0)
            if entry.widget() is not None:
                entry.widget().deleteLater()
        self._edits = []
        for speaker in speakers:
            tick = QFrame()
            tick.setFixedSize(3, 16)
            tick.setStyleSheet(
                f"background: {theme.speaker_color(palette, speaker)}; border-radius: 1px;"
            )
            edit = _NameEdit(names.get(speaker) or default_name(speaker))
            edit.setProperty("role", "speaker")
            edit.setPlaceholderText(default_name(speaker))
            edit.setToolTip(T("Впишите имя — оно появится в тексте", "Type a name: it will appear in the text"))
            edit.setMaxLength(40)
            edit.textChanged.connect(lambda text, s=speaker, e=edit: self._changed(s, e, text))
            self._fit(edit)
            self._layout.addWidget(tick, 0, Qt.AlignmentFlag.AlignVCenter)
            self._layout.addWidget(edit)
            self._layout.addSpacing(12)
            self._edits.append(edit)
        self._layout.addStretch(1)

    def _changed(self, speaker: int, edit: QLineEdit, text: str) -> None:
        self._fit(edit)
        name = text.strip()
        self.renamed.emit(speaker, "" if name == default_name(speaker) else name)

    @staticmethod
    def _fit(edit: QLineEdit) -> None:
        shown = edit.text() or edit.placeholderText()
        width = QFontMetrics(theme.ui_font(13, 500)).horizontalAdvance(shown) + 20
        edit.setFixedWidth(max(56, min(width, 220)))


class SearchField(QLineEdit):
    """The search field: Enter is the next match, Shift+Enter the previous one, Esc closes it."""

    next_requested = Signal()
    previous_requested = Signal()
    close_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setProperty("role", "search")
        self.setPlaceholderText(T("Найти в тексте", "Find in the text"))
        self._icon_action = None

    def set_icon(self, icon) -> None:
        if self._icon_action is None:
            self._icon_action = self.addAction(icon, QLineEdit.ActionPosition.LeadingPosition)
        else:
            self._icon_action.setIcon(icon)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            backwards = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            (self.previous_requested if backwards else self.next_requested).emit()
            return
        if key == Qt.Key.Key_Escape:
            self.close_requested.emit()
            return
        super().keyPressEvent(event)


def menu(parent: QWidget) -> QMenu:
    """A menu with rounded corners: without this a square background shows around the frame."""
    widget = QMenu(parent)
    widget.setWindowFlags(
        widget.windowFlags()
        | Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.NoDropShadowWindowHint
    )
    widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    return widget


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


class TimeField(QLineEdit):
    """A field for a time like 5:30 or 1:02:03."""

    def __init__(self, placeholder: str):
        super().__init__()
        self.setProperty("role", "time")
        self.setPlaceholderText(placeholder)
        self.setFont(theme.mono_font(13))
        self.setFixedWidth(96)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setToolTip(T(
            "Например 5:30 или 1:02:03. Пусто — от начала или до конца записи",
            "For example 5:30 or 1:02:03. Empty: from the beginning or to the end of the recording",
        ))

    def set_invalid(self, invalid: bool) -> None:
        if self.property("invalid") != invalid:
            self.setProperty("invalid", invalid)
            repolish(self)
