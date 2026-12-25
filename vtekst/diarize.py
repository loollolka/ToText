"""Telling the speakers apart: who spoke and when.

There are three steps:

1. The segmentation model (pyannote segmentation 3.0) goes through the recording in
   windows of 10 seconds and marks when the "first", the "second" and the "third"
   person of each window speaks. It does not know who they are in the recording as a
   whole: these are "local" speakers.
2. A voiceprint is calculated for every local speaker.
3. The voiceprints are grouped (see clustering.py): this turns the local speakers into
   real ones.

The windows go in steps of 5 seconds, and only the middle of each is used: there the
model sees the context on both sides and makes fewer mistakes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from .audio import SAMPLE_RATE
from .clustering import Fragment, Params, group_fragments
from .merge import Turn

WINDOW = 160_000  # 10 seconds
STEP = 80_000  # 5 seconds
HOP = 270  # one frame of the model is 270 samples (~17 ms)
FRAME_OFFSET = 360  # the middle of what the first frame "sees"
FRAMES = 589
LOCAL_SPEAKERS = 3

# The model gives one of seven answers per frame: silence, one of three speakers
# or a pair of speakers at the same time.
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

MIN_ACTIVE_S = 0.25  # anything shorter counts as noise
MIN_EMBED_S = 1.0  # a reliable voiceprint needs this much clean speech
MIN_WEAK_EMBED_S = 0.5
MERGE_GAP_S = 0.5  # a pause shorter than this does not end the turn


@dataclass
class Unit:
    """A local speaker of one window."""

    window: int
    local: int
    runs: list[tuple[float, float]]  # their speech in the window's "own" part, in seconds of the recording
    duration: float = 0.0  # how much sound went into the voiceprint
    vector: np.ndarray | None = None


@dataclass
class Units:
    units: list[Unit] = field(default_factory=list)
    seconds: float = 0.0


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Unbroken stretches of True: [start, end) in frames."""
    if not mask.any():
        return []
    padded = np.concatenate(([False], mask, [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def _frame_to_sample(frame: int) -> int:
    return frame * HOP + FRAME_OFFSET


def _local_activity(session, padded: np.ndarray, starts: list[int], on_progress) -> np.ndarray:
    """For every window: frames × local speakers, True means speaking."""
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
    """Steps 1 and 2: the local speakers and their voiceprints."""
    # The order of the imports matters: sherpa-onnx brings its own copy of
    # onnxruntime.dll, and the "big" onnxruntime must be loaded first.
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
        # Frames after the end of the recording are silence that was added.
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
            # The voiceprint uses all speech of this person in the window, not only the middle:
            # the more sound, the more accurate it is.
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
    """Step 3: local speakers → real ones, and the finished timeline of who spoke when."""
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

    # Scraps without a voiceprint (interjections like "uh-huh") go to whoever spoke nearby.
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
