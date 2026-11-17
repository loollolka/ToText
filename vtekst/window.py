"""Главное окно: очередь файлов, настройки, лист с текстом и проигрыватель."""

from __future__ import annotations

import bisect
import logging
import os
import shutil
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import APP_TITLE, shellmenu, theme
from .documents import SUPPORTED_EXTENSIONS, kind_of, why_unsupported
from .fetch import find_links, host_of, safe_filename, short_link
from .audio import parse_clock
from .formats import clock, duration_label, range_label, render_srt, render_text, speaker_name
from .merge import Utterance, Word, cues_for
from .paths import downloads_dir, log_dir, models_dir, settings_file
from .procio import CREATE_NO_WINDOW
from .player import PlayerBar
from .runner import Runner
from .sheet import TranscriptView
from .translate import NAMES as TRANSLATION_NAMES, TARGETS as TRANSLATION_TARGETS
from .widgets import (
    ICON_GAP,
    ROW_HEIGHT,
    Combo,
    ElidedLabel,
    FileRow,
    SearchField,
    SpeakerNames,
    TimeField,
    button,
    divider,
    label,
    menu as styled_menu,
    repolish,
)

LANGUAGES = [
    ("auto", "Авто"),
    ("uk", "Українська"),
    ("ru", "Русский"),
    ("en", "English"),
    ("pl", "Polski"),
    ("de", "Deutsch"),
    ("fr", "Français"),
    ("es", "Español"),
]
LANGUAGE_NAMES = {
    "uk": "украинский", "ru": "русский", "en": "английский", "pl": "польский",
    "de": "немецкий", "fr": "французский", "es": "испанский", "it": "итальянский",
    "be": "белорусский", "cs": "чешский", "tr": "турецкий",
}
QUALITIES = [("accurate", "Точно"), ("fast", "Быстро")]
SPEAKER_OPTIONS = [("auto", "Авто"), ("off", "Не разделять")] + [(n, str(n)) for n in range(2, 11)]
STAGES = {
    "decode": "читаю звук",
    "download": "скачиваю модель",
    "load": "загружаю модель",
    "recognize": "распознаю речь",
    "speakers": "разделяю по говорящим",
    "extract": "читаю документ",
    "fetch": "скачиваю видео",
    "translate": "перевожу",
}
FOLDER_LIMIT = 2000
HISTORY_LIMIT = 50
LEAD_IN = 0.2  # слушать абзац чуть раньше его начала, чтобы не съесть первый слог

log = logging.getLogger(__name__)


@dataclass
class Item:
    """Файл в очереди и всё, что о нём известно."""

    id: str
    path: Path | None  # у ссылки — скачанный звук; пока не скачан — None
    kind: str | None  # audio, video, document, link или None — формат не поддерживается
    state: str = "new"  # new, queued, running, done, error
    stage: str = ""
    value: float = 0.0
    detail: str = ""
    error: str = ""
    result: dict[str, Any] | None = None
    names: dict[int, str] = field(default_factory=dict)
    live: list[str] = field(default_factory=list)
    saved_path: Path | None = None  # куда последний раз сохранили текст
    autosaved: bool = False  # сохранён рядом с файлом сам — правки пишутся туда же
    dirty: bool = False  # есть правки, которых нет в сохранённом файле
    history: list[list[dict]] = field(default_factory=list)  # для «Отменить»
    url: str | None = None  # если добавлен ссылкой
    title: str = ""  # название видео по ссылке
    start: float | None = None  # отрезок, который надо расшифровать (секунды)
    end: float | None = None
    view: str | None = None  # какая версия текста на экране: None — оригинал, иначе язык перевода
    translating: str | None = None  # язык, на который сейчас идёт перевод
    pending_tr: list[int] | None = None  # какие абзацы переводятся

    @property
    def playable(self) -> bool:
        """Можно ли слушать запись: это звук или видео и он уже на диске."""
        return (
            self.kind in ("audio", "video", "link")
            and self.path is not None
            and self.path.is_file()
        )

    @property
    def name(self) -> str:
        if self.title:
            return self.title
        if self.url:
            return short_link(self.url)
        return self.path.name if self.path else ""

    @property
    def is_media_done(self) -> bool:
        return self.state == "done" and (self.result or {}).get("kind") == "media"


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setAcceptDrops(True)
        self.setMinimumSize(920, 600)
        self.resize(1180, 760)

        self._settings = QSettings(str(settings_file()), QSettings.Format.IniFormat)
        self._palette = self._system_palette()
        self._items: dict[str, Item] = {}
        self._rows: dict[str, FileRow] = {}
        self._list_items: dict[str, QListWidgetItem] = {}
        self._selected: str | None = None
        self._starts: list[float] = []  # начала абзацев выбранной записи
        self._heard = False  # запись этого файла уже включали — можно подсвечивать

        self._runner = Runner(self)
        self._runner.started.connect(self._on_started)
        self._runner.progress.connect(self._on_progress)
        self._runner.segment.connect(self._on_segment)
        self._runner.finished.connect(self._on_finished)
        self._runner.failed.connect(self._on_failed)
        self._runner.source.connect(self._on_source)
        self._updater: _Updater | None = None
        self._runner.idle.connect(self._refresh_actions)

        self._rename_timer = QTimer(self)
        self._rename_timer.setSingleShot(True)
        self._rename_timer.setInterval(200)
        self._rename_timer.timeout.connect(self._render_selected)

        root = QWidget()
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_sidebar())
        layout.addWidget(self._build_content(), 1)
        self.setCentralWidget(root)

        QShortcut(QKeySequence.StandardKey.Open, self, self._choose_files)
        delete = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.files, self._remove_selected)
        delete.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence.StandardKey.Find, self, self._open_search)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, self._toggle_play)
        QShortcut(QKeySequence.StandardKey.Undo, self, self._undo)
        QShortcut(QKeySequence.StandardKey.Paste, self, self._paste)

        hints = QGuiApplication.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(self._on_scheme_changed)

        self._restore_settings()
        self._apply_theme()
        self._show_selected()
        self._refresh_actions()
        # Иначе фокус (с жёлтой рамкой) достаётся первой кнопке — «⋯».
        QTimer.singleShot(0, self.files.setFocus)

    def sync_context_menu(self) -> None:
        """Ставит пункт в меню правой кнопки (или чинит путь после переноса папки)."""
        if self._settings.value("context_menu", True, type=bool):
            shellmenu.refresh()

    # ------------------------------------------------------------------ #
    # Построение окна
    # ------------------------------------------------------------------ #

    def _build_sidebar(self) -> QWidget:
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(280)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(0)

        self.mark = QLabel()
        self.mark.setFixedSize(20, 20)
        self.menu_button = button(variant="ghost")
        self.menu_button.setFixedSize(32, 32)
        self.menu_button.setToolTip("Дополнительно")
        self.menu_button.clicked.connect(self._open_app_menu)
        head = QHBoxLayout()
        head.setContentsMargins(4, 0, 0, 0)
        head.setSpacing(8)
        head.addWidget(self.mark)
        head.addWidget(label(APP_TITLE, "wordmark"))
        head.addStretch(1)
        head.addWidget(self.menu_button)
        layout.addLayout(head)
        layout.addSpacing(20)

        self.add_button = button(variant="ghost")
        self.add_button.setFixedSize(32, 32)
        self.add_button.setToolTip("Добавить файлы (Ctrl+O)")
        self.add_button.clicked.connect(self._choose_files)
        self.link_button = button(variant="ghost")
        self.link_button.setFixedSize(32, 32)
        self.link_button.setToolTip("Добавить ссылку на видео (Ctrl+V)")
        self.link_button.clicked.connect(self._open_link_field)
        files_head = QHBoxLayout()
        files_head.setContentsMargins(4, 0, 0, 0)
        files_head.setSpacing(0)
        files_head.addWidget(label("Файлы", "section"))
        files_head.addStretch(1)
        files_head.addWidget(self.add_button)
        files_head.addWidget(self.link_button)
        layout.addLayout(files_head)
        layout.addSpacing(8)

        self.link_field = SearchField()
        self.link_field.setPlaceholderText("Вставьте ссылку — Ctrl+V, затем Enter")
        self.link_field.next_requested.connect(self._submit_link)
        self.link_field.previous_requested.connect(self._submit_link)
        self.link_field.close_requested.connect(self._close_link_field)
        self.link_field.textChanged.connect(lambda _text: self._mark_link_invalid(False))
        self.link_row = QWidget()
        link_layout = QVBoxLayout(self.link_row)
        link_layout.setContentsMargins(0, 0, 0, 8)
        link_layout.addWidget(self.link_field)
        self.link_row.setVisible(False)
        layout.addWidget(self.link_row)

        self.files = QListWidget()
        self.files.setSpacing(1)
        self.files.setAcceptDrops(False)
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.files.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.files.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.files.currentItemChanged.connect(self._on_current_changed)

        self.files_hint = label("Здесь появятся файлы,\nкоторые вы добавите", "muted")
        self.files_hint.setContentsMargins(4, 4, 0, 0)
        self.files_hint.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.files_stack = QStackedWidget()
        self.files_stack.addWidget(self.files_hint)
        self.files_stack.addWidget(self.files)
        layout.addWidget(self.files_stack, 1)
        layout.addSpacing(16)
        layout.addWidget(divider())
        layout.addSpacing(16)

        self.language = Combo(LANGUAGES)
        self.language.setToolTip("На каком языке говорят в записи")
        self.quality = Combo(QUALITIES)
        self.quality.setToolTip(
            "Точно — надёжнее на шумных записях и когда говорят одновременно\n"
            "Быстро — быстрее, на чистой речи почти не уступает"
        )
        self.speakers = Combo(SPEAKER_OPTIONS)
        self.speakers.setToolTip(
            "Сколько человек говорит в записи\nЕсли знаете точно — укажите, так надёжнее"
        )
        grid = QGridLayout()
        grid.setContentsMargins(4, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        for row, (text, widget) in enumerate(
            (("Язык", self.language), ("Качество", self.quality), ("Говорящие", self.speakers))
        ):
            grid.addWidget(label(text, "label"), row, 0)
            grid.addWidget(widget, row, 1)
        layout.addLayout(grid)
        layout.addSpacing(12)

        self.timestamps = QCheckBox("Время у реплик")
        self.timestamps.toggled.connect(self._render_selected)
        self.autosave = QCheckBox("Сохранять .txt рядом с файлом")
        self.autosave.setToolTip("Текст по ссылке сохраняется в папку «Загрузки»")
        checks = QVBoxLayout()
        checks.setContentsMargins(4, 0, 0, 0)
        checks.setSpacing(0)
        checks.addWidget(self.timestamps)
        checks.addWidget(self.autosave)
        layout.addLayout(checks)
        layout.addSpacing(16)

        self.convert_button = button("Конвертировать", "primary")
        self.convert_button.clicked.connect(self._convert)
        self.stop_button = button(variant="stop")
        self.stop_button.setToolTip("Остановить")
        self.stop_button.clicked.connect(self._stop)
        self.stop_button.setVisible(False)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self.convert_button, 1)
        actions.addWidget(self.stop_button)
        layout.addLayout(actions)
        return side

    def _build_content(self) -> QWidget:
        content = QWidget()
        content.setObjectName("content")
        outer = QVBoxLayout(content)
        outer.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages)

        # Пустое окно: приглашение перетащить файл
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.setContentsMargins(24, 24, 24, 24)
        self.dropzone = QWidget()
        self.dropzone.setObjectName("dropzone")
        self.dropzone.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.dropzone.setProperty("active", False)
        zone = QVBoxLayout(self.dropzone)
        zone.setSpacing(0)
        zone.addStretch(5)
        headline = label("Перетащите сюда запись, видео или документ", "headline")
        headline.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        zone.addWidget(headline)
        zone.addSpacing(8)
        sub = label("Или вставьте ссылку на видео — Ctrl+V. Распознавание идёт на этом компьютере", "secondary")
        sub.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        zone.addWidget(sub)
        zone.addSpacing(24)
        choose = button("Выбрать файлы")
        choose.clicked.connect(self._choose_files)
        paste = button("Добавить ссылку")
        paste.clicked.connect(self._open_link_field)
        choices = QHBoxLayout()
        choices.setSpacing(8)
        choices.addStretch(1)
        choices.addWidget(choose)
        choices.addWidget(paste)
        choices.addStretch(1)
        zone.addLayout(choices)
        zone.addSpacing(24)
        formats = label("mp3 · wav · m4a · mp4 · mkv · pdf · docx · YouTube и другие сайты", "meta")
        formats.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        zone.addWidget(formats)
        zone.addStretch(6)
        empty_layout.addWidget(self.dropzone)
        self.pages.addWidget(empty)

        # Выбранный файл
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(0)

        self.title = ElidedLabel("")
        self.title.setProperty("role", "title")
        self.title.setFixedHeight(28)
        self.meta = ElidedLabel("", Qt.TextElideMode.ElideRight)
        self.meta.setProperty("role", "meta")
        self.meta.setFont(theme.mono_font(12))
        self.meta.setFixedHeight(16)
        names = QVBoxLayout()
        names.setSpacing(4)
        names.addWidget(self.title)
        names.addWidget(self.meta)

        self.search_button = button(variant="ghost")
        self.search_button.setFixedSize(32, 32)
        self.search_button.setToolTip("Найти в тексте (Ctrl+F)")
        self.search_button.clicked.connect(self._open_search)
        self.copy_button = button("Копировать", with_icon=True)
        self.copy_button.clicked.connect(self._copy)
        self.save_button = button("Сохранить", with_icon=True)
        self.save_button.clicked.connect(self._save)
        header = QHBoxLayout()
        header.setSpacing(8)
        header.addLayout(names, 1)
        header.addSpacing(16)
        header.addWidget(self.search_button, 0, Qt.AlignmentFlag.AlignTop)
        header.addWidget(self.copy_button, 0, Qt.AlignmentFlag.AlignTop)
        header.addWidget(self.save_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)
        layout.addSpacing(16)

        self.speaker_names = SpeakerNames()
        self.speaker_names.renamed.connect(self._on_renamed)
        self.speaker_scroll = QScrollArea()
        self.speaker_scroll.setWidget(self.speaker_names)
        self.speaker_scroll.setWidgetResizable(True)
        self.speaker_scroll.setFixedHeight(24)
        self.speaker_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.speaker_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view_combo = Combo([(None, "Оригинал")])
        self.view_combo.setToolTip("Какую версию текста показывать")
        self.view_combo.currentIndexChanged.connect(self._on_view_changed)
        self.translate_button = button("Перевести", with_icon=True)
        self.translate_button.setToolTip("Перевести текст — на этом компьютере, без интернета")
        self.translate_button.clicked.connect(self._open_translate_menu)
        self.tools_row = QWidget()
        self.tools_row.setMaximumWidth(960)
        tools = QHBoxLayout(self.tools_row)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(8)
        tools.addWidget(self.speaker_scroll, 10)
        tools.addStretch(1)
        tools.addWidget(self.view_combo)
        tools.addWidget(self.translate_button)
        layout.addWidget(self.tools_row)
        self.speaker_gap = QWidget()
        self.speaker_gap.setFixedHeight(12)
        layout.addWidget(self.speaker_gap)

        self.note = label("", "note")
        self.note.setWordWrap(True)
        self.note.setContentsMargins(0, 0, 0, 12)
        layout.addWidget(self.note)

        # Поиск по тексту — появляется по Ctrl+F
        self.search_row = QWidget()
        self.search_row.setMaximumWidth(960)
        search = QHBoxLayout(self.search_row)
        search.setContentsMargins(0, 0, 0, 12)
        search.setSpacing(4)
        self.search_field = SearchField()
        self.search_field.setFixedWidth(320)
        self.search_field.textChanged.connect(self._on_search_text)
        self.search_field.next_requested.connect(lambda: self._step_search(1))
        self.search_field.previous_requested.connect(lambda: self._step_search(-1))
        self.search_field.close_requested.connect(self._close_search)
        self.search_prev = button(variant="ghost")
        self.search_prev.setFixedSize(32, 32)
        self.search_prev.setToolTip("Предыдущее (Shift+Enter)")
        self.search_prev.clicked.connect(lambda: self._step_search(-1))
        self.search_next = button(variant="ghost")
        self.search_next.setFixedSize(32, 32)
        self.search_next.setToolTip("Следующее (Enter)")
        self.search_next.clicked.connect(lambda: self._step_search(1))
        self.search_count = label("", "meta")
        self.search_count.setFont(theme.mono_font(12))
        self.search_close = button(variant="ghost")
        self.search_close.setFixedSize(32, 32)
        self.search_close.setToolTip("Закрыть поиск (Esc)")
        self.search_close.clicked.connect(self._close_search)
        search.addWidget(self.search_field)
        search.addSpacing(4)
        search.addWidget(self.search_prev)
        search.addWidget(self.search_next)
        search.addSpacing(8)
        search.addWidget(self.search_count)
        search.addStretch(1)
        search.addWidget(self.search_close)
        self.search_row.setVisible(False)
        layout.addWidget(self.search_row)

        self.sheet = TranscriptView()
        self.sheet.setMaximumWidth(960)
        self.sheet.clicked.connect(self._play_paragraph)
        self.sheet.menu_requested.connect(self._open_paragraph_menu)
        self.sheet.edit_started.connect(lambda _index: self.player.pause())
        self.sheet.edited.connect(self._on_paragraph_edited)

        message = QWidget()
        message_layout = QVBoxLayout(message)
        message_layout.setSpacing(8)
        message_layout.addStretch(5)
        self.message_title = label("", "headline")
        self.message_text = label("", "secondary")
        self.message_text.setWordWrap(True)
        self.message_text.setMaximumWidth(520)
        self.message_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        message_layout.addWidget(self.message_title)
        message_layout.addWidget(self.message_text)

        self.range_panel = QWidget()
        range_layout = QVBoxLayout(self.range_panel)
        range_layout.setContentsMargins(0, 24, 0, 0)
        range_layout.setSpacing(8)
        range_layout.addWidget(label("Какую часть расшифровать", "section"))
        fields = QHBoxLayout()
        fields.setSpacing(8)
        self.range_start = TimeField("начало")
        self.range_end = TimeField("конец")
        self.range_start.editingFinished.connect(self._on_range_edited)
        self.range_end.editingFinished.connect(self._on_range_edited)
        self.mark_start = button("Начало здесь")
        self.mark_start.setToolTip("Начать с того места, где сейчас стоит проигрыватель")
        self.mark_start.clicked.connect(lambda: self._mark_range("start"))
        self.mark_end = button("Конец здесь")
        self.mark_end.setToolTip("Закончить на том месте, где сейчас стоит проигрыватель")
        self.mark_end.clicked.connect(lambda: self._mark_range("end"))
        self.range_clear = button("Весь файл", "text")
        self.range_clear.clicked.connect(self._clear_range)
        fields.addWidget(label("с", "label"))
        fields.addWidget(self.range_start)
        fields.addWidget(label("до", "label"))
        fields.addWidget(self.range_end)
        fields.addSpacing(8)
        fields.addWidget(self.mark_start)
        fields.addWidget(self.mark_end)
        fields.addWidget(self.range_clear)
        fields.addStretch(1)
        range_layout.addLayout(fields)
        self.range_hint = label("", "muted")
        self.range_hint.setWordWrap(True)
        range_layout.addWidget(self.range_hint)
        self.range_panel.setVisible(False)
        message_layout.addWidget(self.range_panel)
        message_layout.addStretch(7)

        self.body = QStackedWidget()
        self.body.addWidget(self.sheet)
        self.body.addWidget(message)
        self.body.setMaximumWidth(960)
        layout.addWidget(self.body, 1)

        # Проигрыватель под текстом
        self.player = PlayerBar()
        self.player.position_changed.connect(self._on_player_position)
        self.player.started.connect(self._on_player_started)
        self.player.rate_changed.connect(lambda rate: self._settings.setValue("rate", rate))
        self.player_row = QWidget()
        self.player_row.setMaximumWidth(960)
        player_layout = QVBoxLayout(self.player_row)
        player_layout.setContentsMargins(0, 12, 0, 0)
        player_layout.addWidget(self.player)
        self.player_row.setVisible(False)
        layout.addWidget(self.player_row)

        self.pages.addWidget(page)
        return content

    # ------------------------------------------------------------------ #
    # Тема
    # ------------------------------------------------------------------ #

    @staticmethod
    def _system_palette() -> theme.Palette:
        hints = QGuiApplication.styleHints()
        scheme = hints.colorScheme() if hasattr(hints, "colorScheme") else None
        return theme.DARK if scheme == Qt.ColorScheme.Dark else theme.LIGHT

    def _on_scheme_changed(self, *_args) -> None:
        self._palette = self._system_palette()
        self._apply_theme()
        self._render_selected()

    def _apply_theme(self) -> None:
        p = self._palette
        QGuiApplication.instance().setStyleSheet(theme.stylesheet(p))
        self.mark.setPixmap(theme.mark_pixmap(20, self.devicePixelRatioF()))
        icons = {
            self.menu_button: ("ellipsis", p.secondary),
            self.add_button: ("plus", p.secondary),
            self.link_button: ("link", p.secondary),
            self.search_button: ("search", p.secondary),
            self.copy_button: ("copy", p.secondary),
            self.save_button: ("save", p.secondary),
            self.translate_button: ("languages", p.secondary),
            self.stop_button: ("square", p.text),
            self.search_prev: ("chevron-up", p.secondary),
            self.search_next: ("chevron-down", p.secondary),
            self.search_close: ("x", p.secondary),
        }
        for widget, (name, color) in icons.items():
            widget.setIcon(theme.icon(name, color, disabled=p.muted))
            widget.setIconSize(QSize(16, 16))
        self.search_field.set_icon(theme.icon("search", p.muted))
        self.link_field.set_icon(theme.icon("link", p.muted))
        self.player.apply_palette(p)
        for row in self._rows.values():
            row.apply_palette(p)

    # ------------------------------------------------------------------ #
    # Настройки
    # ------------------------------------------------------------------ #

    def _restore_settings(self) -> None:
        s = self._settings
        self.language.set_value(s.value("language", "auto"))
        self.quality.set_value(s.value("quality", "accurate"))
        speakers = s.value("speakers", "auto")
        self.speakers.set_value(int(speakers) if str(speakers).isdigit() else speakers)
        self.timestamps.setChecked(s.value("timestamps", True, type=bool))
        self.autosave.setChecked(s.value("autosave", False, type=bool))
        try:
            self.player.set_rate(float(s.value("rate", 1.0)))
        except (TypeError, ValueError):
            self.player.set_rate(1.0)
        geometry = s.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

    def _store_settings(self) -> None:
        s = self._settings
        s.setValue("language", self.language.value())
        s.setValue("quality", self.quality.value())
        s.setValue("speakers", self.speakers.value())
        s.setValue("timestamps", self.timestamps.isChecked())
        s.setValue("autosave", self.autosave.isChecked())
        s.setValue("geometry", self.saveGeometry())
        s.sync()

    def _options(self) -> dict[str, Any]:
        return {
            "language": self.language.value(),
            "quality": self.quality.value(),
            "speakers": self.speakers.value(),
        }

    # ------------------------------------------------------------------ #
    # Очередь файлов
    # ------------------------------------------------------------------ #

    def add_paths(self, paths: list[str]) -> None:
        """Добавляет файлы (и содержимое папок) в очередь. Обработку не запускает."""
        first_new: str | None = None
        for raw in paths:
            path = Path(raw)
            if path.is_dir():
                found = []
                for folder, _dirs, names in os.walk(path):
                    for name in sorted(names):
                        if Path(name).suffix.lower() in SUPPORTED_EXTENSIONS:
                            found.append(Path(folder) / name)
                    if len(found) >= FOLDER_LIMIT:
                        break
                candidates = found[:FOLDER_LIMIT]
            elif path.is_file():
                candidates = [path]
            else:
                continue
            for candidate in candidates:
                item_id = self._add_file(candidate)
                first_new = first_new or item_id
        if first_new:
            self._select(first_new)
        self._refresh_actions()
        log.info("получено путей: %d, файлов в очереди: %d", len(paths), len(self._items))

    def add_paths_and_raise(self, paths: list[str]) -> None:
        self.add_paths(paths)
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _add_file(self, path: Path) -> str:
        path = path.resolve()
        for existing in self._items.values():
            if existing.path == path and existing.state in ("new", "queued", "running"):
                return existing.id  # уже в очереди — второй раз не добавляем
        item = Item(uuid.uuid4().hex[:12], path, kind_of(path))
        if item.kind is None:
            item.state, item.error = "error", why_unsupported(path)
        self._items[item.id] = item
        self._insert_row(item)
        return item.id

    def add_links(self, urls: list[str]) -> None:
        """Добавляет ссылки в очередь. Скачивание начнётся по «Конвертировать»."""
        first: str | None = None
        for url in urls:
            item_id = self._add_link(url.strip())
            first = first or item_id
        if first:
            self._select(first)
        self._refresh_actions()
        log.info("получено ссылок: %d, файлов в очереди: %d", len(urls), len(self._items))

    def _add_link(self, url: str) -> str:
        for existing in self._items.values():
            if existing.url == url and existing.state in ("new", "queued", "running"):
                return existing.id  # эта ссылка уже ждёт
        item = Item(uuid.uuid4().hex[:12], None, "link", url=url)
        self._items[item.id] = item
        self._insert_row(item)
        return item.id

    def _insert_row(self, item: Item) -> None:
        row = FileRow(item.id, item.name, item.kind or "document")
        row.apply_palette(self._palette)
        row.clicked.connect(self._select)
        row.remove_requested.connect(self._remove)
        row.menu_requested.connect(self._open_row_menu)
        list_item = QListWidgetItem()
        list_item.setSizeHint(QSize(0, ROW_HEIGHT))
        list_item.setData(Qt.ItemDataRole.UserRole, item.id)
        self.files.addItem(list_item)
        self.files.setItemWidget(list_item, row)
        self._rows[item.id], self._list_items[item.id] = row, list_item
        self._update_row(item)
        self.files_stack.setCurrentWidget(self.files)

    def _remove(self, item_id: str) -> None:
        item = self._items.get(item_id)
        if item is None:
            return
        if item.dirty and not self._confirm(
            f"В тексте «{item.name}» есть несохранённые правки. Убрать файл из списка?"
        ):
            return
        self._items.pop(item_id)
        if item.state in ("queued", "running"):
            self._runner.remove(item_id)
        if item.translating:
            self._runner.remove(f"{item_id}:tr")
        if self.player.source == item.path:
            self.player.unload()
        list_item = self._list_items.pop(item_id)
        self._rows.pop(item_id)
        self.files.takeItem(self.files.row(list_item))
        if self._selected == item_id:
            self._selected = None
            current = self.files.currentItem()
            if current is not None:
                self._select(current.data(Qt.ItemDataRole.UserRole))
        if not self._items:
            self.files_stack.setCurrentWidget(self.files_hint)
        self._show_selected()
        self._refresh_actions()

    def _remove_selected(self) -> None:
        if self._selected:
            self._remove(self._selected)

    def _select(self, item_id: str) -> None:
        if item_id not in self._items:
            return
        self._selected = item_id
        for other, row in self._rows.items():
            row.set_selected(other == item_id)
        list_item = self._list_items[item_id]
        if self.files.currentItem() is not list_item:
            self.files.setCurrentItem(list_item)
        self._show_selected()

    def _on_current_changed(self, current: QListWidgetItem | None, _previous) -> None:
        if current is not None:
            item_id = current.data(Qt.ItemDataRole.UserRole)
            if item_id != self._selected:
                self._select(item_id)

    def _choose_files(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in sorted(SUPPORTED_EXTENSIONS))
        start = self._settings.value("last_folder", str(Path.home()))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Выберите файлы", start, f"Записи, видео и документы ({patterns});;Все файлы (*)"
        )
        if paths:
            self._settings.setValue("last_folder", str(Path(paths[0]).parent))
            self.add_paths(paths)

    # ------------------------------------------------------------------ #
    # Запуск и остановка
    # ------------------------------------------------------------------ #

    def _convert(self) -> None:
        options = self._options()
        jobs = []
        for item in self._items.values():
            if item.state == "new":
                item.state, item.live, item.value, item.stage = "queued", [], 0.0, ""
                job: dict[str, Any] = {"id": item.id, "options": dict(options)}
                if item.start is not None:
                    job["options"]["start"] = item.start
                if item.end is not None:
                    job["options"]["end"] = item.end
                if item.path is not None:
                    job["path"] = str(item.path)
                if item.url:
                    job["url"] = item.url  # скачанный раньше звук используется снова
                jobs.append(job)
                self._update_row(item)
        if jobs:
            self._runner.enqueue(jobs)
        self._store_settings()
        self._show_selected()
        self._refresh_actions()

    def _stop(self) -> None:
        self._runner.stop()
        for item in self._items.values():
            if item.translating:
                item.translating, item.pending_tr = None, None
                item.stage, item.value, item.detail = "", 0.0, ""
                self._update_row(item)
            if item.state in ("queued", "running"):
                item.state, item.stage, item.value, item.detail = "new", "", 0.0, ""
                self._update_row(item)
        self._show_selected()
        self._refresh_actions()

    def _again(self, item_id: str) -> None:
        item = self._items.get(item_id)
        if item is None or item.kind is None or item.state in ("queued", "running"):
            return
        if item.history and not self._confirm("Ваши правки в тексте пропадут. Конвертировать файл заново?"):
            return
        if self.player.source == item.path:
            self.player.unload()
        if item.translating:
            return  # сначала пусть закончится перевод
        item.state, item.result, item.error, item.view = "new", None, "", None
        item.saved_path, item.autosaved, item.dirty, item.history = None, False, False, []
        item.live, item.names = [], {}
        self._update_row(item)
        self._show_selected()
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        pending = sum(item.state == "new" for item in self._items.values())
        if not pending and self.convert_button.hasFocus():
            # Иначе фокус с выключенной кнопки перескочит на «⋯» с жёлтой рамкой.
            self.files.setFocus()
        self.convert_button.setEnabled(pending > 0)
        self.stop_button.setVisible(self._runner.running)

    # ------------------------------------------------------------------ #
    # События обработчика
    # ------------------------------------------------------------------ #

    def _job_item(self, job_id: str) -> tuple[Item | None, bool]:
        base, _sep, kind = job_id.partition(":")
        return self._items.get(base), kind == "tr"

    def _on_started(self, item_id: str) -> None:
        item, translation = self._job_item(item_id)
        if translation:
            if item is not None:
                self._update_row(item)
            self._refresh_actions()
            return
        if item is not None:
            item.state = "running"
            self._update_row(item)
            if item_id == self._selected:
                self._show_selected()
        self._refresh_actions()

    def _on_progress(self, item_id: str, stage: str, value: float, done, total) -> None:
        item, translation = self._job_item(item_id)
        if item is None:
            return
        if translation:
            item.stage, item.value = stage, value
            item.detail = f"{done // 1_000_000} из {total // 1_000_000} МБ" if total else ""
            self._update_row(item)
            return
        item.stage, item.value = stage, value
        item.detail = f"{done // 1_000_000} из {total // 1_000_000} МБ" if total else ""
        self._update_row(item)
        if item_id == self._selected:
            self.meta.set_full_text(self._meta_text(item))

    def _on_segment(self, item_id: str, _start: float, _end: float, text: str) -> None:
        item = self._items.get(item_id)
        if item is None or not text:
            return
        item.live.append(text)
        if item_id == self._selected and item.state == "running":
            self.body.setCurrentWidget(self.sheet)
            self.sheet.append_live(self._palette, text)

    def _on_finished(self, item_id: str, result: dict) -> None:
        item, translation = self._job_item(item_id)
        if item is None:
            return
        if translation:
            self._apply_translation(item, result)
            return
        item.state, item.result, item.live = "done", result, []
        if self.autosave.isChecked():
            self._autosave(item)
        self._update_row(item)
        if item_id == self._selected:
            self._show_selected()
        self._refresh_actions()

    def _on_failed(self, item_id: str, message: str) -> None:
        item, translation = self._job_item(item_id)
        if item is None:
            return
        if translation:
            item.translating, item.pending_tr = None, None
            item.stage, item.value, item.detail = "", 0.0, ""
            self._update_row(item)
            if item.id == self._selected:
                self._refresh_speakers(item)
            self._refresh_actions()
            QMessageBox.warning(self, APP_TITLE, f"Не удалось перевести.\n{message}")
            return
        item.state, item.error = "error", message
        self._update_row(item)
        if item_id == self._selected:
            self._show_selected()
        self._refresh_actions()

    # ------------------------------------------------------------------ #
    # Что показано
    # ------------------------------------------------------------------ #

    def _current_item(self) -> Item | None:
        return self._items.get(self._selected or "")

    def _status_text(self, item: Item) -> tuple[str, str]:
        if item.state == "new":
            if item.start is not None or item.end is not None:
                return f"ждёт запуска · {range_label(item.start, item.end)}", ""
            return "ждёт запуска", ""
        if item.state == "queued":
            return "в очереди", ""
        if item.state == "running":
            stage = STAGES.get(item.stage, "готовлюсь")
            if item.stage == "download" and item.detail:
                return f"{stage} · {item.detail}", "active"
            if item.stage == "fetch":
                return (f"{stage} · {int(item.value * 100)}%" if item.detail else stage), "active"
            if item.stage in ("recognize", "speakers", "decode"):
                return f"{stage} · {int(item.value * 100)}%", "active"
            return stage, "active"
        if item.state == "done" and item.translating:
            stage = {"download": "скачиваю модель перевода", "load": "загружаю модель перевода"}.get(
                item.stage, "перевожу"
            )
            if item.stage == "download" and item.detail:
                return f"{stage} · {item.detail}", "active"
            if item.stage == "translate":
                return f"{stage} · {int(item.value * 100)}%", "active"
            return stage, "active"
        if item.state == "done":
            result = item.result or {}
            if result.get("kind") == "media":
                return f"готово · {duration_label(result.get('duration', 0))}", ""
            return "готово", ""
        return "ошибка", "error"

    def _update_row(self, item: Item) -> None:
        row = self._rows.get(item.id)
        if row is None:
            return
        text, state = self._status_text(item)
        row.set_status(text, state)
        row.set_progress(item.value if (item.state == "running" or item.translating) else None)
        row.setToolTip(item.error if item.state == "error" else (item.url or str(item.path)))

    @staticmethod
    def _speaker_ids(item: Item) -> list[int]:
        utterances = (item.result or {}).get("utterances", [])
        return sorted({u["speaker"] for u in utterances if u.get("speaker") is not None})

    def _meta_text(self, item: Item) -> str:
        if item.state == "running":
            return self._status_text(item)[0]
        result = item.result
        if item.state != "done" or not result:
            return item.url or str(item.path.parent)
        parts: list[str] = [host_of(item.url)] if item.url else []
        if result["kind"] == "media":
            if result.get("range"):
                parts.append("фрагмент " + range_label(*result["range"]))
            parts.append(duration_label(result["duration"]))
            code = result.get("language") or ""
            parts.append(LANGUAGE_NAMES.get(code, code))
            count = len(self._speaker_ids(item))
            if count == 1:
                parts.append("1 говорящий")
            elif count > 1:
                parts.append(f"{count} говорящих")
        else:
            parts.append(f"{len(result.get('text', '')):,} знаков".replace(",", " "))
        if item.view:
            parts.append(f"перевод: {LANGUAGE_NAMES.get(item.view, item.view)}")
        if item.dirty:
            parts.append("правки не сохранены")
        elif item.saved_path is not None:
            parts.append(f"сохранено: {item.saved_path.name}")
        return " · ".join(part for part in parts if part)

    def _utterances(self, item: Item, original: bool = False) -> list[Utterance]:
        """Абзацы в той версии, что на экране (или в оригинале)."""
        view = None if original else item.view
        paragraphs = []
        for u in (item.result or {}).get("utterances", []):
            text = u["text"]
            if view:
                text = (u.get("tr") or {}).get(view) or text
            paragraphs.append(
                Utterance(u["start"], u["end"], u.get("speaker"), text, u.get("first", 0), u.get("last", 0))
            )
        return paragraphs

    def _document_text(self, item: Item, original: bool = False) -> str:
        result = item.result or {}
        if item.view and not original:
            return (result.get("translations") or {}).get(item.view) or result.get("text", "")
        return result.get("text", "")

    @staticmethod
    def _translation_languages(item: Item) -> list[str]:
        result = item.result or {}
        if result.get("kind") == "media":
            found = {lang for u in result.get("utterances", []) for lang in (u.get("tr") or {})}
        else:
            found = set(result.get("translations") or {})
        return [lang for lang, _title in TRANSLATION_TARGETS if lang in found]

    def _fill_view_combo(self, item: Item, languages: list[str]) -> None:
        if item.view not in languages:
            item.view = None
        combo = self.view_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Оригинал", None)
        for lang in languages:
            combo.addItem(TRANSLATION_NAMES.get(lang, lang), lang)
        combo.set_value(item.view)
        combo.blockSignals(False)

    def _on_view_changed(self, _index: int) -> None:
        item = self._current_item()
        if item is None or item.state != "done":
            return
        item.view = self.view_combo.value()
        self.meta.set_full_text(self._meta_text(item))
        self._render(item)

    def _refresh_speakers(self, item: Item) -> None:
        """Строка над текстом: говорящие, версия текста и «Перевести»."""
        ids = self._speaker_ids(item) if item.is_media_done else []
        self.speaker_scroll.setVisible(bool(ids))
        if ids:
            self.speaker_names.set_speakers(ids, item.names, self._palette)
        done = item.state == "done"
        self.translate_button.setVisible(done)
        self.translate_button.setEnabled(done and item.translating is None)
        self.translate_button.setText(ICON_GAP + ("Перевожу…" if item.translating else "Перевести"))
        languages = self._translation_languages(item) if done else []
        self._fill_view_combo(item, languages)
        self.view_combo.setVisible(bool(languages))
        self.tools_row.setVisible(bool(ids) or done)
        self.speaker_gap.setVisible(bool(ids) or done)

    def _show_selected(self) -> None:
        item = self._current_item()
        if item is None:
            self.pages.setCurrentIndex(0)
            self.player.unload()
            self.player_row.setVisible(False)
            self._starts, self._heard = [], False
            return
        self.pages.setCurrentIndex(1)
        self.title.set_full_text(item.name)
        self.meta.set_full_text(self._meta_text(item))
        done = item.state == "done"
        for widget in (self.copy_button, self.save_button, self.search_button):
            widget.setEnabled(done)
        self._refresh_speakers(item)
        notes = [(item.result or {}).get(key) for key in ("note", "tr_note")] if done else []
        note = ". ".join(n for n in notes if n)
        self.note.setText(note or "")
        self.note.setVisible(bool(note))

        listen = item.playable and (item.is_media_done or item.state == "new")
        if listen:
            if self.player.source != item.path:
                self._heard = False
                self.player.load(item.path)
        else:
            self.player.unload()
            self._heard = False
        self.player_row.setVisible(listen)
        self._show_range(item)

        if done:
            self.body.setCurrentWidget(self.sheet)
            self._render(item)
        elif item.state == "running" and item.kind != "document":
            self._starts = []
            self.body.setCurrentWidget(self.sheet)
            self.sheet.show_plain(self._palette, "\n".join(item.live), quiet=True)
            bar = self.sheet.verticalScrollBar()
            bar.setValue(bar.maximum())
        else:
            self._starts = []
            titles = {
                "new": (
                    ("Видео ждёт запуска", "Выберите настройки слева и нажмите «Конвертировать» — "
                     "звук скачается и расшифруется")
                    if item.url else
                    ("Файл ждёт запуска", "Выберите настройки слева и нажмите «Конвертировать»")
                ),
                "queued": ("Файл в очереди", "Он начнётся, когда закончатся предыдущие"),
                "running": ("Читаю документ", ""),
                "error": ("Не получилось", item.error),
            }
            title, text = titles[item.state]
            self.message_title.setText(title)
            self.message_text.setText(text)
            self.body.setCurrentIndex(1)

        if self.search_row.isVisible():
            if done:
                self._update_search_count()
            else:
                self._close_search()

    def _render(self, item: Item) -> None:
        result = item.result or {}
        if result.get("kind") == "media":
            utterances = self._utterances(item)
            self.sheet.show_transcript(
                self._palette, utterances, item.names,
                self.timestamps.isChecked(), result.get("duration", 0.0),
            )
            self._starts = [u.start for u in utterances]
            self._sync_highlight()
        else:
            self._starts = []
            self.sheet.show_plain(self._palette, self._document_text(item))
        if self.search_row.isVisible():
            self._update_search_count()

    def _render_selected(self, *_args) -> None:
        item = self._current_item()
        if item is not None and item.state == "done":
            self._render(item)

    def _on_renamed(self, speaker: int, name: str) -> None:
        item = self._current_item()
        if item is None:
            return
        if name:
            item.names[speaker] = name
        else:
            item.names.pop(speaker, None)
        self._rename_timer.start()

    # ------------------------------------------------------------------ #
    # Проигрыватель
    # ------------------------------------------------------------------ #

    def _play_paragraph(self, index: int) -> None:
        item = self._current_item()
        if item is None or not item.is_media_done:
            return
        utterances = item.result["utterances"]
        if 0 <= index < len(utterances):
            self.player.play_from(max(0.0, utterances[index]["start"] - LEAD_IN))

    def _on_player_started(self) -> None:
        self._heard = True

    def _paragraph_at_time(self, seconds: float) -> int:
        return bisect.bisect_right(self._starts, seconds + LEAD_IN + 0.05) - 1

    def _on_player_position(self, seconds: float) -> None:
        if self._heard and self._starts:
            self.sheet.set_current(self._paragraph_at_time(seconds), self.player.is_playing())

    def _sync_highlight(self) -> None:
        if self._heard and self._starts:
            self.sheet.set_current(self._paragraph_at_time(self.player.position()), False)
        else:
            self.sheet.set_current(-1, False)

    def _toggle_play(self) -> None:
        if self.player_row.isVisible() and self.sheet.editing < 0:
            self.player.toggle()

    # ------------------------------------------------------------------ #
    # Правки
    # ------------------------------------------------------------------ #

    def _change(self, mutate: Callable[[list[dict]], None]) -> None:
        item = self._current_item()
        if item is None or not item.is_media_done:
            return
        if item.translating:
            QToolTip.showText(
                self.sheet.mapToGlobal(self.sheet.rect().center()),
                "Пока идёт перевод, текст менять нельзя", self.sheet,
            )
            return
        utterances = item.result["utterances"]
        item.history.append([{**u, "tr": dict(u["tr"])} if "tr" in u else dict(u) for u in utterances])
        del item.history[:-HISTORY_LIMIT]
        mutate(utterances)
        self._after_change(item)

    def _after_change(self, item: Item) -> None:
        item.dirty = True
        if item.autosaved and item.saved_path is not None:
            self._write(item, item.saved_path, srt=False, original=True)
        if item.id == self._selected:
            self._refresh_speakers(item)
            self.meta.set_full_text(self._meta_text(item))
            self._render(item)

    def _on_paragraph_edited(self, index: int, text: str) -> None:
        if not text:
            self._delete_paragraph(index)
            return
        item = self._current_item()
        view = item.view if item is not None else None

        def apply(utterances: list[dict]) -> None:
            paragraph = utterances[index]
            if view:
                paragraph.setdefault("tr", {})[view] = text
            else:
                paragraph["text"] = text
                paragraph.pop("tr", None)  # прежний перевод этого абзаца больше не годится

        self._change(apply)

    def _set_speaker(self, index: int, speaker: int) -> None:
        self._change(lambda utterances: utterances[index].__setitem__("speaker", speaker))

    def _delete_paragraph(self, index: int) -> None:
        self._change(lambda utterances: utterances.pop(index))

    def _undo(self) -> None:
        item = self._current_item()
        if item is None or not item.history or self.sheet.editing >= 0:
            return
        item.result["utterances"] = item.history.pop()
        self._after_change(item)

    def _open_paragraph_menu(self, index: int, position) -> None:
        self._build_paragraph_menu(index).exec(position)

    def _build_paragraph_menu(self, index: int):
        item = self._current_item()
        menu = styled_menu(self)
        if self.sheet.textCursor().hasSelection():
            menu.addAction("Копировать выделенное").triggered.connect(self.sheet.copy)
        if item is not None and item.is_media_done and index >= 0:
            utterances = item.result["utterances"]
            if index < len(utterances):
                paragraph = utterances[index]
                if not menu.isEmpty():
                    menu.addSeparator()
                menu.addAction("Слушать отсюда").triggered.connect(
                    lambda: self._play_paragraph(index)
                )
                menu.addAction("Исправить текст\tдвойной щелчок").triggered.connect(
                    lambda: self.sheet.start_edit(index)
                )
                ids = self._speaker_ids(item)
                if ids:
                    who = styled_menu(menu)
                    who.setTitle("Это сказал(а)")
                    for speaker in ids:
                        action = who.addAction(speaker_name(speaker, item.names))
                        action.setCheckable(True)
                        action.setChecked(speaker == paragraph.get("speaker"))
                        action.triggered.connect(
                            lambda _checked=False, s=speaker: self._set_speaker(index, s)
                        )
                    who.addSeparator()
                    who.addAction("Новый говорящий").triggered.connect(
                        lambda: self._set_speaker(index, max(ids) + 1)
                    )
                    menu.addMenu(who)
                shown = self._utterances(item)[index].text
                menu.addAction("Копировать абзац").triggered.connect(
                    lambda: QGuiApplication.clipboard().setText(shown)
                )
                menu.addSeparator()
                menu.addAction("Удалить абзац").triggered.connect(
                    lambda: self._delete_paragraph(index)
                )
        if item is not None and item.history:
            if not menu.isEmpty():
                menu.addSeparator()
            menu.addAction("Отменить последнюю правку\tCtrl+Z").triggered.connect(self._undo)
        if menu.isEmpty():
            menu.addAction("Выделить всё").triggered.connect(self.sheet.selectAll)
        return menu

    # ------------------------------------------------------------------ #
    # Поиск
    # ------------------------------------------------------------------ #

    def _open_search(self) -> None:
        item = self._current_item()
        if item is None or item.state != "done":
            return
        self.search_row.setVisible(True)
        self.search_field.setFocus()
        self.search_field.selectAll()
        self._on_search_text(self.search_field.text())

    def _close_search(self) -> None:
        self.search_row.setVisible(False)
        self.sheet.set_search("")
        self.sheet.setFocus()

    def _on_search_text(self, text: str) -> None:
        self.sheet.set_search(text.strip())
        self._update_search_count()

    def _step_search(self, delta: int) -> None:
        self.sheet.step_search(delta)
        self._update_search_count()

    def _update_search_count(self) -> None:
        current, total = self.sheet.search_position()
        if not self.search_field.text().strip():
            text = ""
        elif total == 0:
            text = "нет совпадений"
        else:
            text = f"{current} из {total}"
        self.search_count.setText(text)
        self.search_prev.setEnabled(total > 1)
        self.search_next.setEnabled(total > 1)

    # ------------------------------------------------------------------ #
    # Копирование и сохранение
    # ------------------------------------------------------------------ #

    def _text_of(self, item: Item, original: bool = False) -> str:
        result = item.result or {}
        if result.get("kind") == "media":
            return render_text(
                self._utterances(item, original), item.names, self.timestamps.isChecked(),
                result.get("duration", 0.0),
            )
        return self._document_text(item, original)

    def _srt_of(self, item: Item) -> str:
        words = [Word(*w) for w in (item.result or {}).get("words", [])]
        return render_srt(cues_for(self._utterances(item), words), item.names)

    def _write(self, item: Item, target: Path, srt: bool, original: bool = False) -> bool:
        try:
            text = self._srt_of(item) if srt else self._text_of(item, original)
            target.write_text(text, encoding="utf-8")
        except OSError as exc:
            log.warning("не удалось сохранить %s: %s", target, exc)
            return False
        item.saved_path, item.dirty = target, False
        return True

    def _copy(self) -> None:
        item = self._current_item()
        if item is None or item.state != "done":
            return
        QGuiApplication.clipboard().setText(self._text_of(item))
        self.copy_button.setText(ICON_GAP + "Скопировано")
        QTimer.singleShot(1500, lambda: self.copy_button.setText(ICON_GAP + "Копировать"))

    def _save(self) -> None:
        item = self._current_item()
        if item is None or item.state != "done":
            return
        self.sheet.commit_edit()
        filters = "Текст (*.txt)"
        if (item.result or {}).get("kind") == "media":
            filters += ";;Субтитры (*.srt)"
        suffix = f" ({item.view})" if item.view else ""  # перевод — с пометкой языка
        if item.url or item.path is None:
            folder = Path(self._settings.value("save_folder", str(Path.home() / "Documents")))
            suggested = str(folder / f"{safe_filename(item.name)}{suffix}.txt")
        else:
            suggested = str(item.path.with_name(f"{item.path.stem}{suffix}.txt"))
        path, chosen = QFileDialog.getSaveFileName(self, "Сохранить текст", suggested, filters)
        if not path:
            return
        target = Path(path)
        as_srt = target.suffix.lower() == ".srt" or (chosen.startswith("Субтитры") and not target.suffix)
        if not target.suffix:
            target = target.with_suffix(".srt" if as_srt else ".txt")
        if not self._write(item, target, as_srt):
            QMessageBox.warning(self, APP_TITLE, f"Не удалось сохранить файл\n{target}")
            return
        item.autosaved = False  # дальше правки не пишутся молча в другой файл
        self._settings.setValue("save_folder", str(target.parent))
        self.meta.set_full_text(self._meta_text(item))

    def _autosave(self, item: Item) -> None:
        if item.url or item.path is None:
            downloads = Path.home() / "Downloads"
            folder = downloads if downloads.is_dir() else Path.home() / "Documents"
            base = folder / f"{safe_filename(item.name)}.txt"
        else:
            base = item.path.with_suffix(".txt")
        target = base
        number = 2
        while target.exists():  # чужой файл не перезаписываем
            target = base.with_name(f"{base.stem} ({number}).txt")
            number += 1
        item.autosaved = self._write(item, target, srt=False)

    # ------------------------------------------------------------------ #
    # Меню
    # ------------------------------------------------------------------ #

    def _open_row_menu(self, item_id: str, position) -> None:
        menu = self._build_row_menu(item_id)
        if menu is not None:
            menu.exec(position)

    def _build_row_menu(self, item_id: str):
        item = self._items.get(item_id)
        if item is None:
            return None
        menu = styled_menu(self)
        again = menu.addAction("Конвертировать заново")
        again.setEnabled(item.state in ("done", "error") and item.kind is not None)
        again.triggered.connect(lambda: self._again(item_id))
        if item.url:
            menu.addAction("Открыть ссылку в браузере").triggered.connect(
                lambda: QDesktopServices.openUrl(QUrl(item.url))
            )
            menu.addAction("Копировать ссылку").triggered.connect(
                lambda: QGuiApplication.clipboard().setText(item.url)
            )
        else:
            show = menu.addAction("Показать в папке")
            show.triggered.connect(lambda: self._reveal(item.path))
        menu.addSeparator()
        remove = menu.addAction("Убрать из списка")
        remove.triggered.connect(lambda: self._remove(item_id))
        return menu

    def _open_app_menu(self) -> None:
        menu = styled_menu(self)
        toggle = QAction("Пункт «Конвертировать в txt» в меню правой кнопки", menu)
        toggle.setCheckable(True)
        toggle.setChecked(shellmenu.installed())
        toggle.toggled.connect(self._toggle_context_menu)
        menu.addAction(toggle)
        menu.addSeparator()
        update = menu.addAction("Обновить загрузчик видео")
        update.setEnabled(self._updater is None and not self._runner.running)
        update.triggered.connect(self._update_downloader)
        menu.addSeparator()
        menu.addAction("Папка с моделями").triggered.connect(lambda: self._open_folder(models_dir()))
        menu.addAction("Журнал работы").triggered.connect(lambda: self._open_folder(log_dir()))
        menu.exec(self.menu_button.mapToGlobal(self.menu_button.rect().bottomLeft()))

    def _toggle_context_menu(self, enabled: bool) -> None:
        try:
            shellmenu.install() if enabled else shellmenu.uninstall()
        except OSError as exc:
            QMessageBox.warning(self, APP_TITLE, f"Не удалось изменить меню правой кнопки\n{exc}")
            return
        self._settings.setValue("context_menu", enabled)

    @staticmethod
    def _open_folder(path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    @staticmethod
    def _reveal(path: Path) -> None:
        import subprocess

        subprocess.Popen(["explorer", "/select,", str(path)])

    # ------------------------------------------------------------------ #
    # Перевод
    # ------------------------------------------------------------------ #

    def _open_translate_menu(self) -> None:
        menu = self._build_translate_menu()
        if menu is not None:
            menu.exec(self.translate_button.mapToGlobal(self.translate_button.rect().bottomLeft()))

    def _build_translate_menu(self):
        item = self._current_item()
        if item is None or item.state != "done" or item.translating:
            return None
        have = self._translation_languages(item)
        menu = styled_menu(self)
        for lang, title in TRANSLATION_TARGETS:
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(lang in have)
            action.triggered.connect(lambda _checked=False, target=lang: self._start_translation(target))
        return menu

    def _start_translation(self, target: str) -> None:
        item = self._current_item()
        if item is None or item.state != "done" or item.translating:
            return
        self.sheet.commit_edit()
        result = item.result
        if result["kind"] == "media":
            utterances = result["utterances"]
            # Переводим только то, чего ещё нет на этом языке (например, после правок).
            indices = [i for i, u in enumerate(utterances) if not (u.get("tr") or {}).get(target)]
            texts = [utterances[i]["text"] for i in indices]
            hint = result.get("language")
        else:
            indices = None
            texts = [] if (result.get("translations") or {}).get(target) else [result.get("text", "")]
            hint = None
        if not texts:
            self._show_version(item, target)  # уже переведено — просто показываем
            return
        item.translating, item.pending_tr = target, indices
        item.stage, item.value, item.detail = "", 0.0, ""
        self._runner.enqueue([{
            "id": f"{item.id}:tr",
            "kind": "translate",
            "target": target,
            "quality": self.quality.value(),
            "texts": texts,
            "hint": hint if hint in ("uk", "ru", "en") else None,
        }])
        self._update_row(item)
        self._refresh_speakers(item)
        self._refresh_actions()

    def _apply_translation(self, item: Item, result: dict) -> None:
        target, texts = result["target"], result.get("texts") or []
        if item.result is not None:
            if item.result.get("kind") == "media" and item.pending_tr is not None:
                utterances = item.result["utterances"]
                for index, text in zip(item.pending_tr, texts):
                    if index < len(utterances):
                        utterances[index].setdefault("tr", {})[target] = text
            else:
                item.result.setdefault("translations", {})[target] = texts[0] if texts else ""
            if result.get("note"):
                item.result["tr_note"] = result["note"]
        item.translating, item.pending_tr = None, None
        item.stage, item.value, item.detail = "", 0.0, ""
        self._update_row(item)
        if item.id == self._selected:
            self._show_version(item, target)
        else:
            item.view = target
        self._refresh_actions()

    def _show_version(self, item: Item, view: str | None) -> None:
        item.view = view
        self._refresh_speakers(item)
        self.meta.set_full_text(self._meta_text(item))
        self._render(item)

    # ------------------------------------------------------------------ #
    # Отрезок записи
    # ------------------------------------------------------------------ #

    def _show_range(self, item: Item) -> None:
        """Поля отрезка у записи, которая ждёт запуска."""
        visible = item.state == "new" and item.kind in ("audio", "video", "link")
        focused = QApplication.focusWidget()
        if not visible and focused is not None and self.range_panel.isAncestorOf(focused):
            self.files.setFocus()  # поле прячется — фокус не должен прыгать на «⋯»
        self.range_panel.setVisible(visible)
        if not visible:
            return
        hours = max(item.start or 0.0, item.end or 0.0, self.player.duration) >= 3600
        self.range_start.setText(clock(item.start, hours) if item.start is not None else "")
        self.range_end.setText(clock(item.end, hours) if item.end is not None else "")
        self.range_start.set_invalid(False)
        self.range_end.set_invalid(False)
        can_mark = item.playable
        self.mark_start.setVisible(can_mark)
        self.mark_end.setVisible(can_mark)
        self._update_range_hint(item)

    def _update_range_hint(self, item: Item, problem: str = "") -> None:
        if problem:
            text = problem
        elif item.start is None and item.end is None:
            text = "Время — минуты:секунды, например 5:30 или 1:02:03. Пустые поля — вся запись"
            if not item.playable:
                text += ". Время можно посмотреть на странице видео"
        else:
            text = f"Будет расшифрован отрезок {range_label(item.start, item.end)}"
        self.range_hint.setText(text)

    def _on_range_edited(self) -> None:
        item = self._current_item()
        if item is None or item.state != "new":
            return
        texts = (self.range_start.text().strip(), self.range_end.text().strip())
        start = parse_clock(texts[0]) if texts[0] else None
        end = parse_clock(texts[1]) if texts[1] else None
        bad_start = bool(texts[0]) and start is None
        bad_end = bool(texts[1]) and end is None
        problem = "Время пишется так: 5:30 или 1:02:03" if (bad_start or bad_end) else ""
        known = self.player.duration if self.player.source == item.path else 0.0
        if not problem and known and start is not None and start >= known:
            bad_start, problem = True, f"Запись длится {duration_label(known)}"
        if not problem and start is not None and end is not None and end <= start:
            bad_end, problem = True, "Конец должен быть позже начала"
        self.range_start.set_invalid(bad_start)
        self.range_end.set_invalid(bad_end)
        if problem:
            self._update_range_hint(item, problem)
            return
        if known and end is not None and end > known:
            end = None  # дальше конца записи — значит до конца
        self._set_range(item, start, end)

    def _set_range(self, item: Item, start: float | None, end: float | None) -> None:
        item.start = round(start, 1) if start else None  # 0 — то же, что с начала
        item.end = round(end, 1) if end is not None else None
        self._update_row(item)
        self._show_range(item)

    def _mark_range(self, which: str) -> None:
        item = self._current_item()
        if item is None or item.state != "new" or self.player.source != item.path:
            return
        here = self.player.position()
        start, end = item.start, item.end
        if which == "start":
            start = here
            if end is not None and end <= here:
                end = None
        else:
            end = here
            if start is not None and start >= here:
                start = None
        self._set_range(item, start, end)

    def _clear_range(self) -> None:
        item = self._current_item()
        if item is not None and item.state == "new":
            self._set_range(item, None, None)

    # ------------------------------------------------------------------ #
    # Ссылки
    # ------------------------------------------------------------------ #

    @staticmethod
    def _split_mime(mime) -> tuple[list[str], list[str]]:
        """Файлы с диска и ссылки на сайты из перетаскивания или буфера обмена."""
        files: list[str] = []
        links: list[str] = []
        if mime is None:
            return files, links
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    files.append(url.toLocalFile())
                elif url.scheme() in ("http", "https"):
                    links.append(url.toString())
        if not files and not links and mime.hasText():
            links = find_links(mime.text())
        return files, links

    def _paste(self) -> None:
        """Ctrl+V: ссылки и скопированные в Проводнике файлы попадают в список."""
        files, links = self._split_mime(QGuiApplication.clipboard().mimeData())
        if files:
            self.add_paths(files)
        if links:
            self.add_links(links)
        if not files and not links:
            self._open_link_field()

    def _open_link_field(self) -> None:
        # Поле пустое: ссылку человек вставляет сам — ту, что нужна.
        self.link_row.setVisible(True)
        self.link_field.setFocus()
        self.link_field.selectAll()

    def _close_link_field(self) -> None:
        self.link_row.setVisible(False)
        self.link_field.clear()

    def _mark_link_invalid(self, invalid: bool) -> None:
        if self.link_field.property("invalid") != invalid:
            self.link_field.setProperty("invalid", invalid)
            repolish(self.link_field)

    def _submit_link(self) -> None:
        links = find_links(self.link_field.text())
        if not links:
            self._mark_link_invalid(True)
            QToolTip.showText(
                self.link_field.mapToGlobal(self.link_field.rect().bottomLeft()),
                "Это не похоже на ссылку. Нужна ссылка вида https://…",
                self.link_field,
            )
            return
        self._close_link_field()
        self.add_links(links)

    def _on_source(self, item_id: str, path: str, title: str) -> None:
        """Обработчик скачал звук по ссылке."""
        item = self._items.get(item_id)
        if item is None:
            return
        item.path = Path(path)
        if title:
            item.title = title
        row = self._rows.get(item_id)
        if row is not None:
            row.name.set_full_text(item.name)
        if item_id == self._selected:
            self.title.set_full_text(item.name)

    def _update_downloader(self) -> None:
        uv = shutil.which("uv")
        if uv is None:
            QMessageBox.warning(
                self, APP_TITLE,
                "Не найдена программа uv, через которую ставятся библиотеки. "
                "Обновить загрузчик не получится",
            )
            return
        python = Path(sys.executable).with_name("python.exe")
        self._updater = _Updater(self)
        self._updater.finished.connect(self._downloader_updated)
        self._updater.start(
            [uv, "pip", "install", "--python", str(python), "--upgrade", "yt-dlp[default]"],
            python,
        )
        QToolTip.showText(
            self.menu_button.mapToGlobal(self.menu_button.rect().bottomLeft()),
            "Обновляю загрузчик видео…", self.menu_button,
        )

    def _downloader_updated(self, ok: bool, before: str, after: str, output: str) -> None:
        self._updater = None
        if not ok:
            log.warning("обновление загрузчика не удалось:\n%s", output)
            QMessageBox.warning(
                self, APP_TITLE,
                "Не удалось обновить загрузчик видео. Проверьте интернет и попробуйте ещё раз",
            )
        elif before == after:
            QMessageBox.information(self, APP_TITLE, f"У вас уже последняя версия загрузчика ({after})")
        else:
            QMessageBox.information(self, APP_TITLE, f"Загрузчик видео обновлён: {before} → {after}")

    def _confirm(self, question: str) -> bool:
        answer = QMessageBox.question(
            self, APP_TITLE, question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    # ------------------------------------------------------------------ #
    # Перетаскивание и закрытие
    # ------------------------------------------------------------------ #

    def _set_drop_active(self, active: bool) -> None:
        if self.dropzone.property("active") != active:
            self.dropzone.setProperty("active", active)
            repolish(self.dropzone)

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - имя задаёт Qt
        files, links = self._split_mime(event.mimeData())
        if files or links:
            event.acceptProposedAction()
            self._set_drop_active(True)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drop_active(False)

    def dropEvent(self, event) -> None:  # noqa: N802
        self._set_drop_active(False)
        files, links = self._split_mime(event.mimeData())
        if files or links:
            event.acceptProposedAction()
        if files:
            self.add_paths(files)
        if links:
            self.add_links(links)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.sheet.commit_edit()
        unsaved = [item for item in self._items.values() if item.dirty]
        if unsaved:
            where = (
                f"В тексте «{unsaved[0].name}»" if len(unsaved) == 1
                else f"В {len(unsaved)} файлах"
            )
            if not self._confirm(f"{where} есть несохранённые правки. Закрыть программу без сохранения?"):
                event.ignore()
                return
        if self._runner.running and not self._confirm(
            "Идёт обработка. Остановить её и закрыть программу?"
        ):
            event.ignore()
            return
        self._store_settings()
        self.player.unload()
        self._runner.shutdown()
        event.accept()


class _Updater(QObject):
    """Обновляет загрузчик видео в фоне, не замораживая окно."""

    finished = Signal(bool, str, str, str)  # успех, версия до, версия после, вывод

    def start(self, command: list[str], python: Path) -> None:
        def version() -> str:
            try:
                done = subprocess.run(
                    [str(python), "-c", "import yt_dlp; print(yt_dlp.version.__version__)"],
                    capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW,
                )
                return done.stdout.strip() or "?"
            except (OSError, subprocess.SubprocessError):
                return "?"

        def work() -> None:
            before = version()
            try:
                done = subprocess.run(
                    command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=600, creationflags=CREATE_NO_WINDOW,
                )
                ok, output = done.returncode == 0, (done.stdout + done.stderr)[-4000:]
            except (OSError, subprocess.SubprocessError) as exc:
                ok, output = False, str(exc)
            self.finished.emit(ok, before, version(), output)

        threading.Thread(target=work, daemon=True).start()
