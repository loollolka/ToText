"""Лист с расшифровкой — главное место окна.

Каждый абзац — отдельный блок текста с отступом слева. В отступе («поле»)
рисуются цветная метка говорящего, его имя и время, как в стенограмме. Это
единственное место интерфейса, где есть цвет.

Лист умеет подсвечивать абзац, который сейчас звучит, искать по тексту,
сообщать о щелчке по абзацу (чтобы включить запись с этого места) и править
абзац прямо на месте по двойному щелчку.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFontMetricsF,
    QPainter,
    QTextBlock,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import QTextEdit, QWidget

from . import theme
from .formats import clock, speaker_name
from .merge import Utterance

MARGIN = 24
TICK_WIDTH = 3
NAME_WIDTH = 96
TIME_WIDTH = 56
GUTTER_GAP = 16
TEXT_SIZE = 15
LINE_HEIGHT = 24
ROW_GAP = 16
CLICK_DELAY_MS = 250  # чтобы двойной щелчок (правка) не успел включить запись


def _block_format(left: int = 0, bottom: int = 0) -> QTextBlockFormat:
    fmt = QTextBlockFormat()
    fmt.setLineHeight(LINE_HEIGHT, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
    fmt.setLeftMargin(left)
    fmt.setBottomMargin(bottom)
    return fmt


def _char_format(color: str) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setFont(theme.ui_font(TEXT_SIZE))
    fmt.setForeground(QBrush(QColor(color)))
    return fmt


@dataclass
class _Row:
    speaker: int | None
    name: str  # пусто — говорит тот же человек, что в прошлом абзаце
    time: str  # пусто — время не показываем


class _InlineEditor(QTextEdit):
    """Поле правки абзаца поверх листа. Enter — сохранить, Esc — отменить."""

    committed = Signal()
    cancelled = Signal()
    resized = Signal()

    def __init__(self, parent: QWidget, palette: theme.Palette):
        super().__init__(parent)
        self.setObjectName("inline")
        self.setAcceptRichText(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self._palette = palette
        self.document().documentLayout().documentSizeChanged.connect(
            lambda _size: self.resized.emit()
        )

    def set_text(self, text: str) -> None:
        cursor = QTextCursor(self.document())
        cursor.setBlockFormat(_block_format())
        cursor.setCharFormat(_char_format(self._palette.text))
        cursor.insertText(text)
        self.setCurrentCharFormat(_char_format(self._palette.text))

    def content_height(self) -> int:
        return int(self.document().size().height())

    def keyPressEvent(self, event) -> None:  # noqa: N802 - имя задаёт Qt
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.insertPlainText(" ")  # в абзаце нет переносов строк
            else:
                self.committed.emit()
            return
        if key == Qt.Key.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        # Переключились в другое окно или открыли меню — правка продолжается.
        if event.reason() not in (
            Qt.FocusReason.PopupFocusReason,
            Qt.FocusReason.ActiveWindowFocusReason,
        ):
            self.committed.emit()


class TranscriptView(QTextEdit):
    clicked = Signal(int)  # номер абзаца, по которому щёлкнули
    menu_requested = Signal(int, QPoint)  # абзац (или -1) и место для меню
    edit_started = Signal(int)
    edited = Signal(int, str)  # абзац и его новый текст (пустой — удалить)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("sheet")
        self.setReadOnly(True)
        self.setAcceptDrops(False)
        self.setUndoRedoEnabled(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.viewport().setMouseTracking(True)

        self._palette = theme.DARK
        self._rows: list[_Row] = []
        self._gutter = 0
        self._name_x = 0
        self._time_x = 0
        self._current = -1
        self._query = ""
        self._matches: list[QTextCursor] = []
        self._match = -1
        self._press: QPointF | None = None
        self._editor: _InlineEditor | None = None
        self._editing = -1
        self._clicked_index = -1
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(CLICK_DELAY_MS)
        self._click_timer.timeout.connect(self._emit_click)
        self.verticalScrollBar().valueChanged.connect(self._place_editor)

    # ------------------------------------------------------------------ #
    # Содержимое
    # ------------------------------------------------------------------ #

    @property
    def paragraph_count(self) -> int:
        return len(self._rows)

    @property
    def editing(self) -> int:
        return self._editing

    def show_transcript(
        self,
        palette: theme.Palette,
        utterances: Sequence[Utterance],
        names: Mapping[int, str],
        timestamps: bool,
        duration: float,
    ) -> None:
        """Абзацы расшифровки. Прокрутка и подсветка сохраняются."""
        self._palette = palette
        bar = self.verticalScrollBar()
        position = bar.value()
        document = self._reset()

        with_speakers = any(u.speaker is not None for u in utterances)
        with_hours = max(duration, utterances[-1].end if utterances else 0.0) >= 3600
        x = 0
        self._name_x = self._time_x = 0
        if with_speakers:
            x = TICK_WIDTH + 12
            self._name_x = x
            x += NAME_WIDTH
        if timestamps:
            self._time_x = x
            x += TIME_WIDTH + (16 if with_hours else 0)
        self._gutter = x + GUTTER_GAP if x else 0

        cursor = QTextCursor(document)
        text_format = _char_format(palette.text)
        previous: object = object()
        for index, item in enumerate(utterances):
            if index:
                cursor.insertBlock()
            last = index == len(utterances) - 1
            cursor.setBlockFormat(_block_format(self._gutter, 0 if last else ROW_GAP))
            cursor.setCharFormat(text_format)
            cursor.insertText(item.text)
            show_name = with_speakers and item.speaker is not None and item.speaker != previous
            self._rows.append(
                _Row(
                    item.speaker,
                    speaker_name(item.speaker, names) if show_name else "",
                    clock(item.start, with_hours) if timestamps else "",
                )
            )
            previous = item.speaker
        if self._current >= len(self._rows):
            self._current = -1
        bar.setValue(position)
        self._refresh_search(reveal=False)
        self.viewport().update()

    def show_plain(self, palette: theme.Palette, text: str, quiet: bool = False) -> None:
        """Обычный текст: документ или то, что распознано к этой минуте."""
        self._palette = palette
        document = self._reset()
        self._gutter, self._current = 0, -1
        cursor = QTextCursor(document)
        char_format = _char_format(palette.secondary if quiet else palette.text)
        for index, line in enumerate(text.split("\n")):
            if index:
                cursor.insertBlock()
            cursor.setBlockFormat(_block_format())
            cursor.setCharFormat(char_format)
            cursor.insertText(line)
        self.verticalScrollBar().setValue(0)
        self._refresh_search(reveal=False)

    def append_live(self, palette: theme.Palette, text: str) -> None:
        """Дописывает только что распознанную фразу и прокручивает к ней."""
        bar = self.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 8
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.document().isEmpty():
            cursor.insertBlock()
        cursor.setBlockFormat(_block_format())
        cursor.setCharFormat(_char_format(palette.secondary))
        cursor.insertText(text)
        if at_bottom:
            bar.setValue(bar.maximum())

    def _reset(self):
        self.cancel_edit()
        self._click_timer.stop()
        self._rows = []
        self._matches, self._match = [], -1
        self.setExtraSelections([])
        document = self.document()
        document.clear()
        document.setDocumentMargin(MARGIN)
        return document

    # ------------------------------------------------------------------ #
    # Геометрия
    # ------------------------------------------------------------------ #

    def _block(self, index: int) -> QTextBlock:
        return self.document().findBlockByNumber(index)

    def _extent(self, block: QTextBlock) -> tuple[float, float, float] | None:
        """Верх первой строки, низ последней и линия шрифта первой строки
        абзаца — в координатах видимой части листа."""
        layout = block.layout() if block.isValid() else None
        if layout is None or layout.lineCount() == 0:
            return None
        origin = layout.position()
        shift = -self.verticalScrollBar().value()
        first = layout.lineAt(0)
        last = layout.lineAt(layout.lineCount() - 1)
        top = origin.y() + first.y() + shift
        bottom = origin.y() + last.y() + last.height() + shift
        return top, bottom, top + first.ascent()

    def _left(self) -> float:
        return MARGIN - self.horizontalScrollBar().value()

    def paragraph_at(self, pos: QPointF) -> int:
        """Абзац под точкой окна листа или -1."""
        if not self._rows:
            return -1
        block = self.cursorForPosition(QPoint(int(pos.x()), int(pos.y()))).block()
        index = block.blockNumber()
        if not 0 <= index < len(self._rows):
            return -1
        extent = self._extent(block)
        if extent is None:
            return -1
        top, bottom, _ = extent
        if pos.y() < top - ROW_GAP / 2 or pos.y() > bottom + ROW_GAP / 2:
            return -1
        return index

    def paragraph_point(self, index: int) -> QPoint | None:
        """Точка внутри текста абзаца — для проверок и подсказок."""
        extent = self._extent(self._block(index))
        if extent is None:
            return None
        top, _bottom, _ = extent
        return QPoint(int(self._left() + self._gutter + 8), int(top + LINE_HEIGHT / 2))

    # ------------------------------------------------------------------ #
    # Рисование: подсветка звучащего абзаца и поле с именами
    # ------------------------------------------------------------------ #

    def set_current(self, index: int, follow: bool) -> None:
        """Подсвечивает абзац, который сейчас звучит; при follow — прокручивает к нему."""
        if index == self._current:
            return
        self._current = index
        self.viewport().update()
        if follow and self._editor is None and 0 <= index < len(self._rows):
            extent = self._extent(self._block(index))
            if extent is not None:
                top, bottom, _ = extent
                height = self.viewport().height()
                if top < 8 or bottom > height - 8:
                    bar = self.verticalScrollBar()
                    bar.setValue(int(bar.value() + top - height / 3))

    @property
    def current(self) -> int:
        return self._current

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._rows and 0 <= self._current < len(self._rows):
            extent = self._extent(self._block(self._current))
            if extent is not None:
                top, bottom, _ = extent
                painter = QPainter(self.viewport())
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(theme.qcolor(self._palette.raised))
                left = self._left() - 10
                right = self.viewport().width() - MARGIN + 10
                painter.drawRoundedRect(QRectF(left, top - 6, right - left, bottom - top + 12), 8, 8)
                painter.end()
        super().paintEvent(event)
        if self._rows and self._gutter:
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            self._paint_gutter(painter, event.rect())
            painter.end()

    def _paint_gutter(self, painter: QPainter, clip) -> None:
        x0 = self._left()
        name_font = theme.ui_font(13, 500)
        time_font = theme.mono_font(12)
        name_metrics = QFontMetricsF(name_font)
        text_color = QColor(self._palette.text)
        muted = QColor(self._palette.muted)
        block = self.cursorForPosition(QPoint(0, max(0, clip.top()))).block()
        if block.previous().isValid():
            block = block.previous()
        while block.isValid():
            index = block.blockNumber()
            if index >= len(self._rows):
                break
            extent = self._extent(block)
            block = block.next()
            if extent is None:
                continue
            top, bottom, baseline = extent
            if top > clip.bottom():
                break
            row = self._rows[index]
            if row.speaker is not None and self._name_x:
                painter.fillRect(
                    QRectF(x0, top, TICK_WIDTH, bottom - top),
                    QColor(theme.speaker_color(self._palette, row.speaker)),
                )
            if row.name:
                painter.setFont(name_font)
                painter.setPen(text_color)
                shown = name_metrics.elidedText(row.name, Qt.TextElideMode.ElideRight, NAME_WIDTH - 12)
                painter.drawText(QPointF(x0 + self._name_x, baseline), shown)
            if row.time:
                painter.setFont(time_font)
                painter.setPen(muted)
                painter.drawText(QPointF(x0 + self._time_x, baseline), row.time)

    # ------------------------------------------------------------------ #
    # Мышь
    # ------------------------------------------------------------------ #

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._press = event.position() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        press, self._press = self._press, None
        if press is None or event.button() != Qt.MouseButton.LeftButton:
            return
        moved = (event.position() - press).manhattanLength() > 4
        if moved or self.textCursor().hasSelection():
            return
        index = self.paragraph_at(event.position())
        if index >= 0:
            self._clicked_index = index
            self._click_timer.start()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self._click_timer.stop()
        index = self.paragraph_at(event.position())
        if index >= 0 and event.button() == Qt.MouseButton.LeftButton:
            self.start_edit(index, event.position())
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        super().mouseMoveEvent(event)
        if self._rows and self._gutter and event.buttons() == Qt.MouseButton.NoButton:
            in_gutter = event.position().x() < self._left() + self._gutter
            shape = Qt.CursorShape.PointingHandCursor if in_gutter else Qt.CursorShape.IBeamCursor
            self.viewport().setCursor(shape)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        self._click_timer.stop()
        self.menu_requested.emit(self.paragraph_at(QPointF(event.pos())), event.globalPos())

    def _emit_click(self) -> None:
        if 0 <= self._clicked_index < len(self._rows):
            self.clicked.emit(self._clicked_index)

    # ------------------------------------------------------------------ #
    # Правка абзаца на месте
    # ------------------------------------------------------------------ #

    def start_edit(self, index: int, at: QPointF | None = None) -> None:
        if not 0 <= index < len(self._rows):
            return
        self.cancel_edit()
        block = self._block(index)
        editor = _InlineEditor(self.viewport(), self._palette)
        editor.set_text(block.text())
        editor.committed.connect(lambda: self._finish_edit(True))
        editor.cancelled.connect(lambda: self._finish_edit(False))
        editor.resized.connect(self._place_editor)
        self._editor, self._editing = editor, index
        self._place_editor()
        editor.show()
        editor.setFocus(Qt.FocusReason.OtherFocusReason)
        cursor = editor.textCursor()
        if at is not None:
            hit = self.cursorForPosition(QPoint(int(at.x()), int(at.y())))
            offset = hit.position() - block.position()
            cursor.setPosition(max(0, min(offset, len(block.text()))))
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        else:
            cursor.movePosition(QTextCursor.MoveOperation.End)
        editor.setTextCursor(cursor)
        self.edit_started.emit(index)

    def cancel_edit(self) -> None:
        self._finish_edit(False)

    def commit_edit(self) -> None:
        self._finish_edit(True)

    def _finish_edit(self, save: bool) -> None:
        editor, index = self._editor, self._editing
        if editor is None:
            return
        self._editor, self._editing = None, -1
        text = " ".join(editor.toPlainText().split())
        editor.hide()
        editor.deleteLater()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        if save and 0 <= index < len(self._rows) and text != self._block(index).text():
            self.edited.emit(index, text)

    def _place_editor(self, *_args) -> None:
        editor = self._editor
        if editor is None:
            return
        extent = self._extent(self._block(self._editing))
        if extent is None:
            return
        top, bottom, _ = extent
        left = self._left() + self._gutter - 8
        width = max(160.0, self.viewport().width() - left - (MARGIN - 8))
        # Не меньше самого абзаца, чтобы старый текст не выглядывал из-под правки.
        height = max(LINE_HEIGHT + 12, editor.content_height() + 12, bottom - top + 12)
        editor.setGeometry(int(left), int(top - 6), int(width), int(height))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_editor()

    # ------------------------------------------------------------------ #
    # Поиск
    # ------------------------------------------------------------------ #

    def set_search(self, query: str) -> int:
        """Подсвечивает все совпадения (без учёта регистра); возвращает их число."""
        self._query = query
        self._match = 0
        self._refresh_search(reveal=True)
        return len(self._matches)

    def step_search(self, delta: int) -> None:
        if not self._matches:
            return
        self._match = (self._match + delta) % len(self._matches)
        self._paint_matches()
        self._reveal(self._matches[self._match])

    def search_position(self) -> tuple[int, int]:
        """(номер текущего совпадения, всего совпадений)."""
        return (self._match + 1 if self._matches else 0, len(self._matches))

    def _refresh_search(self, reveal: bool) -> None:
        self._matches = []
        if self._query:
            document = self.document()
            cursor = QTextCursor(document)
            while True:
                cursor = document.find(self._query, cursor)
                if cursor.isNull():
                    break
                self._matches.append(QTextCursor(cursor))
        if self._matches:
            self._match = min(max(self._match, 0), len(self._matches) - 1)
        else:
            self._match = -1
        self._paint_matches()
        if reveal and self._matches:
            self._reveal(self._matches[self._match])

    def _paint_matches(self) -> None:
        weak = theme.qcolor(self._palette.selection)
        selections = []
        for number, cursor in enumerate(self._matches):
            selection = QTextEdit.ExtraSelection()
            selection.cursor = cursor
            fmt = QTextCharFormat()
            if number == self._match:
                fmt.setBackground(QColor(self._palette.accent))
                fmt.setForeground(QColor(self._palette.on_accent))
            else:
                fmt.setBackground(weak)
            selection.format = fmt
            selections.append(selection)
        self.setExtraSelections(selections)

    def _reveal(self, cursor: QTextCursor) -> None:
        rect = self.cursorRect(cursor)
        height = self.viewport().height()
        if rect.top() < 8 or rect.bottom() > height - 8:
            bar = self.verticalScrollBar()
            bar.setValue(int(bar.value() + rect.top() - height / 3))
