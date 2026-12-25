"""Speech recognition (Whisper through faster-whisper)."""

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
    """Tells Windows where the NVIDIA libraries from the nvidia-* packages are."""
    global _dlls_added
    if _dlls_added or os.name != "nt":
        return
    _dlls_added = True
    for folder in nvidia_folders():
        os.add_dll_directory(str(folder))
        os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")


def gpu_ready() -> bool:
    """There is an NVIDIA graphics card and the libraries for it. Without the libraries the card
    does not count: "processor only" was chosen at the installation, and that is no mistake."""
    _add_cuda_dlls()
    import ctranslate2

    if not nvidia_folders() and ctypes.util.find_library("cublas64_12") is None:
        return False
    return ctranslate2.get_cuda_device_count() > 0


# How much video memory (MB) the model needs in each format. Measured on a long
# recording, with about 0.8 GB to spare. The full format (float16) is taken only when
# there is plenty of room: if the memory runs out, Windows gives no error but starts
# swapping, and the recognition becomes several times slower.
_VRAM_NEEDED = {
    "accurate": {"float16": 6000, "int8_float16": 3300},
    "fast": {"float16": 4500, "int8_float16": 1900},
}


def free_vram_mb() -> int | None:
    """Free video memory of the first NVIDIA card; None if it could not be found out."""
    try:
        output = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=0x08000000 if os.name == "nt" else 0,  # no console window
        ).stdout
        return int(output.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def plan_attempts(quality: str, gpu_present: bool, free_mb: int | None) -> list[tuple[str, str]]:
    """What to try and in which order: (device, format of the model)."""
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


# How much video memory (MB) every chunk processed at the same time adds.
# Measured: ~380 per chunk for the accurate model, ~145 for the fast one.
_VRAM_PER_ITEM = {"accurate": 400, "fast": 160}
_VRAM_MARGIN = 700
_MAX_BATCH = 8


def batch_size_for(quality: str, device: str, free_mb: int | None) -> int:
    """How many 30-second chunks to recognize at the same time."""
    if device != "cuda":
        return 4
    if free_mb is None:
        return 2  # the free memory is unknown, so be careful
    fits = (free_mb - _VRAM_MARGIN) // _VRAM_PER_ITEM.get(quality, 400)
    return int(max(1, min(_MAX_BATCH, fits)))


class Recognizer:
    """Keeps the loaded model between files, so that it is not loaded every time."""

    def __init__(self) -> None:
        self._model = None
        self._quality: str | None = None
        self.device = "cpu"
        self.compute_type = "int8"
        self.gpu_present = False  # is there an NVIDIA graphics card ready to work
        self.gpu_error = ""  # why it did not work; empty: not enough free memory

    def unload(self) -> None:
        """Frees the video memory (before a translation)."""
        if self._model is not None:
            self._model = None
            self._quality = None
            import gc

            gc.collect()

    def load(self, quality: str, on_download: models.Progress | None = None) -> str:
        """Loads the model of the given quality. Returns "cuda" or "cpu"."""
        if self._model is not None and self._quality == quality:
            return self.device
        self._model = None  # free the memory before the next model is loaded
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
                # A second of silence: the libraries of the graphics card are loaded only at the
                # first calculation, and it is better to see an error now than during a recording.
                warmup, _ = model.transcribe(
                    np.zeros(SAMPLE_RATE, dtype=np.float32), language="en", beam_size=1
                )
                list(warmup)
            except Exception as exc:  # no CUDA libraries, not enough video memory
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
        """Returns the words with their times, the language and how sure the model is of it."""
        if self._model is None:
            raise RuntimeError("The model is not loaded")
        from faster_whisper import BatchedInferencePipeline

        duration = len(audio) / SAMPLE_RATE
        free = free_vram_mb() if self.device == "cuda" else None
        # The recording is cut at pauses into chunks of up to 30 seconds, and every chunk is
        # recognized on its own, several at a time. The usual mode levels the volume over the
        # whole recording at once: one sharp sound in the middle, and the model writes the
        # whole text without full stops and capital letters. Here every chunk has its own
        # volume; it is also several times faster.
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
