"""Пункт «Конвертировать в txt» в меню правой кнопки Проводника.

Записывается только для текущего пользователя (HKEY_CURRENT_USER) и только для
тех типов файлов, которые программа умеет читать. Команда пункта запускает
программу с выбранным файлом; если программа уже открыта, файл попадает в неё.

В Windows 11 пункт находится в «Показать дополнительные параметры» (или сразу
по Shift + правая кнопка): в короткое меню обычная программа попасть не может.
"""

from __future__ import annotations

import sys
import winreg
from pathlib import Path

from .documents import SUPPORTED_EXTENSIONS
from .paths import PROJECT_DIR, app_dir

VERB = "VTekst.Convert"
TITLE = "Конвертировать в txt"
_BASE = r"Software\Classes\SystemFileAssociations"
_PROBE = ".mp3"


def _command() -> str:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw}" "{PROJECT_DIR / "run.pyw"}" "%1"'


def _icon() -> Path:
    bundled = PROJECT_DIR / "vtekst" / "assets" / "vtekst.ico"  # все размеры, от 16 до 256
    if bundled.is_file():
        return bundled
    path = app_dir() / "vtekst.ico"
    if not path.is_file():
        from .theme import write_ico

        write_ico(path)
    return path


def _verb_key(extension: str) -> str:
    return rf"{_BASE}\{extension}\shell\{VERB}"


def install() -> None:
    icon, command = str(_icon()), _command()
    for extension in sorted(SUPPORTED_EXTENSIONS):
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _verb_key(extension)) as key:
            winreg.SetValueEx(key, None, 0, winreg.REG_SZ, TITLE)
            winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, icon)
            # Разрешает выбрать сразу несколько файлов: каждый придёт в программу.
            winreg.SetValueEx(key, "MultiSelectModel", 0, winreg.REG_SZ, "Player")
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, _verb_key(extension) + r"\command"
        ) as key:
            winreg.SetValueEx(key, None, 0, winreg.REG_SZ, command)


def uninstall() -> None:
    for extension in sorted(SUPPORTED_EXTENSIONS):
        # Свои ключи удаляем всегда; общие (shell и само расширение) — только
        # если они остались пустыми: DeleteKey не удаляет ключ с вложенными.
        for path in (
            _verb_key(extension) + r"\command",
            _verb_key(extension),
            rf"{_BASE}\{extension}\shell",
            rf"{_BASE}\{extension}",
        ):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
            except OSError:
                pass


def _registered_command() -> str | None:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, _verb_key(_PROBE) + r"\command"
        ) as key:
            return winreg.QueryValueEx(key, None)[0]
    except OSError:
        return None


def _registered_icon() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _verb_key(_PROBE)) as key:
            return winreg.QueryValueEx(key, "Icon")[0]
    except OSError:
        return None


def installed() -> bool:
    return _registered_command() is not None


def refresh() -> None:
    """Ставит пункт или чинит его, если папку с программой перенесли."""
    if _registered_command() != _command() or _registered_icon() != str(_icon()):
        try:
            install()
        except OSError:
            pass
