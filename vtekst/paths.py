"""Где программа хранит свои данные.

Всё тяжёлое (библиотеки, модели) лежит в одной папке пользователя с коротким
путём, а не рядом с кодом: так папку с программой можно переносить куда угодно,
и длинный путь к ней ничего не ломает.

Другую папку данных задаёт переменная окружения TOTEXT_DATA. Её понимает и
ToText.exe; нужна она для проверок, чтобы не трогать настоящие настройки.
"""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR_NAME = "VTekst"

# Папка с кодом программы (там, где лежит run.pyw).
PROJECT_DIR = Path(__file__).resolve().parent.parent


def custom_data() -> bool:
    """Папку данных задали вручную — значит, это не обычная установка."""
    return bool(os.environ.get("TOTEXT_DATA"))


def app_dir() -> Path:
    if custom_data():
        path = Path(os.environ["TOTEXT_DATA"]).resolve()
    else:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        path = Path(base) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sub(name: str) -> Path:
    path = app_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def models_dir() -> Path:
    return _sub("models")


def tmp_dir() -> Path:
    return _sub("tmp")


def log_dir() -> Path:
    return _sub("logs")


def downloads_dir() -> Path:
    """Звук, скачанный по ссылкам. Хранится 3 дня, лишнее убирается при запуске."""
    return _sub("downloads")


def settings_file() -> Path:
    return app_dir() / "settings.ini"


def launcher_exe() -> Path:
    """ToText.exe рядом с кодом. В исходниках его нет, пока не запущен build.cmd."""
    return PROJECT_DIR / "ToText.exe"


def remember_program_folder() -> None:
    """Записывает, где лежит программа: по этой записи её находит копия ToText.exe
    из другого места (например, с рабочего стола)."""
    try:
        (app_dir() / "program_folder.txt").write_text(str(PROJECT_DIR), encoding="utf-8")
    except OSError:
        pass
