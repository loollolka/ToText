"""Where the program keeps its data.

Everything big (libraries, models) is in one folder of the user with a short path and
not next to the code: this way the folder with the program can be moved anywhere, and
a long path to it breaks nothing.

The environment variable TOTEXT_DATA sets another data folder. ToText.exe understands
it too; it is there for checks, so that the real settings are not touched.
"""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR_NAME = "VTekst"

# The folder with the code of the program (where run.pyw is).
PROJECT_DIR = Path(__file__).resolve().parent.parent


def custom_data() -> bool:
    """The data folder was set by hand, so this is not a normal installation."""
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
    """Sound downloaded from links. It is kept for 3 days, old files are removed at the start."""
    return _sub("downloads")


def settings_file() -> Path:
    return app_dir() / "settings.ini"


def launcher_exe() -> Path:
    """ToText.exe next to the code. The sources do not have it until build.cmd is run."""
    return PROJECT_DIR / "ToText.exe"


def remember_program_folder() -> None:
    """Writes down where the program is: a copy of ToText.exe in another place (for example
    on the desktop) finds it by this record."""
    try:
        (app_dir() / "program_folder.txt").write_text(str(PROJECT_DIR), encoding="utf-8")
    except OSError:
        pass
