"""Распознавание речи (Whisper через faster-whisper)."""

from __future__ import annotations

import ctypes.util
import os
import subprocess
from typing import Callable

import numpy as np

from . import models
from .audio import SAMPLE_RATE
from .i18n import T
from .merge import Word
from .runtime import nvidia_folders

_dlls_added = False


def _add_cuda_dlls() -> None:
    """Подсказывает Windows, где лежат библиотеки NVIDIA из пакетов nvidia-*."""
    global _dlls_added
    if _dlls_added or os.name != "nt":
        return
    _dlls_added = True
    for folder in nvidia_folders():
        os.add_dll_directory(str(folder))
        os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")


def gpu_ready() -> bool:
    """Есть видеокарта NVIDIA и библиотеки для неё. Без библиотек карту не считаем:
    при установке выбрали «только процессор», и это не ошибка."""
    _add_cuda_dlls()
    import ctranslate2

    if not nvidia_folders() and ctypes.util.find_library("cublas64_12") is None:
        return False
    return ctranslate2.get_cuda_device_count() > 0


# Сколько видеопамяти (МБ) нужно модели в каждом формате. Замерено на длинной
# записи, с запасом около 0,8 ГБ. Полный формат (float16) берём,
# только когда места много: если память кончается, Windows не выдаёт ошибку, а
# начинает подкачку, и распознавание замедляется в разы.
_VRAM_NEEDED = {
    "accurate": {"float16": 6000, "int8_float16": 3300},
    "fast": {"float16": 4500, "int8_float16": 1900},
}


def free_vram_mb() -> int | None:
    """Свободная видеопамять первой видеокарты NVIDIA; None — узнать не удалось."""
    try:
        output = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=0x08000000 if os.name == "nt" else 0,  # без окна консоли
        ).stdout
        return int(output.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def plan_attempts(quality: str, gpu_present: bool, free_mb: int | None) -> list[tuple[str, str]]:
    """В каком порядке пробовать: (устройство, формат модели)."""
    attempts: list[tuple[str, str]] = []
    if gpu_present:
        needed = _VRAM_NEEDED[quality]
        if free_mb is None:
            attempts += [("cuda", "int8_float16")]
        else:
            if free_mb >= needed["float16"]:
                attempts.append(("cuda", "float16"))
            if free_mb >= needed["int8_float16"]:
                attempts.append(("cuda", "int8_float16"))
    attempts.append(("cpu", "int8"))
    return attempts


# Сколько видеопамяти (МБ) добавляет каждый кусок в одновременной обработке.
# Замерено: точная модель ~380, быстрая ~145 на кусок.
_VRAM_PER_ITEM = {"accurate": 400, "fast": 160}
_VRAM_MARGIN = 700
_MAX_BATCH = 8


def batch_size_for(quality: str, device: str, free_mb: int | None) -> int:
    """Сколько 30-секундных кусков распознавать одновременно."""
    if device != "cuda":
        return 4
    if free_mb is None:
        return 2  # не знаем, сколько памяти свободно, — осторожно
    fits = (free_mb - _VRAM_MARGIN) // _VRAM_PER_ITEM.get(quality, 400)
    return int(max(1, min(_MAX_BATCH, fits)))


class Recognizer:
    """Держит загруженную модель между файлами, чтобы не грузить её каждый раз."""

    def __init__(self) -> None:
        self._model = None
        self._quality: str | None = None
        self.device = "cpu"
        self.compute_type = "int8"
        self.gpu_present = False  # есть ли видеокарта NVIDIA, готовая к работе
        self.gpu_error = ""  # почему она не заработала; пусто — не хватило свободной памяти

    def unload(self) -> None:
        """Освобождает видеопамять (перед переводом)."""
        if self._model is not None:
            self._model = None
            self._quality = None
            import gc

            gc.collect()

    def load(self, quality: str, on_download: models.Progress | None = None) -> str:
        """Загружает модель нужного качества. Возвращает «cuda» или «cpu»."""
        if self._model is not None and self._quality == quality:
            return self.device
        self._model = None  # освобождаем память до загрузки следующей модели
        folder = models.ensure_whisper(quality, on_download)

        self.gpu_present, self.gpu_error = gpu_ready(), ""
        from faster_whisper import WhisperModel

        attempts = plan_attempts(
            quality, self.gpu_present, free_vram_mb() if self.gpu_present else None
        )

        last_error: Exception | None = None
        for device, compute_type in attempts:
            try:
                model = WhisperModel(
                    str(folder),
                    device=device,
                    compute_type=compute_type,
                    cpu_threads=max(2, (os.cpu_count() or 4) // 2),
                )
                # Секунда тишины: библиотеки видеокарты подгружаются только при
                # первом расчёте, и ошибку лучше увидеть сейчас, а не на записи.
                warmup, _ = model.transcribe(
                    np.zeros(SAMPLE_RATE, dtype=np.float32), language="en", beam_size=1
                )
                list(warmup)
            except Exception as exc:  # нет библиотек CUDA, не хватает видеопамяти
                last_error = exc
                if device == "cuda" and "out of memory" not in str(exc).lower():
                    self.gpu_error = str(exc)
                continue
            self._model, self._quality, self.device = model, quality, device
            self.compute_type = compute_type
            return device
        raise RuntimeError(T(
            f"Не удалось загрузить модель распознавания: {last_error}",
            f"The speech model could not be loaded: {last_error}",
        ))

    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None,
        on_segment: Callable[[float, float, str], None] | None = None,
        on_progress: Callable[[float], None] | None = None,
    ) -> tuple[list[Word], str, float]:
        """Возвращает слова с временем, язык записи и уверенность в языке."""
        if self._model is None:
            raise RuntimeError("The model is not loaded")
        from faster_whisper import BatchedInferencePipeline

        duration = len(audio) / SAMPLE_RATE
        free = free_vram_mb() if self.device == "cuda" else None
        # Запись режется по паузам на куски до 30 секунд, и каждый кусок
        # распознаётся отдельно, несколько за раз. Обычный режим выравнивает
        # громкость по всей записи сразу: один резкий звук в середине — и модель
        # пишет весь текст без точек и заглавных букв. Здесь у каждого куска своя
        # громкость; заодно это в несколько раз быстрее.
        segments, info = BatchedInferencePipeline(self._model).transcribe(
            audio,
            language=language,
            batch_size=batch_size_for(self._quality or "accurate", self.device, free),
            beam_size=5,
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            condition_on_previous_text=False,
            language_detection_segments=3,
        )
        words: list[Word] = []
        for segment in segments:
            if segment.words:
                words.extend(Word(w.start, w.end, w.word) for w in segment.words)
            elif segment.text.strip():
                words.append(Word(segment.start, segment.end, " " + segment.text.strip()))
            if on_segment is not None:
                on_segment(segment.start, segment.end, segment.text.strip())
            if on_progress is not None and duration > 0:
                on_progress(min(1.0, segment.end / duration))
        if on_progress is not None:
            on_progress(1.0)
        return words, info.language, float(info.language_probability)
