"""Отдельный процесс для разделения по говорящим.

Запускается обработчиком: python -m vtekst.diarize_proc <звук.f32> <число|0> <потоки>

Отдельный процесс нужен, чтобы разделение (на процессоре) шло одновременно с
распознаванием речи (на видеокарте) и не мешало ему.
"""

from __future__ import annotations

import sys
import traceback

from .i18n import load_language
from .procio import claim_stdout, make_emitter
from .runtime import prepare_libraries


def main() -> int:
    emit = make_emitter(claim_stdout())
    try:
        load_language()
        prepare_libraries()
        pcm_path, speakers, threads = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])

        import numpy as np

        from . import models
        from .diarize import diarize

        segmentation, embedding = models.ensure_diarization()
        audio = np.fromfile(pcm_path, dtype=np.float32)

        last = [-1.0]

        def progress(value: float) -> None:
            if value - last[0] >= 0.01:
                last[0] = value
                emit("progress", value=round(value, 3))

        turns = diarize(
            audio, segmentation, embedding, speakers or None, threads, progress
        )
        emit("done", turns=[[round(t.start, 3), round(t.end, 3), t.speaker] for t in turns])
        return 0
    except Exception as exc:
        traceback.print_exc()
        emit("error", message=str(exc) or exc.__class__.__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main())
