"""Запуск окна программы."""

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
    """Стандартные кнопки и меню Qt («Да», «Нет», «Копировать») — на языке программы.
    По-английски они и так, для русского нужен перевод из самого Qt."""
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
        app._qt_translator = translator  # не даём сборщику мусора его удалить


def create_application():
    """Настроенное приложение Qt: общее для окна, картинок и проверок."""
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
    """Загружает каждую большую библиотеку и печатает, что с ней не так.
    Так ToText.exe проверяет установку: у окна программы нет консоли, и без
    проверки было бы не видно, почему оно не открылось."""
    import importlib

    from .runtime import prepare_libraries

    prepare_libraries()
    failed = 0
    # onnxruntime обязательно раньше sherpa_onnx, см. diarize.py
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
    for name in ("PYTHONHOME", "PYTHONPATH"):  # настройки чужого Python сломали бы обработчик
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
        # Свой значок на панели задач вместо значка Python.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("VTekst.App")
    app = create_application()

    from .singleton import SingleInstance

    instance = SingleInstance()
    if not instance.acquire():
        if os.name == "nt":
            # Разрешаем уже открытому окну выйти на передний план.
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        delivered = instance.send(paths)
        logging.info("already open, sent %d paths (%s)", len(paths), "ok" if delivered else "failed")
        return 0

    from .window import MainWindow

    # Остатки прошлых запусков: очереди и звук прерванных обработок.
    # Скачанное по ссылкам храним 3 дня: та же ссылка не будет качаться заново.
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
    if "--explorer-menu" in arguments:  # галочку поставили в окне первого запуска
        window.set_context_menu(True)
    window.sync_context_menu()
    remember_program_folder()  # заодно ToText.exe видит по этой записи, что окно открылось
    logging.info("window opened")
    if paths:
        window.add_paths(paths)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
