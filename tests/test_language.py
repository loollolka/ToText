"""English for new users, Russian for those who already have settings, and no mix of the two."""

import ast
import re
from pathlib import Path

import pytest

from vtekst import i18n

PACKAGE = Path(i18n.__file__).parent
CYRILLIC = re.compile("[А-Яа-яЁёІіЇїЄєҐґ]")


def write(tmp_path, text):
    path = tmp_path / "settings.ini"
    path.write_text(text, encoding="utf-8")
    return path


def test_new_user_gets_english(tmp_path):
    assert i18n.saved_language(tmp_path / "settings.ini") == "en"
    assert i18n.saved_language(write(tmp_path, "\n")) == "en"


def test_settings_of_version_0_1_stay_russian(tmp_path):
    # "language" is the language of the recordings, not of the program
    old = "[General]\nlanguage=en\nquality=accurate\ntimestamps=true\n"
    assert i18n.saved_language(write(tmp_path, old)) == "ru"


@pytest.mark.parametrize("code", ["en", "ru"])
def test_saved_choice_is_kept(tmp_path, code):
    assert i18n.saved_language(write(tmp_path, f"[General]\ninterface={code}\nlanguage=uk\n")) == code


def test_environment_wins_for_background_processes(monkeypatch):
    monkeypatch.setenv(i18n.ENVIRONMENT, "ru")
    assert i18n.load_language() == "ru"
    monkeypatch.setenv(i18n.ENVIRONMENT, "en")
    assert i18n.load_language() == "en"


def test_unknown_language_is_english():
    i18n.set_language("xx")
    assert i18n.language() == "en"


def test_numbers():
    i18n.set_language("en")
    assert i18n.gigabytes(1622) == "1.6 GB"
    i18n.set_language("ru")
    assert i18n.gigabytes(1622) == "1,6 ГБ"


def pairs():
    for file in sorted(PACKAGE.glob("*.py")):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "T":
                yield f"{file.name}:{node.lineno}", node


def test_every_pair_is_complete():
    """Two texts, no Russian in the English one, and the same values inside both."""
    seen = 0
    for place, node in pairs():
        assert len(node.args) == 2, place
        russian, english = node.args
        for part in ast.walk(english):
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                assert not CYRILLIC.search(part.value), f"{place}: {part.value}"

        def values(text):
            return sorted(
                ast.unparse(part.value) for part in ast.walk(text) if isinstance(part, ast.FormattedValue)
            )

        assert values(russian) == values(english), place
        seen += 1
    assert seen > 150


def test_english_messages(english):
    from vtekst.documents import why_unsupported
    from vtekst.fetch import explain
    from vtekst.formats import range_label, speaker_name

    for text in (
        why_unsupported("old.doc"), why_unsupported("scan.jpg"), why_unsupported("a.rar"), why_unsupported("noname"),
        explain("ERROR: [youtube] x: Private video"), explain("something new"),
        speaker_name(0, {}), range_label(5.0, None),
    ):
        assert text and not CYRILLIC.search(text), text
    assert speaker_name(0, {}) == "Speaker 1"


def test_version_is_the_same_everywhere():
    from vtekst import __version__

    project = (PACKAGE.parent / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'^version = "(.+)"', project, re.MULTILINE)[1] == __version__
