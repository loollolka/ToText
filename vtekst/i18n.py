"""English and Russian. Every visible text is written in place as a pair: T("русский", "English").

The window keeps the chosen language in settings.ini. The background processes
get it from the window through the environment variable TOTEXT_LANG.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

LANGUAGES = ("en", "ru")
SETTING = "interface"  # the key in settings.ini; "language" there is the language of the recordings
ENVIRONMENT = "TOTEXT_LANG"

_current = "en"


def T(ru: str, en: str) -> str:
    return ru if _current == "ru" else en


def language() -> str:
    return _current


def set_language(code: str) -> None:
    global _current
    _current = code if code in LANGUAGES else "en"


def saved_language(settings: Path) -> str:
    """English for new users. Settings without a language come from version 0.1,
    which was only in Russian, so for these people nothing changes."""
    try:
        text = settings.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return "en"
    except OSError:
        return "ru"  # the file is there but cannot be read right now: not a new user
    found = re.search(rf"^{SETTING}=(\w+)", text, re.MULTILINE)
    if found and found[1] in LANGUAGES:
        return found[1]
    return "ru" if text.strip() else "en"


def load_language() -> str:
    """Called once at the start of every process, before any text is made."""
    from .paths import settings_file

    set_language(os.environ.get(ENVIRONMENT) or saved_language(settings_file()))
    return _current


def app_title() -> str:
    return T("В текст", "ToText")


def number(value: float, digits: int = 1) -> str:
    """1.6 in English, 1,6 in Russian."""
    text = f"{value:.{digits}f}"
    return T(text.replace(".", ","), text)


def gigabytes(megabytes: float) -> str:
    """1.6 GB / 1,6 ГБ"""
    return number(megabytes / 1000) + T(" ГБ", " GB")
