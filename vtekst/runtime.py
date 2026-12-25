"""What has to be done before the big libraries are loaded.

1. The Visual C++ runtime. ctranslate2 and onnxruntime need msvcp140.dll. A clean
   Windows does not have it: it comes with the "Visual C++ Redistributable" that
   other programs install, and an old copy of it makes these libraries crash.
   PySide6 brings the same files along, so the newer copy of the two is loaded first.
2. ONNX Runtime reports its use to Microsoft unless it is told not to (Privacy.md in
   its folder). This program promises that nothing leaves the PC, so it is told.
3. The NVIDIA libraries. They are optional, see the "nvidia" extra in pyproject.toml.
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
from pathlib import Path

CPP_RUNTIME = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll")


def file_version(path: Path) -> tuple[int, int, int, int]:
    """14.44.35211.0 of a DLL; zeros if it cannot be read."""
    api = ctypes.WinDLL("version")
    name = str(path)
    size = api.GetFileVersionInfoSizeW(name, None)
    if not size:
        return (0, 0, 0, 0)
    data = ctypes.create_string_buffer(size)
    found, length = ctypes.c_void_p(), ctypes.c_uint()
    if not api.GetFileVersionInfoW(name, 0, size, data) or not api.VerQueryValueW(
        data, "\\", ctypes.byref(found), ctypes.byref(length)
    ):
        return (0, 0, 0, 0)
    numbers = ctypes.cast(found, ctypes.POINTER(ctypes.c_uint32))
    high, low = numbers[2], numbers[3]
    return (high >> 16, high & 0xFFFF, low >> 16, low & 0xFFFF)


def _package_folder(name: str) -> Path | None:
    spec = importlib.util.find_spec(name)  # finds the package without loading it
    if spec is None or not spec.submodule_search_locations:
        return None
    return Path(list(spec.submodule_search_locations)[0])


def prepare_libraries() -> None:
    """Call it in every process before the first import of ctranslate2 or onnxruntime."""
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    _load_cpp_runtime()


def _load_cpp_runtime() -> None:
    if os.name != "nt":
        return
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    folders = [Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32", _package_folder("PySide6")]
    for name in CPP_RUNTIME:
        if kernel32.GetModuleHandleW(name):
            continue  # Python has already loaded its own copy
        copies = [folder / name for folder in folders if folder and (folder / name).is_file()]
        if not copies:
            continue
        try:
            ctypes.WinDLL(str(max(copies, key=file_version)))
        except OSError:
            pass


def nvidia_folders() -> list[Path]:
    """Folders with the NVIDIA libraries; empty if only the processor was chosen at the installation."""
    root = _package_folder("nvidia")
    return [folder for folder in root.glob("*/bin") if folder.is_dir()] if root else []
