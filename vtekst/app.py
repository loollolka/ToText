"""Запуск окна программы."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import traceback

from . import APP_TITLE
from .paths import downloads_dir, log_dir, remember_program_folder, tmp_dir


def _setup_logging() -> None:
    logging.basicConfig(
        filename=str(log_dir() / "app.log"),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )

    def on_error(kind, value, trace) -> None:
        logging.error("Необработанная ошибка:\n%s", "".join(traceback.format_exception(kind, value, trace)))
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox

            if QApplication.instance() is not None:
                QMessageBox.critical(
                    None, APP_TITLE,
                    f"Что-то пошло не так: {value}\n\nПодробности записаны в журнал работы",
                )
        except Exception:
            pass

    sys.excepthook = on_error


def _install_russian(app) -> None:
    """Стандартные кнопки и меню Qt («Да», «Нет», «Копировать») — по-русски."""
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator

    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    translator = QTranslator(app)
    if translator.load(QLocale(QLocale.Language.Russian), "qtbase", "_", folder):
        app.installTranslator(translator)
        app._qt_translator = translator  # не даём сборщику мусора его удалить


def main() -> int:
    _setup_logging()
    paths = [arg for arg in sys.argv[1:] if not arg.startswith("-")]

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    if os.name == "nt":
        # Свой значок на панели задач вместо значка Python.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("VTekst.App")
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv[:1])
    app.setApplicationName("VTekst")
    app.setApplicationDisplayName(APP_TITLE)
    app.setStyle("Fusion")
    _install_russian(app)

    from .singleton import SingleInstance

    instance = SingleInstance()
    if not instance.acquire():
        if os.name == "nt":
            # Разрешаем уже открытому окну выйти на передний план.
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        delivered = instance.send(paths)
        logging.info("программа уже открыта, передано путей: %d (%s)", len(paths), "ок" if delivered else "не удалось")
        return 0

    from . import theme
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

    theme.load_fonts()
    app.setFont(theme.ui_font(14))
    app.setWindowIcon(theme.app_icon())

    window = MainWindow()
    instance.received.connect(window.add_paths_and_raise)
    window.show()
    window.sync_context_menu()
    remember_program_folder()  # чтобы «В текст.exe» нашёл программу, где бы она ни лежала
    logging.info("окно открыто")
    if paths:
        window.add_paths(paths)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
