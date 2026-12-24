"""Пункт «Конвертировать в txt» в меню правой кнопки Проводника.

Сам не появляется: его включают галочкой в окне первого запуска или в меню «⋯».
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
from .i18n import T
from .paths import PROJECT_DIR, app_dir, launcher_exe

VERB = "VTekst.Convert"
_BASE = r"Software\Classes\SystemFileAssociations"
_PROBE = ".mp3"


def title() -> str:
    return T("Конвертировать в txt", "Convert to txt")


def _command() -> str:
    exe = launcher_exe()
    if exe.is_file():
        return f'"{exe}" "%1"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")  # запуск из исходников
    return f'"{pythonw}" -E "{PROJECT_DIR / "run.pyw"}" "%1"'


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
            winreg.SetValueEx(key, None, 0, winreg.REG_SZ, title())
            winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, icon)
            # Разрешает выбрать сразу несколько файлов: каждый придёт в программу.
            winreg.SetValueEx(key, "MultiSelectModel", 0, winreg.REG_SZ, "Player")
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, _verb_key(extension) + r"\command"
        ) as key:
            winreg.SetValueEx(key, None, 0, winreg.REG_SZ, command)


def _is_empty(path: str) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            subkeys, values, _changed = winreg.QueryInfoKey(key)
            return not subkeys and not values
    except OSError:
        return False


def uninstall() -> None:
    for extension in sorted(SUPPORTED_EXTENSIONS):
        own = (_verb_key(extension) + r"\command", _verb_key(extension))
        shared = (rf"{_BASE}\{extension}\shell", rf"{_BASE}\{extension}")
        for path in (*own, *shared):
            # Свои ключи удаляем всегда, общие — только если в них ничего не
            # осталось: там могут быть пункты и настройки других программ.
            if path in shared and not _is_empty(path):
                continue
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
            except OSError:
                pass


def _registered(path: str, name: str | None) -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def installed() -> bool:
    return _registered(_verb_key(_PROBE) + r"\command", None) is not None


def refresh() -> None:
    """Чинит уже включённый пункт: папку с программой перенесли или сменили язык.
    Если пункта нет, ничего не записывает."""
    if not installed():
        return
    key = _verb_key(_PROBE)
    now = (_registered(key + r"\command", None), _registered(key, "Icon"), _registered(key, None))
    if now != (_command(), str(_icon()), title()):
        try:
            install()
        except OSError:
            pass
