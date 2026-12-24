"""The main window without a screen: both languages, the switch between them, saving."""

import re

import pytest
from PySide6.QtWidgets import QAbstractButton, QComboBox, QFileDialog, QLabel, QLineEdit, QMenu, QWidget

from vtekst import i18n, shellmenu
from vtekst import window as window_module

CYRILLIC = re.compile("[А-Яа-яЁёІіЇїЄєҐґ]")
NATIVE = {"Українська", "Русский"}  # languages are called by their own names

RESULT = {
    "kind": "media", "language": "en", "duration": 95.0, "speakers": 2, "device": "cpu", "note": None,
    "utterances": [
        {"start": 0.0, "end": 4.0, "speaker": 0, "text": "Good morning."},
        {"start": 5.0, "end": 9.0, "speaker": 1, "text": "Hello, shall we start?"},
    ],
    "cues": [{"start": 0.0, "end": 4.0, "speaker": 0, "text": "Good morning."}],
}


@pytest.fixture
def make(application, monkeypatch, tmp_path):
    """Opens the window with an empty settings file and without the registry."""
    monkeypatch.setattr(window_module, "settings_file", lambda: tmp_path / "settings.ini")
    monkeypatch.setattr(shellmenu, "installed", lambda: False)
    for name in ("install", "uninstall", "refresh"):
        monkeypatch.setattr(shellmenu, name, lambda: pytest.fail("the registry must not be touched"))
    windows = []

    def build(code):
        i18n.set_language(code)
        window = window_module.MainWindow()
        windows.append(window)
        return window

    yield build
    for window in windows:
        window._items.clear()
        window.close()
        window.deleteLater()
    application.processEvents()


def texts(root):
    for widget in [root, *root.findChildren(QWidget)]:
        yield widget.toolTip()
        yield widget.windowTitle()
        if isinstance(widget, (QLabel, QAbstractButton, QLineEdit)):
            yield widget.text()
        if isinstance(widget, QLineEdit):
            yield widget.placeholderText()
        if isinstance(widget, QComboBox):
            yield from (widget.itemText(i) for i in range(widget.count()))


def menu_texts(menu):
    for action in menu.actions():
        yield action.text()
        if isinstance(action.menu(), QMenu):
            yield from menu_texts(action.menu())


def add_done_file(window, tmp_path, name="interview.wav"):
    path = tmp_path / name
    path.write_bytes(b"")
    window.add_paths([str(path)])
    item = list(window._items.values())[-1]
    window._on_started(item.id)
    window._on_finished(item.id, {**RESULT, "utterances": [dict(u) for u in RESULT["utterances"]]})
    return item


def everything(window, item):
    yield from texts(window)
    yield from menu_texts(window._build_app_menu(False))
    yield from menu_texts(window._build_row_menu(item.id))
    yield from menu_texts(window._build_paragraph_menu(0))
    yield from menu_texts(window._build_translate_menu())


def test_no_russian_in_the_english_window(make, tmp_path):
    window = make("en")
    for text in texts(window):
        assert not CYRILLIC.search(text) or text in NATIVE, text
    item = add_done_file(window, tmp_path)
    for text in everything(window, item):
        assert not CYRILLIC.search(text) or text in NATIVE, text
    for state in ("new", "queued", "running", "error"):
        item.state = state
        for text in (*window._status_text(item), *window._message(item)):
            assert not CYRILLIC.search(text), text


def test_the_russian_window_is_still_russian(make, tmp_path):
    window = make("ru")
    item = add_done_file(window, tmp_path)
    found = set(everything(window, item))
    assert {"Файлы", "Конвертировать", "Точно", "Убрать из списка"} <= found
    assert not {"Files", "Convert", "Accurate", "Remove from the list"} & found


def test_language_can_be_changed_while_files_are_open(make, tmp_path):
    window = make("en")
    first = add_done_file(window, tmp_path)
    second = add_done_file(window, tmp_path, "meeting.wav")
    window.quality.set_value("fast")
    window.speakers.set_value(3)
    window.timestamps.setChecked(False)
    window._select(first.id)
    window._on_renamed(1, "Alice")

    window.change_language("ru")

    assert window.windowTitle() == "В текст" and window.convert_button.text() == "Конвертировать"
    assert window._selected == first.id and window.files.count() == 2
    assert set(window._rows) == {first.id, second.id}
    assert (window.quality.value(), window.speakers.value(), window.timestamps.isChecked()) == ("fast", 3, False)
    text = window._text_of(first)
    assert "Спикер 1" in text and "Alice" in text and "Good morning." in text
    assert "interface=ru" in (tmp_path / "settings.ini").read_text(encoding="utf-8")

    window.change_language("en")
    assert window.convert_button.text() == "Convert" and "Speaker 1" in window._text_of(first)


@pytest.mark.parametrize("code", ["en", "ru"])
def test_subtitles_are_saved_as_subtitles_in_both_languages(make, tmp_path, monkeypatch, code):
    window = make(code)
    item = add_done_file(window, tmp_path)
    chosen = {}

    def dialog(_parent, _title, _suggested, filters):
        chosen["filter"] = next(f for f in filters.split(";;") if chosen["kind"] in f)
        return str(tmp_path / chosen["name"]), chosen["filter"]

    monkeypatch.setattr(QFileDialog, "getSaveFileName", dialog)
    for kind, name, expected in (
        ("*.srt", "first", "first.srt"), ("*.txt", "second", "second.txt"), ("*.txt", "third.srt", "third.srt"),
    ):
        chosen.update(kind=kind, name=name)
        window._save()
        saved = (tmp_path / expected).read_text(encoding="utf-8-sig")
        assert ("-->" in saved) == expected.endswith(".srt")
    assert item.saved_path is not None


def test_the_explorer_entry_is_off_until_it_is_chosen(make, monkeypatch):
    window = make("en")
    window.sync_context_menu()  # a data folder of its own: the registry is left alone
    calls = []
    monkeypatch.setattr(shellmenu, "install", lambda: calls.append("on"))
    monkeypatch.setattr(shellmenu, "uninstall", lambda: calls.append("off"))
    entry = window._build_app_menu(False).actions()[0]
    assert entry.isCheckable() and not entry.isChecked()
    entry.setChecked(True)
    entry.setChecked(False)
    assert calls == ["on", "off"]


def test_first_download_is_announced(make, tmp_path, monkeypatch):
    window = make("en")
    path = tmp_path / "talk.mp3"
    path.write_bytes(b"")
    window.add_paths([str(path)])
    window.quality.set_value("fast")
    assert "1.6 GB" in window.message_text.text()
    window.quality.set_value("accurate")
    assert "3.1 GB" in window.message_text.text()
    monkeypatch.setattr(window_module.models, "whisper_to_download", lambda _quality: 0)
    window._refresh_message()
    assert "GB" not in window.message_text.text()
