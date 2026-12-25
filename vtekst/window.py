"""The main window: the queue of files, the settings, the sheet with the text and the player."""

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

from PySide6.QtCore import QObject, QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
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

from . import __version__, i18n, models, shellmenu, theme
from .documents import SUPPORTED_EXTENSIONS, kind_of, why_unsupported
from .fetch import find_links, host_of, safe_filename, short_link
from .audio import parse_clock
from .formats import clock, duration_label, range_label, render_srt, render_text, speaker_name
from .i18n import T, app_title, gigabytes, language
from .merge import Utterance, Word, cues_for
from .paths import app_dir, custom_data, launcher_exe, log_dir, models_dir, settings_file
from .procio import CREATE_NO_WINDOW
from .player import PlayerBar
from .runner import Runner
from .runtime import nvidia_folders
from .sheet import TranscriptView
from .translate import NAMES as TRANSLATION_NAMES, TARGETS as TRANSLATION_TARGETS, target_title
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

PROJECT_PAGE = "https://github.com/loollolka/ToText"

# The captions are made by functions and not at import: the language can change at any time.


def spoken_languages() -> list[tuple[str, str]]:
    """The language of the recording: the names are in these languages themselves."""
    english, ukrainian, russian = ("en", "English"), ("uk", "Українська"), ("ru", "Русский")
    first = [ukrainian, russian, english] if language() == "ru" else [english, ukrainian, russian]
    return [("auto", T("Авто", "Auto")), *first,
            ("pl", "Polski"), ("de", "Deutsch"), ("fr", "Français"), ("es", "Español")]


def language_name(code: str) -> str:
    """Which language was recognized; a rare one keeps its code."""
    names = {
        "uk": T("украинский", "Ukrainian"), "ru": T("русский", "Russian"),
        "en": T("английский", "English"), "pl": T("польский", "Polish"),
        "de": T("немецкий", "German"), "fr": T("французский", "French"),
        "es": T("испанский", "Spanish"), "it": T("итальянский", "Italian"),
        "be": T("белорусский", "Belarusian"), "cs": T("чешский", "Czech"),
        "tr": T("турецкий", "Turkish"), "pt": T("португальский", "Portuguese"),
        "nl": T("нидерландский", "Dutch"), "ro": T("румынский", "Romanian"),
        "bg": T("болгарский", "Bulgarian"), "ka": T("грузинский", "Georgian"),
        "kk": T("казахский", "Kazakh"), "ja": T("японский", "Japanese"),
        "zh": T("китайский", "Chinese"), "ko": T("корейский", "Korean"),
        "ar": T("арабский", "Arabic"), "hi": T("хинди", "Hindi"),
    }
    return names.get(code, code)


def qualities() -> list[tuple[str, str]]:
    return [("accurate", T("Точно", "Accurate")), ("fast", T("Быстро", "Fast"))]


def speaker_options() -> list[tuple[Any, str]]:
    return [("auto", T("Авто", "Auto")), ("off", T("Не разделять", "Do not separate"))] + [
        (n, str(n)) for n in range(2, 11)
    ]


def stage_name(stage: str) -> str:
    return {
        "decode": T("читаю звук", "reading the sound"),
        "download": T("скачиваю модель", "downloading the model"),
        "load": T("загружаю модель", "loading the model"),
        "recognize": T("распознаю речь", "recognizing speech"),
        "speakers": T("разделяю по говорящим", "separating the speakers"),
        "extract": T("читаю документ", "reading the document"),
        "fetch": T("скачиваю видео", "downloading the video"),
        "translate": T("перевожу", "translating"),
    }.get(stage, T("готовлюсь", "getting ready"))


def amount(done: int, total: int) -> str:
    """12 of 340 MB"""
    a, b = done // 1_000_000, total // 1_000_000
    return T(f"{a} из {b} МБ", f"{a} of {b} MB")


FOLDER_LIMIT = 2000
HISTORY_LIMIT = 50
LEAD_IN = 0.2  # play a paragraph from a bit before its start, so as not to swallow the first syllable

log = logging.getLogger(__name__)


@dataclass
class Item:
    """A file in the queue and everything known about it."""

    id: str
    path: Path | None  # for a link, the downloaded sound; None until it is downloaded
    kind: str | None  # audio, video, document, link or None: the format is not supported
    state: str = "new"  # new, queued, running, done, error
    stage: str = ""
    value: float = 0.0
    detail: str = ""
    error: str = ""
    result: dict[str, Any] | None = None
    names: dict[int, str] = field(default_factory=dict)
    live: list[str] = field(default_factory=list)
    saved_path: Path | None = None  # where the text was saved last time
    autosaved: bool = False  # saved next to the file automatically: corrections go there too
    dirty: bool = False  # there are corrections that the saved file does not have
    history: list[list[dict]] = field(default_factory=list)  # for "Undo"
    url: str | None = None  # if it was added as a link
    title: str = ""  # the title of the video behind the link
    start: float | None = None  # the part to transcribe (seconds)
    end: float | None = None
    view: str | None = None  # the version of the text on the screen: None is the original, otherwise the language
    translating: str | None = None  # the language of the translation that is going on now
    pending_tr: list[int] | None = None  # which paragraphs are being translated

    @property
    def playable(self) -> bool:
        """Can the recording be played: is it audio or video and already on the disk?"""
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
        self.setAcceptDrops(True)
        self.setMinimumSize(920, 600)
        self.resize(1180, 760)

        self._settings = QSettings(str(settings_file()), QSettings.Format.IniFormat)
        # Write the language down at once: settings of version 0.1 are recognized by its absence.
        self._settings.setValue(i18n.SETTING, language())
        self._settings.sync()
        self._palette = self._system_palette()
        self._items: dict[str, Item] = {}
        self._rows: dict[str, FileRow] = {}
        self._list_items: dict[str, QListWidgetItem] = {}
        self._selected: str | None = None
        self._starts: list[float] = []  # starts of the paragraphs of the chosen recording
        self._heard = False  # the recording of this file has been played, so highlighting is allowed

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

        QShortcut(QKeySequence.StandardKey.Open, self, self._choose_files)
        QShortcut(QKeySequence.StandardKey.Find, self, self._open_search)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, self._toggle_play)
        QShortcut(QKeySequence.StandardKey.Undo, self, self._undo)
        QShortcut(QKeySequence.StandardKey.Paste, self, self._paste)

        hints = QGuiApplication.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(self._on_scheme_changed)

        self._build()
        geometry = self._settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

    def _build(self) -> None:
        """Builds the contents of the window; for another language again, with the same files."""
        self.setWindowTitle(app_title())
        root = QWidget()
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_sidebar())
        layout.addWidget(self._build_content(), 1)
        self.setCentralWidget(root)  # Qt deletes the previous contents itself
        delete = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.files, self._remove_selected)
        delete.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

        self._rows, self._list_items = {}, {}
        self._restore_settings()
        self._apply_theme()
        selected = self._selected
        for item in self._items.values():
            self._insert_row(item)
        if selected in self._items:
            self._select(selected)
        else:
            self._show_selected()
        self._refresh_actions()
        # Otherwise the focus (with the yellow frame) goes to the first button. An empty list is
        # hidden and does not take it, so without files the window itself has the focus: no frame.
        QTimer.singleShot(0, (self.files if self._items else root).setFocus)

    def change_language(self, code: str) -> None:
        if code == language():
            return
        self.sheet.commit_edit()
        self._store_settings()
        self.player.unload()
        i18n.set_language(code)
        self._settings.setValue(i18n.SETTING, language())
        self._settings.sync()
        app = QApplication.instance()
        app.setApplicationDisplayName(app_title())
        from .app import apply_qt_language

        apply_qt_language(app)
        self._build()
        self.sync_context_menu()  # the caption of the item in Explorer in the new language

    def sync_context_menu(self) -> None:
        """If the item in the right-click menu is on, repairs its path after the folder was moved
        and its caption after the language was changed. The item never appears on its own.
        A copy with a separate data folder does not touch an item that is not its own."""
        if not custom_data():
            shellmenu.refresh()

    # ------------------------------------------------------------------ #
    # Building the window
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
        self.menu_button.setToolTip(T("Настройки и папки", "Settings and folders"))
        self.menu_button.clicked.connect(self._open_app_menu)
        self.language_buttons = {}
        switch = QHBoxLayout()
        switch.setSpacing(0)
        for code in i18n.LANGUAGES:
            choice = button(code.upper(), "language")
            choice.setProperty("current", code == language())
            choice.setToolTip({"en": "English", "ru": "Русский"}[code])
            # The clicked button disappears with the contents of the window, so not right away.
            choice.clicked.connect(
                lambda _checked=False, c=code: QTimer.singleShot(0, lambda: self.change_language(c))
            )
            switch.addWidget(choice)
            self.language_buttons[code] = choice
        head = QHBoxLayout()
        head.setContentsMargins(4, 0, 0, 0)
        head.setSpacing(8)
        head.addWidget(self.mark)
        head.addWidget(label(app_title(), "wordmark"))
        head.addStretch(1)
        head.addLayout(switch)
        head.addWidget(self.menu_button)
        layout.addLayout(head)
        layout.addSpacing(20)

        self.add_button = button(variant="ghost")
        self.add_button.setFixedSize(32, 32)
        self.add_button.setToolTip(T("Добавить файлы (Ctrl+O)", "Add files (Ctrl+O)"))
        self.add_button.clicked.connect(self._choose_files)
        self.link_button = button(variant="ghost")
        self.link_button.setFixedSize(32, 32)
        self.link_button.setToolTip(T("Добавить ссылку на видео (Ctrl+V)", "Add a link to a video (Ctrl+V)"))
        self.link_button.clicked.connect(self._open_link_field)
        files_head = QHBoxLayout()
        files_head.setContentsMargins(4, 0, 0, 0)
        files_head.setSpacing(0)
        files_head.addWidget(label(T("Файлы", "Files"), "section"))
        files_head.addStretch(1)
        files_head.addWidget(self.add_button)
        files_head.addWidget(self.link_button)
        layout.addLayout(files_head)
        layout.addSpacing(8)

        self.link_field = SearchField()
        self.link_field.setPlaceholderText(
            T("Вставьте ссылку — Ctrl+V, затем Enter", "Paste a link: Ctrl+V, then Enter")
        )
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

        self.files_hint = label(
            T("Здесь появятся файлы,\nкоторые вы добавите", "The files you add\nwill appear here"), "muted"
        )
        self.files_hint.setContentsMargins(4, 4, 0, 0)
        self.files_hint.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.files_stack = QStackedWidget()
        self.files_stack.addWidget(self.files_hint)
        self.files_stack.addWidget(self.files)
        layout.addWidget(self.files_stack, 1)
        layout.addSpacing(16)
        layout.addWidget(divider())
        layout.addSpacing(16)

        self.language = Combo(spoken_languages())
        self.language.setToolTip(T("На каком языке говорят в записи", "The language spoken in the recording"))
        self.quality = Combo(qualities())
        self.quality.setToolTip(T(
            "Точно — надёжнее на шумных записях и когда говорят одновременно\n"
            "Быстро — быстрее, на чистой речи почти не уступает",
            "Accurate: better with noise and when people talk at the same time\n"
            "Fast: quicker, and almost as good on clear speech",
        ))
        self.quality.currentIndexChanged.connect(self._refresh_message)
        self.speakers = Combo(speaker_options())
        self.speakers.setToolTip(T(
            "Сколько человек говорит в записи\nЕсли знаете точно — укажите, так надёжнее",
            "How many people speak in the recording\nIf you know the number, set it: the result is more reliable",
        ))
        grid = QGridLayout()
        grid.setContentsMargins(4, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        for row, (text, widget) in enumerate(
            (
                (T("Язык", "Language"), self.language),
                (T("Качество", "Quality"), self.quality),
                (T("Говорящие", "Speakers"), self.speakers),
            )
        ):
            grid.addWidget(label(text, "label"), row, 0)
            grid.addWidget(widget, row, 1)
        layout.addLayout(grid)
        layout.addSpacing(12)

        self.timestamps = QCheckBox(T("Время у реплик", "Timestamps"))
        self.timestamps.toggled.connect(self._render_selected)
        self.autosave = QCheckBox(T("Сохранять .txt рядом с файлом", "Save .txt next to the file"))
        self.autosave.setToolTip(T(
            "Текст по ссылке сохраняется в папку «Загрузки»", "The text of a link goes to the Downloads folder"
        ))
        checks = QVBoxLayout()
        checks.setContentsMargins(4, 0, 0, 0)
        checks.setSpacing(0)
        checks.addWidget(self.timestamps)
        checks.addWidget(self.autosave)
        layout.addLayout(checks)
        layout.addSpacing(16)

        self.convert_button = button(T("Конвертировать", "Convert"), "primary")
        self.convert_button.clicked.connect(self._convert)
        self.stop_button = button(variant="stop")
        self.stop_button.setToolTip(T("Остановить", "Stop"))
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

        # An empty window: the invitation to drop a file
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
        headline = label(
            T("Перетащите сюда запись, видео или документ", "Drop a recording, video or document here"), "headline"
        )
        headline.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        zone.addWidget(headline)
        zone.addSpacing(8)
        sub = label(T(
            "Или вставьте ссылку на видео — Ctrl+V. Распознавание идёт на этом компьютере",
            "Or paste a link to a video: Ctrl+V. The recognition runs on this PC",
        ), "secondary")
        sub.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        zone.addWidget(sub)
        zone.addSpacing(24)
        choose = button(T("Выбрать файлы", "Choose files"))
        choose.clicked.connect(self._choose_files)
        paste = button(T("Добавить ссылку", "Add a link"))
        paste.clicked.connect(self._open_link_field)
        choices = QHBoxLayout()
        choices.setSpacing(8)
        choices.addStretch(1)
        choices.addWidget(choose)
        choices.addWidget(paste)
        choices.addStretch(1)
        zone.addLayout(choices)
        zone.addSpacing(24)
        formats = label(
            "mp3 · wav · m4a · mp4 · mkv · pdf · docx · "
            + T("YouTube и другие сайты", "YouTube and other sites"), "meta",
        )
        formats.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        zone.addWidget(formats)
        zone.addStretch(6)
        empty_layout.addWidget(self.dropzone)
        self.pages.addWidget(empty)

        # The chosen file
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
        self.search_button.setToolTip(T("Найти в тексте (Ctrl+F)", "Find in the text (Ctrl+F)"))
        self.search_button.clicked.connect(self._open_search)
        self.copy_button = button(T("Копировать", "Copy"), with_icon=True)
        self.copy_button.clicked.connect(self._copy)
        self.save_button = button(T("Сохранить", "Save"), with_icon=True)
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
        self.view_combo = Combo([(None, T("Оригинал", "Original"))])
        self.view_combo.setToolTip(T("Какую версию текста показывать", "Which version of the text to show"))
        self.view_combo.currentIndexChanged.connect(self._on_view_changed)
        self.translate_button = button(T("Перевести", "Translate"), with_icon=True)
        self.translate_button.setToolTip(T(
            "Перевести текст — на этом компьютере, без интернета", "Translate the text on this PC, without the internet"
        ))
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

        # Search in the text, appears with Ctrl+F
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
        self.search_prev.setToolTip(T("Предыдущее (Shift+Enter)", "Previous (Shift+Enter)"))
        self.search_prev.clicked.connect(lambda: self._step_search(-1))
        self.search_next = button(variant="ghost")
        self.search_next.setFixedSize(32, 32)
        self.search_next.setToolTip(T("Следующее (Enter)", "Next (Enter)"))
        self.search_next.clicked.connect(lambda: self._step_search(1))
        self.search_count = label("", "meta")
        self.search_count.setFont(theme.mono_font(12))
        self.search_close = button(variant="ghost")
        self.search_close.setFixedSize(32, 32)
        self.search_close.setToolTip(T("Закрыть поиск (Esc)", "Close the search (Esc)"))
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
        range_layout.addWidget(label(T("Какую часть расшифровать", "Which part to transcribe"), "section"))
        fields = QHBoxLayout()
        fields.setSpacing(8)
        self.range_start = TimeField(T("начало", "start"))
        self.range_end = TimeField(T("конец", "end"))
        self.range_start.editingFinished.connect(self._on_range_edited)
        self.range_end.editingFinished.connect(self._on_range_edited)
        self.mark_start = button(T("Начало здесь", "Start here"))
        self.mark_start.setToolTip(T(
            "Начать с того места, где сейчас стоит проигрыватель", "Start at the place where the player is now"
        ))
        self.mark_start.clicked.connect(lambda: self._mark_range("start"))
        self.mark_end = button(T("Конец здесь", "End here"))
        self.mark_end.setToolTip(T(
            "Закончить на том месте, где сейчас стоит проигрыватель", "End at the place where the player is now"
        ))
        self.mark_end.clicked.connect(lambda: self._mark_range("end"))
        self.range_clear = button(T("Весь файл", "Whole file"), "text")
        self.range_clear.clicked.connect(self._clear_range)
        fields.addWidget(label(T("с", "from"), "label"))
        fields.addWidget(self.range_start)
        fields.addWidget(label(T("до", "to"), "label"))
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

        # The player under the text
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
    # Theme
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
    # Settings
    # ------------------------------------------------------------------ #

    def _restore_settings(self) -> None:
        s = self._settings
        self.language.set_value(s.value("language", "auto"))
        # On a processor the accurate model is very slow, so "Fast" is set there at first.
        self.quality.set_value(s.value("quality", "accurate" if nvidia_folders() else "fast"))
        speakers = s.value("speakers", "auto")
        self.speakers.set_value(int(speakers) if str(speakers).isdigit() else speakers)
        self.timestamps.setChecked(s.value("timestamps", True, type=bool))
        self.autosave.setChecked(s.value("autosave", False, type=bool))
        try:
            self.player.set_rate(float(s.value("rate", 1.0)))
        except (TypeError, ValueError):
            self.player.set_rate(1.0)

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
    # The queue of files
    # ------------------------------------------------------------------ #

    def add_paths(self, paths: list[str]) -> None:
        """Adds files (and the contents of folders) to the queue. Does not start the work."""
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
        log.info("got %d paths, %d files in the list", len(paths), len(self._items))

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
                return existing.id  # already in the queue: do not add it twice
        item = Item(uuid.uuid4().hex[:12], path, kind_of(path))
        if item.kind is None:
            item.state, item.error = "error", why_unsupported(path)
        self._items[item.id] = item
        self._insert_row(item)
        return item.id

    def add_links(self, urls: list[str]) -> None:
        """Adds links to the queue. The download starts with "Convert"."""
        first: str | None = None
        for url in urls:
            item_id = self._add_link(url.strip())
            first = first or item_id
        if first:
            self._select(first)
        self._refresh_actions()
        log.info("got %d links, %d files in the list", len(urls), len(self._items))

    def _add_link(self, url: str) -> str:
        for existing in self._items.values():
            if existing.url == url and existing.state in ("new", "queued", "running"):
                return existing.id  # this link is already waiting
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
        if item.dirty and not self._confirm(T(
            f"В тексте «{item.name}» есть несохранённые правки. Убрать файл из списка?",
            f"The text of “{item.name}” has unsaved edits. Remove the file from the list?",
        )):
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
            self, T("Выберите файлы", "Choose files"), start,
            T("Записи, видео и документы", "Recordings, videos and documents")
            + f" ({patterns});;" + T("Все файлы", "All files") + " (*)",
        )
        if paths:
            self._settings.setValue("last_folder", str(Path(paths[0]).parent))
            self.add_paths(paths)

    # ------------------------------------------------------------------ #
    # Start and stop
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
                    job["url"] = item.url  # the sound downloaded earlier is used again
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
        if item.history and not self._confirm(T(
            "Ваши правки в тексте пропадут. Конвертировать файл заново?",
            "Your edits in the text will be lost. Convert the file again?",
        )):
            return
        if self.player.source == item.path:
            self.player.unload()
        if item.translating:
            return  # let the translation finish first
        item.state, item.result, item.error, item.view = "new", None, "", None
        item.saved_path, item.autosaved, item.dirty, item.history = None, False, False, []
        item.live, item.names = [], {}
        self._update_row(item)
        self._show_selected()
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        pending = sum(item.state == "new" for item in self._items.values())
        if not pending and self.convert_button.hasFocus():
            # Otherwise the focus jumps from the disabled button to "⋯" with a yellow frame.
            self.files.setFocus()
        self.convert_button.setEnabled(pending > 0)
        self.stop_button.setVisible(self._runner.running)

    # ------------------------------------------------------------------ #
    # Events of the worker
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
        item.stage, item.value = stage, value
        item.detail = amount(done, total) if total else ""
        self._update_row(item)
        if translation:
            return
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
            QMessageBox.warning(
                self, app_title(), T("Не удалось перевести.", "The translation did not work.") + f"\n{message}"
            )
            return
        item.state, item.error = "error", message
        self._update_row(item)
        if item_id == self._selected:
            self._show_selected()
        self._refresh_actions()

    # ------------------------------------------------------------------ #
    # What is shown
    # ------------------------------------------------------------------ #

    def _current_item(self) -> Item | None:
        return self._items.get(self._selected or "")

    def _status_text(self, item: Item) -> tuple[str, str]:
        if item.state == "new":
            if item.start is not None or item.end is not None:
                return T("ждёт запуска", "not started yet") + f" · {range_label(item.start, item.end)}", ""
            return T("ждёт запуска", "not started yet"), ""
        if item.state == "queued":
            return T("в очереди", "in the queue"), ""
        if item.state == "running":
            stage = stage_name(item.stage)
            if item.stage == "download" and item.detail:
                return f"{stage} · {item.detail}", "active"
            if item.stage == "fetch":
                return (f"{stage} · {int(item.value * 100)}%" if item.detail else stage), "active"
            if item.stage in ("recognize", "speakers", "decode"):
                return f"{stage} · {int(item.value * 100)}%", "active"
            return stage, "active"
        if item.state == "done" and item.translating:
            stage = {
                "download": T("скачиваю модель перевода", "downloading the translation model"),
                "load": T("загружаю модель перевода", "loading the translation model"),
            }.get(item.stage, T("перевожу", "translating"))
            if item.stage == "download" and item.detail:
                return f"{stage} · {item.detail}", "active"
            if item.stage == "translate":
                return f"{stage} · {int(item.value * 100)}%", "active"
            return stage, "active"
        if item.state == "done":
            result = item.result or {}
            if result.get("kind") == "media":
                return T("готово", "done") + f" · {duration_label(result.get('duration', 0))}", ""
            return T("готово", "done"), ""
        return T("ошибка", "error"), "error"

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
                parts.append(T("фрагмент", "part") + " " + range_label(*result["range"]))
            parts.append(duration_label(result["duration"]))
            parts.append(language_name(result.get("language") or ""))
            count = len(self._speaker_ids(item))
            if count == 1:
                parts.append(T("1 говорящий", "1 speaker"))
            elif count > 1:
                parts.append(T(f"{count} говорящих", f"{count} speakers"))
        else:
            size = f"{len(result.get('text', '')):,}"
            parts.append(T(size.replace(",", " ") + " знаков", size + " characters"))
        if item.view:
            parts.append(T("перевод", "translation") + f": {language_name(item.view)}")
        if item.dirty:
            parts.append(T("правки не сохранены", "edits are not saved"))
        elif item.saved_path is not None:
            parts.append(T("сохранено", "saved") + f": {item.saved_path.name}")
        return " · ".join(part for part in parts if part)

    def _utterances(self, item: Item, original: bool = False) -> list[Utterance]:
        """The paragraphs in the version on the screen (or in the original)."""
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
        return [lang for lang in TRANSLATION_TARGETS if lang in found]

    def _fill_view_combo(self, item: Item, languages: list[str]) -> None:
        if item.view not in languages:
            item.view = None
        combo = self.view_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(T("Оригинал", "Original"), None)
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
        """The row above the text: speakers, version of the text and "Translate"."""
        ids = self._speaker_ids(item) if item.is_media_done else []
        self.speaker_scroll.setVisible(bool(ids))
        if ids:
            self.speaker_names.set_speakers(ids, item.names, self._palette)
        done = item.state == "done"
        self.translate_button.setVisible(done)
        self.translate_button.setEnabled(done and item.translating is None)
        self.translate_button.setText(
            ICON_GAP + (T("Перевожу…", "Translating…") if item.translating else T("Перевести", "Translate"))
        )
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
            title, text = self._message(item)
            self.message_title.setText(title)
            self.message_text.setText(text)
            self.body.setCurrentIndex(1)

        if self.search_row.isVisible():
            if done:
                self._update_search_count()
            else:
                self._close_search()

    def _message(self, item: Item) -> tuple[str, str]:
        """A title and an explanation in place of the text while there is none."""
        if item.state == "queued":
            return (T("Файл в очереди", "The file is in the queue"),
                    T("Он начнётся, когда закончатся предыдущие", "It starts when the files before it are done"))
        if item.state == "running":
            return T("Читаю документ", "Reading the document"), ""
        if item.state == "error":
            return T("Не получилось", "It did not work"), item.error
        if item.url:
            title = T("Видео ждёт запуска", "Ready to convert")
            text = T(
                "Выберите настройки слева и нажмите «Конвертировать» — звук скачается и расшифруется",
                "Choose the settings on the left and press Convert: the sound is downloaded and transcribed",
            )
        else:
            title = T("Файл ждёт запуска", "Ready to convert")
            text = T(
                "Выберите настройки слева и нажмите «Конвертировать»",
                "Choose the settings on the left and press Convert",
            )
        size = models.whisper_to_download(self.quality.value()) if item.kind != "document" else 0
        if size:  # gigabytes must not start downloading unexpectedly
            text += "\n" + T(
                f"Сначала один раз скачается модель речи для этого качества, {gigabytes(size)}",
                f"The speech model for this quality is downloaded first, one time only: {gigabytes(size)}",
            )
        return title, text

    def _refresh_message(self, *_args) -> None:
        item = self._current_item()
        if item is not None and item.state == "new":
            self.message_text.setText(self._message(item)[1])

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
    # Player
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
    # Corrections
    # ------------------------------------------------------------------ #

    def _change(self, mutate: Callable[[list[dict]], None]) -> None:
        item = self._current_item()
        if item is None or not item.is_media_done:
            return
        if item.translating:
            QToolTip.showText(
                self.sheet.mapToGlobal(self.sheet.rect().center()),
                T("Пока идёт перевод, текст менять нельзя", "The text cannot be changed while it is being translated"),
                self.sheet,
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
                paragraph.pop("tr", None)  # the earlier translation of this paragraph is no longer valid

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
            menu.addAction(T("Копировать выделенное", "Copy the selection")).triggered.connect(self.sheet.copy)
        if item is not None and item.is_media_done and index >= 0:
            utterances = item.result["utterances"]
            if index < len(utterances):
                paragraph = utterances[index]
                if not menu.isEmpty():
                    menu.addSeparator()
                menu.addAction(T("Слушать отсюда", "Listen from here")).triggered.connect(
                    lambda: self._play_paragraph(index)
                )
                menu.addAction(T("Исправить текст\tдвойной щелчок", "Edit the text\tdouble-click")).triggered.connect(
                    lambda: self.sheet.start_edit(index)
                )
                ids = self._speaker_ids(item)
                if ids:
                    who = styled_menu(menu)
                    who.setTitle(T("Это сказал(а)", "Said by"))
                    for speaker in ids:
                        action = who.addAction(speaker_name(speaker, item.names))
                        action.setCheckable(True)
                        action.setChecked(speaker == paragraph.get("speaker"))
                        action.triggered.connect(
                            lambda _checked=False, s=speaker: self._set_speaker(index, s)
                        )
                    who.addSeparator()
                    who.addAction(T("Новый говорящий", "A new speaker")).triggered.connect(
                        lambda: self._set_speaker(index, max(ids) + 1)
                    )
                    menu.addMenu(who)
                shown = self._utterances(item)[index].text
                menu.addAction(T("Копировать абзац", "Copy the paragraph")).triggered.connect(
                    lambda: QGuiApplication.clipboard().setText(shown)
                )
                menu.addSeparator()
                menu.addAction(T("Удалить абзац", "Delete the paragraph")).triggered.connect(
                    lambda: self._delete_paragraph(index)
                )
        if item is not None and item.history:
            if not menu.isEmpty():
                menu.addSeparator()
            menu.addAction(T("Отменить последнюю правку\tCtrl+Z", "Undo the last edit\tCtrl+Z")).triggered.connect(self._undo)
        if menu.isEmpty():
            menu.addAction(T("Выделить всё", "Select all")).triggered.connect(self.sheet.selectAll)
        return menu

    # ------------------------------------------------------------------ #
    # Search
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
            text = T("нет совпадений", "no matches")
        else:
            text = T(f"{current} из {total}", f"{current} of {total}")
        self.search_count.setText(text)
        self.search_prev.setEnabled(total > 1)
        self.search_next.setEnabled(total > 1)

    # ------------------------------------------------------------------ #
    # Copying and saving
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
            log.warning("could not save %s: %s", target, exc)
            return False
        item.saved_path, item.dirty = target, False
        return True

    def _copy(self) -> None:
        item = self._current_item()
        if item is None or item.state != "done":
            return
        QGuiApplication.clipboard().setText(self._text_of(item))
        self.copy_button.setText(ICON_GAP + T("Скопировано", "Copied"))
        QTimer.singleShot(1500, lambda: self.copy_button.setText(ICON_GAP + T("Копировать", "Copy")))

    def _save(self) -> None:
        item = self._current_item()
        if item is None or item.state != "done":
            return
        self.sheet.commit_edit()
        text_filter = T("Текст", "Text") + " (*.txt)"
        srt_filter = T("Субтитры", "Subtitles") + " (*.srt)"
        filters = text_filter
        if (item.result or {}).get("kind") == "media":
            filters += ";;" + srt_filter
        suffix = f" ({item.view})" if item.view else ""  # a translation is marked with its language
        if item.url or item.path is None:
            folder = Path(self._settings.value("save_folder", str(_user_folder("Documents"))))
            suggested = str(folder / f"{safe_filename(item.name)}{suffix}.txt")
        else:
            suggested = str(item.path.with_name(f"{item.path.stem}{suffix}.txt"))
        path, chosen = QFileDialog.getSaveFileName(
            self, T("Сохранить текст", "Save the text"), suggested, filters
        )
        if not path:
            return
        target = Path(path)
        as_srt = target.suffix.lower() == ".srt" or (chosen == srt_filter and not target.suffix)
        if not target.suffix:
            target = target.with_suffix(".srt" if as_srt else ".txt")
        if not self._write(item, target, as_srt):
            QMessageBox.warning(
                self, app_title(), T("Не удалось сохранить файл", "The file could not be saved") + f"\n{target}"
            )
            return
        item.autosaved = False  # from now on corrections are not silently written to another file
        self._settings.setValue("save_folder", str(target.parent))
        self.meta.set_full_text(self._meta_text(item))

    def _autosave(self, item: Item) -> None:
        if item.url or item.path is None:
            base = _user_folder("Download") / f"{safe_filename(item.name)}.txt"
        else:
            base = item.path.with_suffix(".txt")
        target = base
        number = 2
        while target.exists():  # never overwrite somebody else's file
            target = base.with_name(f"{base.stem} ({number}).txt")
            number += 1
        item.autosaved = self._write(item, target, srt=False)

    # ------------------------------------------------------------------ #
    # Menus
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
        again = menu.addAction(T("Конвертировать заново", "Convert again"))
        again.setEnabled(item.state in ("done", "error") and item.kind is not None)
        again.triggered.connect(lambda: self._again(item_id))
        if item.url:
            menu.addAction(T("Открыть ссылку в браузере", "Open the link in the browser")).triggered.connect(
                lambda: QDesktopServices.openUrl(QUrl(item.url))
            )
            menu.addAction(T("Копировать ссылку", "Copy the link")).triggered.connect(
                lambda: QGuiApplication.clipboard().setText(item.url)
            )
        else:
            show = menu.addAction(T("Показать в папке", "Show in the folder"))
            show.triggered.connect(lambda: self._reveal(item.path))
        menu.addSeparator()
        remove = menu.addAction(T("Убрать из списка", "Remove from the list"))
        remove.triggered.connect(lambda: self._remove(item_id))
        return menu

    def _open_app_menu(self) -> None:
        self._build_app_menu(shellmenu.installed()).exec(
            self.menu_button.mapToGlobal(self.menu_button.rect().bottomLeft())
        )

    def _build_app_menu(self, in_explorer: bool):
        menu = styled_menu(self)
        toggle = QAction(T(
            "Пункт «Конвертировать в txt» в меню правой кнопки",
            "“Convert to txt” in the right-click menu of files",
        ), menu)
        toggle.setCheckable(True)
        toggle.setChecked(in_explorer)
        toggle.toggled.connect(self.set_context_menu)
        menu.addAction(toggle)
        menu.addSeparator()
        update = menu.addAction(T("Обновить загрузчик видео", "Update the video downloader"))
        update.setEnabled(self._updater is None and not self._runner.running)
        update.triggered.connect(self._update_downloader)
        if launcher_exe().is_file():  # the sources do not have it until build.cmd is run
            menu.addAction(
                T("Исправить или сменить библиотеки…", "Repair or change the libraries…")
            ).triggered.connect(self._open_setup)
        menu.addSeparator()
        menu.addAction(T("Папка с моделями", "Folder with the models")).triggered.connect(
            lambda: self._open_folder(models_dir())
        )
        menu.addAction(T("Журнал работы", "Log files")).triggered.connect(lambda: self._open_folder(log_dir()))
        menu.addSeparator()
        menu.addAction(T(f"Версия {__version__} на GitHub", f"Version {__version__} on GitHub")).triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl(PROJECT_PAGE))
        )
        return menu

    def set_context_menu(self, enabled: bool) -> None:
        try:
            shellmenu.install() if enabled else shellmenu.uninstall()
        except OSError as exc:
            QMessageBox.warning(
                self, app_title(),
                T("Не удалось изменить меню правой кнопки", "The right-click menu could not be changed") + f"\n{exc}",
            )
            return
        self._settings.setValue("context_menu", enabled)

    def _open_setup(self) -> None:
        """The setup window: change from "processor" to the graphics card or install everything
        again. While the program is open its libraries are in use, so it closes itself."""
        if self.close():
            subprocess.Popen([str(launcher_exe()), "--setup"])

    @staticmethod
    def _open_folder(path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    @staticmethod
    def _reveal(path: Path) -> None:
        subprocess.Popen(["explorer", "/select,", str(path)])

    # ------------------------------------------------------------------ #
    # Translation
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
        for lang in TRANSLATION_TARGETS:
            action = menu.addAction(target_title(lang))
            action.setCheckable(True)
            action.setChecked(lang in have)
            action.triggered.connect(lambda _checked=False, target=lang: self._start_translation(target))
        size = models.translator_to_download(self.quality.value())
        if size:
            menu.addSeparator()
            menu.addAction(T(
                f"Один раз скачается модель, {gigabytes(size)}", f"Downloads a model once: {gigabytes(size)}"
            )).setEnabled(False)
        return menu

    def _start_translation(self, target: str) -> None:
        item = self._current_item()
        if item is None or item.state != "done" or item.translating:
            return
        self.sheet.commit_edit()
        result = item.result
        if result["kind"] == "media":
            utterances = result["utterances"]
            # Translate only what this language does not have yet (for example, after corrections).
            indices = [i for i, u in enumerate(utterances) if not (u.get("tr") or {}).get(target)]
            texts = [utterances[i]["text"] for i in indices]
            hint = result.get("language")
        else:
            indices = None
            texts = [] if (result.get("translations") or {}).get(target) else [result.get("text", "")]
            hint = None
        if not texts:
            self._show_version(item, target)  # already translated: just show it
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
    # Part of a recording
    # ------------------------------------------------------------------ #

    def _show_range(self, item: Item) -> None:
        """The fields of the part, for a recording that is waiting to be started."""
        visible = item.state == "new" and item.kind in ("audio", "video", "link")
        focused = QApplication.focusWidget()
        if not visible and focused is not None and self.range_panel.isAncestorOf(focused):
            self.files.setFocus()  # the field is being hidden, and the focus must not jump to "⋯"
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
            text = T(
                "Время — минуты:секунды, например 5:30 или 1:02:03. Пустые поля — вся запись",
                "Minutes:seconds, for example 5:30 or 1:02:03. Empty fields mean the whole recording",
            )
            if not item.playable:
                text += T(". Время можно посмотреть на странице видео", ". The page of the video shows the time")
        else:
            span = range_label(item.start, item.end)
            text = T(f"Будет расшифрован отрезок {span}", f"Only this part will be transcribed: {span}")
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
        problem = ""
        if bad_start or bad_end:
            problem = T("Время пишется так: 5:30 или 1:02:03", "Write the time like this: 5:30 or 1:02:03")
        known = self.player.duration if self.player.source == item.path else 0.0
        if not problem and known and start is not None and start >= known:
            length = duration_label(known)
            bad_start, problem = True, T(f"Запись длится {length}", f"The recording is {length} long")
        if not problem and start is not None and end is not None and end <= start:
            bad_end, problem = True, T("Конец должен быть позже начала", "The end must be later than the start")
        self.range_start.set_invalid(bad_start)
        self.range_end.set_invalid(bad_end)
        if problem:
            self._update_range_hint(item, problem)
            return
        if known and end is not None and end > known:
            end = None  # beyond the end of the recording: this means to the end
        self._set_range(item, start, end)

    def _set_range(self, item: Item, start: float | None, end: float | None) -> None:
        item.start = round(start, 1) if start else None  # 0 is the same as from the beginning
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
    # Links
    # ------------------------------------------------------------------ #

    @staticmethod
    def _split_mime(mime) -> tuple[list[str], list[str]]:
        """Files on the disk and links to sites from a drag or from the clipboard."""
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
        """Ctrl+V: links and files copied in Explorer go to the list."""
        files, links = self._split_mime(QGuiApplication.clipboard().mimeData())
        if files:
            self.add_paths(files)
        if links:
            self.add_links(links)
        if not files and not links:
            self._open_link_field()

    def _open_link_field(self) -> None:
        # The field is empty: the person pastes the link they want themselves.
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
                T("Это не похоже на ссылку. Нужна ссылка вида https://…",
                  "This does not look like a link. It should start with https://…"),
                self.link_field,
            )
            return
        self._close_link_field()
        self.add_links(links)

    def _on_source(self, item_id: str, path: str, title: str) -> None:
        """The worker has downloaded the sound from a link."""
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
        own = app_dir() / "uv" / "uv.exe"  # ToText.exe puts it here if the system has no uv
        uv = str(own) if own.is_file() else shutil.which("uv")
        if uv is None:
            QMessageBox.warning(self, app_title(), T(
                "Не найдена программа uv, через которую ставятся библиотеки. "
                "Обновить загрузчик не получится",
                "The program uv, which installs the libraries, was not found. "
                "The downloader cannot be updated",
            ))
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
            T("Обновляю загрузчик видео…", "Updating the video downloader…"), self.menu_button,
        )

    def _downloader_updated(self, ok: bool, before: str, after: str, output: str) -> None:
        self._updater = None
        if not ok:
            log.warning("the downloader was not updated:\n%s", output)
            QMessageBox.warning(self, app_title(), T(
                "Не удалось обновить загрузчик видео. Проверьте интернет и попробуйте ещё раз",
                "The video downloader could not be updated. Check the internet connection and try again",
            ))
        elif before == after:
            QMessageBox.information(self, app_title(), T(
                f"У вас уже последняя версия загрузчика ({after})",
                f"You already have the latest version of the downloader ({after})",
            ))
        else:
            QMessageBox.information(self, app_title(), T(
                f"Загрузчик видео обновлён: {before} → {after}",
                f"The video downloader is updated: {before} → {after}",
            ))

    def _confirm(self, question: str) -> bool:
        answer = QMessageBox.question(
            self, app_title(), question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    # ------------------------------------------------------------------ #
    # Drag and drop, closing
    # ------------------------------------------------------------------ #

    def _set_drop_active(self, active: bool) -> None:
        if self.dropzone.property("active") != active:
            self.dropzone.setProperty("active", active)
            repolish(self.dropzone)

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt gives the name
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
            if len(unsaved) == 1:
                name = unsaved[0].name
                what = T(f"В тексте «{name}» есть несохранённые правки.", f"The text of “{name}” has unsaved edits.")
            else:
                count = len(unsaved)
                what = T(f"В {count} файлах есть несохранённые правки.", f"{count} files have unsaved edits.")
            if not self._confirm(what + T(" Закрыть программу без сохранения?", " Close the program without saving?")):
                event.ignore()
                return
        if self._runner.running and not self._confirm(T(
            "Идёт обработка. Остановить её и закрыть программу?",
            "A file is being converted. Stop it and close the program?",
        )):
            event.ignore()
            return
        self._store_settings()
        self.player.unload()
        self._runner.shutdown()
        event.accept()


def _user_folder(kind: str) -> Path:
    """The folder "Documents" or "Downloads": it may have been moved, for example to OneDrive."""
    location = getattr(QStandardPaths.StandardLocation, f"{kind}Location")
    return Path(QStandardPaths.writableLocation(location) or Path.home())


class _Updater(QObject):
    """Updates the video downloader in the background without freezing the window."""

    finished = Signal(bool, str, str, str)  # success, version before, version after, output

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
                # Variables and not flags: an older uv does not forgive an unknown flag.
                settings = {"UV_NO_CONFIG": "1", "UV_NO_CACHE": "1", "UV_SYSTEM_CERTS": "1"}
                done = subprocess.run(
                    command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=600, creationflags=CREATE_NO_WINDOW, env={**os.environ, **settings},
                )
                ok, output = done.returncode == 0, (done.stdout + done.stderr)[-4000:]
            except (OSError, subprocess.SubprocessError) as exc:
                ok, output = False, str(exc)
            self.finished.emit(ok, before, version(), output)

        threading.Thread(target=work, daemon=True).start()
