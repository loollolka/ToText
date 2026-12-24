"""Достаёт звук из аудио- и видеофайлов."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np

from .i18n import T

SAMPLE_RATE = 16000


class NoAudioError(RuntimeError):
    """В файле нет звуковой дорожки или её не удалось прочитать."""


def decode_audio(
    path: str | Path,
    on_progress: Callable[[float], None] | None = None,
    start: float | None = None,
    end: float | None = None,
) -> np.ndarray:
    """Возвращает звук файла: моно, 16 кГц, float32 в диапазоне [-1, 1].

    start и end (секунды от начала файла) — только этот отрезок. Файл при этом
    не читается целиком: чтение начинается с ближайшего к start места.
    """
    import av

    try:
        container = av.open(str(path), mode="r")
    except Exception as exc:
        raise NoAudioError(T(
            f"Файл не открывается как аудио или видео ({exc})",
            f"The file does not open as audio or video ({exc})",
        )) from exc

    begin = max(0.0, float(start or 0.0))
    finish = float(end) if end is not None and end > begin else None
    chunks: list[np.ndarray] = []
    origin: float | None = None  # где (от начала файла) оказался первый прочитанный кадр
    with container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise NoAudioError(T("В файле нет звуковой дорожки", "The file has no sound"))

        duration = float(container.duration) / 1_000_000 if container.duration else 0.0
        # У некоторых файлов время кадров отсчитывается не от нуля.
        base = float(container.start_time) / 1_000_000 if container.start_time else 0.0
        if begin > 0:
            try:
                container.seek(int((begin + base) * 1_000_000), backward=True, any_frame=False)
            except av.error.FFmpegError:
                container.seek(0)
        want = (finish if finish is not None else duration) - begin
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)

        samples = 0
        last_reported = -1.0
        for packet in container.demux(stream):
            try:
                frames = packet.decode()
            except av.error.InvalidDataError:
                continue  # битый кусок пропускаем, остальное читаем дальше
            for frame in frames:
                if origin is None:
                    origin = (float(frame.time) - base) if frame.time is not None else 0.0
                    if begin == 0:
                        origin = 0.0  # с начала файла — отсчёт строго от первого кадра
                for out in resampler.resample(frame):
                    block = out.to_ndarray().reshape(-1)
                    chunks.append(block.copy())
                    samples += block.shape[0]
            reached = (origin or 0.0) + samples / SAMPLE_RATE
            if finish is not None and reached >= finish + 0.5:
                break  # нужный отрезок прочитан
            if on_progress is not None and want > 0:
                fraction = min(1.0, max(0.0, reached - begin) / want)
                if fraction - last_reported >= 0.01:
                    last_reported = fraction
                    on_progress(fraction)
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1).copy())

    if not chunks:
        raise NoAudioError(T("Звуковая дорожка пустая", "The sound track is empty"))
    audio = np.concatenate(chunks).astype(np.float32)
    audio /= 32768.0
    if begin > 0 or finish is not None:
        skip = max(0, int(round((begin - (origin or 0.0)) * SAMPLE_RATE)))
        audio = audio[skip:]
        if finish is not None:
            audio = audio[: int(round((finish - begin) * SAMPLE_RATE))]
        if len(audio) < SAMPLE_RATE // 4:
            raise NoAudioError(T(
                "В выбранном отрезке нет звука — проверьте начало и конец",
                "There is no sound in this part: check the start and the end",
            ))
    if on_progress is not None:
        on_progress(1.0)
    return audio


def media_duration(path: str | Path) -> float:
    """Длительность записи в секундах; 0 — если файл её не сообщает."""
    import av

    try:
        with av.open(str(path), mode="r") as container:
            return float(container.duration) / 1_000_000 if container.duration else 0.0
    except Exception:
        return 0.0


def parse_clock(text: str) -> float | None:
    """«5:30», «1:02:03», «90» или «1:05,5» → секунды. Пусто или ерунда → None."""
    text = text.strip().replace(",", ".")
    if not text:
        return None
    parts = text.split(":")
    if len(parts) > 3:
        return None
    try:
        values = [float(part) for part in parts]
    except ValueError:
        return None
    if any(value < 0 for value in values) or any(value >= 60 for value in values[1:]):
        return None
    seconds = 0.0
    for value in values:
        seconds = seconds * 60 + value
    return seconds
