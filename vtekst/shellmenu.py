"""The item "Convert to txt" in the right-click menu of Explorer.

It never appears by itself: it is turned on with a checkbox in the window of the first
start or in the "⋯" menu. It is written only for the current user (HKEY_CURRENT_USER)
and only for the types of files that the program can read. The command of the item
starts the program with the chosen file; if the program is already open, the file goes
there.

In Windows 11 the item is under "Show more options" (or right away with Shift + right
click): an ordinary program cannot get into the short menu.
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
    pythonw = Path(sys.executable).with_name("pythonw.exe")  # started from the sources
    return f'"{pythonw}" -E "{PROJECT_DIR / "run.pyw"}" "%1"'


def _icon() -> Path:
    bundled = PROJECT_DIR / "vtekst" / "assets" / "vtekst.ico"  # all sizes, from 16 to 256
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
            # Lets several files be chosen at once: every one of them comes to the program.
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
            # Our own keys are always deleted, the shared ones only if nothing is left in them:
            # they may hold items and settings of other programs.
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
    """Repairs an item that is already on: the folder with the program was moved or the
    language was changed. If there is no item, nothing is written."""
    if not installed():
        return
    key = _verb_key(_PROBE)
    now = (_registered(key + r"\command", None), _registered(key, "Icon"), _registered(key, None))
    if now != (_command(), str(_icon()), title()):
        try:
            install()
        except OSError:
            pass
