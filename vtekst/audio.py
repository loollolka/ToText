"""Gets the sound out of audio and video files."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np

from .i18n import T

SAMPLE_RATE = 16000


class NoAudioError(RuntimeError):
    """The file has no sound track, or it could not be read."""


def decode_audio(
    path: str | Path,
    on_progress: Callable[[float], None] | None = None,
    start: float | None = None,
    end: float | None = None,
) -> np.ndarray:
    """Returns the sound of a file: mono, 16 kHz, float32 in the range [-1, 1].

    start and end (seconds from the beginning of the file) limit it to that part. The file
    is not read as a whole then: reading begins at the place closest to start.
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
    origin: float | None = None  # where the first frame that was read is, from the beginning of the file
    with container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise NoAudioError(T("В файле нет звуковой дорожки", "The file has no sound"))

        duration = float(container.duration) / 1_000_000 if container.duration else 0.0
        # In some files the time of the frames does not start at zero.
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
                continue  # skip the broken piece, go on with the rest
            for frame in frames:
                if origin is None:
                    origin = (float(frame.time) - base) if frame.time is not None else 0.0
                    if begin == 0:
                        origin = 0.0  # from the beginning of the file: count strictly from the first frame
                for out in resampler.resample(frame):
                    block = out.to_ndarray().reshape(-1)
                    chunks.append(block.copy())
                    samples += block.shape[0]
            reached = (origin or 0.0) + samples / SAMPLE_RATE
            if finish is not None and reached >= finish + 0.5:
                break  # the part we need has been read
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
    """Length of the recording in seconds; 0 if the file does not tell it."""
    import av

    try:
        with av.open(str(path), mode="r") as container:
            return float(container.duration) / 1_000_000 if container.duration else 0.0
    except Exception:
        return 0.0


def parse_clock(text: str) -> float | None:
    """Turns "5:30", "1:02:03", "90" or "1:05,5" into seconds. Empty or nonsense → None."""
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
