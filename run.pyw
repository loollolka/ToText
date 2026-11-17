"""Точка входа: открывает окно «В текст». Файлы можно передать аргументами."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from vtekst.app import main  # noqa: E402 - сначала путь, потом импорт

sys.exit(main())
