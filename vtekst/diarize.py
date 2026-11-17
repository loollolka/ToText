"""Разделение по говорящим: кто и когда говорил.

Конвейер из трёх шагов:

1. Модель сегментации (pyannote segmentation 3.0) смотрит запись окнами по
   10 секунд и для каждого окна отмечает, когда говорит «первый», «второй» и
   «третий» человек в этом окне. Кто из них кто в масштабе всей записи, она не
   знает — это «местные» говорящие.
2. Для каждого местного говорящего считается голосовой отпечаток.
3. Отпечатки группируются (см. clustering.py) — так местные говорящие
   становятся настоящими.

Окна идут с шагом 5 секунд, и от каждого берётся середина: там модель видит
контекст с обеих сторон и ошибается реже.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from .audio import SAMPLE_RATE
from .clustering import Fragment, Params, group_fragments
from .merge import Turn

WINDOW = 160_000  # 10 секунд
STEP = 80_000  # 5 секунд
HOP = 270  # один кадр модели — 270 отсчётов (~17 мс)
FRAME_OFFSET = 360  # середина «поля зрения» первого кадра
FRAMES = 589
LOCAL_SPEAKERS = 3

# Модель выдаёт один из семи вариантов на кадр: тишина, один из трёх говорящих
# или пара говорящих одновременно.
_POWERSET = np.array(
    [
        [0, 0, 0],
        [1, 0, 0],
        [0, 1, 0],
        [0, 0, 1],
        [1, 1, 0],
        [1, 0, 1],
        [0, 1, 1],
    ],
    dtype=bool,
)

MIN_ACTIVE_S = 0.25  # короче — считаем шумом
MIN_EMBED_S = 1.0  # столько чистой речи нужно для надёжного отпечатка
MIN_WEAK_EMBED_S = 0.5
MERGE_GAP_S = 0.5  # паузу короче этого внутри реплики не считаем концом реплики


@dataclass
class Unit:
    """Местный говорящий одного окна."""

    window: int
    local: int
    runs: list[tuple[float, float]]  # его речь в «своей» части окна, в секундах записи
    duration: float = 0.0  # сколько звука ушло на отпечаток
    vector: np.ndarray | None = None


@dataclass
class Units:
    units: list[Unit] = field(default_factory=list)
    seconds: float = 0.0


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Непрерывные участки True: [начало, конец) в кадрах."""
    if not mask.any():
        return []
    padded = np.concatenate(([False], mask, [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def _frame_to_sample(frame: int) -> int:
    return frame * HOP + FRAME_OFFSET


def _local_activity(session, padded: np.ndarray, starts: list[int], on_progress) -> np.ndarray:
    """Для каждого окна: кадры × местные говорящие, True — говорит."""
    name = session.get_inputs()[0].name
    out = np.zeros((len(starts), FRAMES, LOCAL_SPEAKERS), dtype=bool)
    batch = 16
    for b in range(0, len(starts), batch):
        chunk = starts[b : b + batch]
        x = np.stack([padded[s : s + WINDOW] for s in chunk])[:, None, :]
        y = session.run(None, {name: x})[0]
        frames = min(FRAMES, y.shape[1])
        out[b : b + len(chunk), :frames] = _POWERSET[np.argmax(y[:, :frames], axis=-1)]
        if on_progress is not None:
            on_progress(min(1.0, (b + len(chunk)) / len(starts)))
    return out


def extract_units(
    audio: np.ndarray,
    segmentation_model: str | Path,
    embedding_model: str | Path,
    threads: int = 4,
    on_progress: Callable[[float], None] | None = None,
) -> Units:
    """Шаги 1 и 2: местные говорящие и их голосовые отпечатки."""
    # Порядок импорта важен: sherpa-onnx несёт свою копию onnxruntime.dll, и
    # «большой» onnxruntime должен загрузиться первым.
    import onnxruntime as ort
    import sherpa_onnx

    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.log_severity_level = 3
    session = ort.InferenceSession(
        str(segmentation_model), options, providers=["CPUExecutionProvider"]
    )
    extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(embedding_model), num_threads=threads
        )
    )

    total = len(audio)
    count = max(0, -(-(total - WINDOW) // STEP)) + 1
    starts = [k * STEP for k in range(count)]
    padded = np.zeros(starts[-1] + WINDOW, dtype=np.float32)
    padded[:total] = audio

    def report(lo: float, hi: float):
        if on_progress is None:
            return None
        return lambda value: on_progress(lo + (hi - lo) * value)

    activity = _local_activity(session, padded, starts, report(0.0, 0.1))

    frame_samples = _frame_to_sample(np.arange(FRAMES)) + HOP // 2
    result = Units(seconds=total / SAMPLE_RATE)
    for k, start in enumerate(starts):
        keep_lo = 0 if k == 0 else (WINDOW - STEP) // 2
        keep_hi = WINDOW if k == count - 1 else (WINDOW + STEP) // 2
        kept = (frame_samples >= keep_lo) & (frame_samples < keep_hi)
        # Кадры за концом записи — это дописанная тишина.
        kept &= start + frame_samples < total
        alone = activity[k].sum(axis=1) == 1
        for local in range(LOCAL_SPEAKERS):
            active = activity[k, :, local]
            runs = [
                (
                    (start + _frame_to_sample(a)) / SAMPLE_RATE,
                    min(start + _frame_to_sample(b), total) / SAMPLE_RATE,
                )
                for a, b in _runs(active & kept)
            ]
            if not runs or sum(e - s for s, e in runs) < MIN_ACTIVE_S:
                continue
            unit = Unit(k, local, runs)
            # Отпечаток считаем по всей речи этого человека в окне, а не только
            # по середине: чем больше звука, тем он точнее.
            for mask, minimum in ((active & alone, MIN_EMBED_S), (active, MIN_WEAK_EMBED_S)):
                pieces = [
                    padded[start + _frame_to_sample(a) : start + _frame_to_sample(b)]
                    for a, b in _runs(mask)
                ]
                samples = np.concatenate(pieces) if pieces else np.zeros(0, np.float32)
                if len(samples) >= minimum * SAMPLE_RATE:
                    unit.vector = _embed(extractor, samples)
                    unit.duration = len(samples) / SAMPLE_RATE
                    if unit.vector is not None:
                        break
            result.units.append(unit)
        if on_progress is not None:
            on_progress(0.1 + 0.9 * (k + 1) / count)
    return result


def _embed(extractor, samples: np.ndarray) -> np.ndarray | None:
    stream = extractor.create_stream()
    stream.accept_waveform(SAMPLE_RATE, samples)
    stream.input_finished()
    if not extractor.is_ready(stream):
        return None
    vector = np.asarray(extractor.compute(stream), dtype=np.float32)
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 and np.isfinite(norm) else None


def resolve(
    units: Units,
    num_speakers: int | None = None,
    params: Params = Params(),
) -> list[Turn]:
    """Шаг 3: местные говорящие → настоящие, и готовая лента «кто когда говорил»."""
    fragments = [Fragment(i, u.duration, u.vector) for i, u in enumerate(units.units)]
    mapping = group_fragments(fragments, num_speakers, params)

    labelled: list[Turn] = []
    orphans: list[tuple[float, float]] = []
    for i, unit in enumerate(units.units):
        for start, end in unit.runs:
            if i in mapping:
                labelled.append(Turn(start, end, mapping[i]))
            else:
                orphans.append((start, end))
    if not labelled:
        return []

    # Обрывки без отпечатка (междометия вроде «угу») отдаём тому, кто говорил рядом.
    labelled.sort(key=lambda t: t.start)
    for start, end in orphans:
        nearest = min(labelled, key=lambda t: max(t.start - end, start - t.end, 0.0))
        labelled.append(Turn(start, end, nearest.speaker))

    labelled.sort(key=lambda t: (t.speaker, t.start))
    merged: list[Turn] = []
    for turn in labelled:
        last = merged[-1] if merged else None
        if last and last.speaker == turn.speaker and turn.start - last.end <= MERGE_GAP_S:
            merged[-1] = Turn(last.start, max(last.end, turn.end), last.speaker)
        else:
            merged.append(turn)
    merged.sort(key=lambda t: (t.start, t.end))
    return merged


def diarize(
    audio: np.ndarray,
    segmentation_model: str | Path,
    embedding_model: str | Path,
    num_speakers: int | None = None,
    threads: int = 4,
    on_progress: Callable[[float], None] | None = None,
) -> list[Turn]:
    units = extract_units(audio, segmentation_model, embedding_model, threads, on_progress)
    return resolve(units, num_speakers)
