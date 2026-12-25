"""Starts the window of the program."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import traceback

from .i18n import T, app_title, language, load_language
from .paths import downloads_dir, log_dir, remember_program_folder, tmp_dir


def _setup_logging() -> None:
    logging.basicConfig(
        filename=str(log_dir() / "app.log"),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )

    def on_error(kind, value, trace) -> None:
        logging.error("Unhandled error:\n%s", "".join(traceback.format_exception(kind, value, trace)))
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox

            if QApplication.instance() is not None:
                QMessageBox.critical(
                    None, app_title(),
                    T(f"Что-то пошло не так: {value}\n\nПодробности записаны в журнал работы",
                      f"Something went wrong: {value}\n\nThe details are in the log files"),
                )
        except Exception:
            pass

    sys.excepthook = on_error


def apply_qt_language(app) -> None:
    """The standard buttons and menus of Qt (Yes, No, Copy) in the language of the program.
    They are in English anyway; Russian needs the translation that comes with Qt."""
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator

    previous = getattr(app, "_qt_translator", None)
    if previous is not None:
        app.removeTranslator(previous)
        app._qt_translator = None
    if language() != "ru":
        return
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    translator = QTranslator(app)
    if translator.load(QLocale(QLocale.Language.Russian), "qtbase", "_", folder):
        app.installTranslator(translator)
        app._qt_translator = translator  # keeps the garbage collector from deleting it


def create_application():
    """The Qt application with everything set up, for the window, the pictures and the checks."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("VTekst")
    app.setApplicationDisplayName(app_title())
    app.setStyle("Fusion")
    apply_qt_language(app)

    from . import theme

    theme.load_fonts()
    app.setFont(theme.ui_font(14))
    app.setWindowIcon(theme.app_icon())
    return app


def check_libraries() -> int:
    """Loads every big library and prints what is wrong with it.
    This is how ToText.exe checks the installation: the window has no console, and without
    the check nobody would see why it did not open."""
    import importlib

    from .runtime import prepare_libraries

    prepare_libraries()
    failed = 0
    # onnxruntime must come before sherpa_onnx, see diarize.py
    for name in (
        "PySide6.QtWidgets", "PySide6.QtMultimedia", "numpy", "av", "ctranslate2", "onnxruntime",
        "sherpa_onnx", "tokenizers", "faster_whisper", "pypdfium2", "yt_dlp",
    ):
        try:
            importlib.import_module(name)
        except Exception as exc:
            failed += 1
            print(f"{name}: {exc}", flush=True)
    return 1 if failed else 0


def main() -> int:
    arguments = sys.argv[1:]
    for name in ("PYTHONHOME", "PYTHONPATH"):  # the settings of another Python would break the worker
        os.environ.pop(name, None)
    if "--check" in arguments:
        return check_libraries()
    if any(arg.startswith("--shots") for arg in arguments):
        from .shots import main as make_pictures

        return make_pictures(arguments)

    load_language()
    _setup_logging()
    paths = [arg for arg in arguments if not arg.startswith("-")]

    if os.name == "nt":
        # Our own icon on the taskbar instead of the Python one.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("VTekst.App")
    app = create_application()

    from .singleton import SingleInstance

    instance = SingleInstance()
    if not instance.acquire():
        if os.name == "nt":
            # Let the window that is already open come to the front.
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        delivered = instance.send(paths)
        logging.info("already open, sent %d paths (%s)", len(paths), "ok" if delivered else "failed")
        return 0

    from .window import MainWindow

    # Leftovers of earlier runs: queues and sound of interrupted jobs.
    # Downloads from links are kept for 3 days, so the same link is not downloaded again.
    from .fetch import prune

    prune(downloads_dir())
    for leftover in [*tmp_dir().glob("queue-*"), *tmp_dir().glob("*.f32")]:
        try:
            leftover.unlink()
        except OSError:
            pass

    window = MainWindow()
    instance.received.connect(window.add_paths_and_raise)
    window.show()
    if "--explorer-menu" in arguments:  # the box was ticked in the window of the first start
        window.set_context_menu(True)
    window.sync_context_menu()
    remember_program_folder()  # this record also tells ToText.exe that the window has opened
    logging.info("window opened")
    if paths:
        window.add_paths(paths)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
