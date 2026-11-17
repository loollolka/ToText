"""Собирает «В текст.exe» — запускалку программы со своим значком.

Запуск: python launcher\\build.py [папка, куда положить копию exe]
Нужен только компилятор C#, который есть в каждой Windows (.NET Framework 4).
"""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT))

CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
EXE_NAME = "В текст.exe"


def make_icon(target: Path) -> None:
    """Значок из знака программы во всех нужных Windows размерах."""
    from PIL import Image
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QGuiApplication

    from vtekst.theme import mark_pixmap

    app = QGuiApplication.instance() or QGuiApplication(["build"])  # noqa: F841 - нужен Qt
    images = []
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        mark_pixmap(size, 1.0).toImage().save(buffer, "PNG")
        images.append(Image.open(io.BytesIO(bytes(buffer.data()))).convert("RGBA"))
    largest = images[-1]
    largest.save(target, format="ICO", sizes=[im.size for im in images], append_images=images[:-1])


def build() -> Path:
    if not CSC.is_file():
        raise SystemExit(f"Не найден компилятор C#: {CSC}")
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    icon = PROJECT / "vtekst" / "assets" / "vtekst.ico"
    make_icon(icon)

    source = (HERE / "VTekst.cs").read_text(encoding="utf-8")
    source = source.replace("__PROGRAM_FOLDER__", str(PROJECT))
    prepared = out / "VTekst.generated.cs"
    prepared.write_text(source, encoding="utf-8-sig")

    exe = PROJECT / EXE_NAME
    command = [
        str(CSC), "/nologo", "/target:winexe", "/optimize+", "/codepage:65001",
        f"/win32icon:{icon}", "/reference:System.Windows.Forms.dll",
        f"/out:{exe}", str(prepared),
    ]
    done = subprocess.run(command, capture_output=True, text=True, encoding="cp866", errors="replace")
    if done.returncode != 0:
        raise SystemExit(f"Сборка не удалась:\n{done.stdout}\n{done.stderr}")
    return exe


if __name__ == "__main__":
    built = build()
    print(f"собрано: {built} ({built.stat().st_size // 1024} КБ)")
    for folder in sys.argv[1:]:
        copy = Path(folder) / EXE_NAME
        shutil.copy2(built, copy)
        print(f"скопировано: {copy}")
