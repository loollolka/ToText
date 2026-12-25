"""Draws vtekst/assets/vtekst.ico, the icon of ToText.exe, from the mark of the program.

Only needed after a change of the mark: python launcher/make_icon.py
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))


def make_icon(target: Path) -> None:
    from PIL import Image
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QGuiApplication

    from vtekst.theme import mark_pixmap

    app = QGuiApplication.instance() or QGuiApplication(["icon"])  # noqa: F841 - Qt needs it
    images = []
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        mark_pixmap(size, 1.0).toImage().save(buffer, "PNG")
        images.append(Image.open(io.BytesIO(bytes(buffer.data()))).convert("RGBA"))
    largest = images[-1]
    largest.save(target, format="ICO", sizes=[im.size for im in images], append_images=images[:-1])


if __name__ == "__main__":
    make_icon(PROJECT / "vtekst" / "assets" / "vtekst.ico")
