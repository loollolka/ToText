"""The background worker: takes jobs from the window and returns the finished text.

It is a separate process so that the window does not freeze and cancelling is simple and
reliable: the window just ends this process.

The jobs are in a queue file that the window keeps:
    python -m vtekst.worker --queue queue.json
    {"jobs": [{"id": "...", "path": "...", "options": {...}}, ...]}
The queue is read again after every file, so jobs can be added at any time. The events
go to the standard output as lines of JSON (see emit below).

It can be started by hand too: python -m vtekst.worker recording.mp3 --language uk
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

from . import models
from .documents import DocumentError, extract_text, kind_of, why_unsupported
from .i18n import T, load_language
from .merge import Turn, Word, combine
from .paths import PROJECT_DIR, downloads_dir, log_dir, tmp_dir
from .procio import CREATE_NO_WINDOW, claim_stdout, die_with_us, make_emitter, python_executable
from .runtime import prepare_libraries

DECODE_SHARE = 0.03  # the share of the progress bar that reading the sound takes


class _Reporter:
    """Sends the stage and the progress to the window, at most ten times a second."""

    def __init__(self, emit: Callable[..., None], job_id: str):
        self._emit, self._id = emit, job_id
        self._stage = ""
        self._value = 0.0
        self._sent_at = 0.0

    def stage(self, stage: str) -> None:
        if stage != self._stage:
            self._stage = stage
            self._emit("progress", id=self._id, stage=stage, value=round(self._value, 4))

    def value(self, value: float) -> None:
        value = max(self._value, min(1.0, value))  # the bar never goes back
        now = time.monotonic()
        if now - self._sent_at >= 0.1 or value >= 1.0:
            self._value, self._sent_at = value, now
            self._emit("progress", id=self._id, stage=self._stage, value=round(value, 4))

    def transfer(self, stage: str, done: int, total: int) -> None:
        """Download from a link: a bar of its own, the overall progress is not touched."""
        now = time.monotonic()
        if now - self._sent_at >= 0.2 or (total and done >= total):
            self._sent_at = now
            self._stage = stage
            share = done / total if total else 0.0
            self._emit(
                "progress", id=self._id, stage=stage, value=round(min(share, 1.0), 4),
                done=done, total=total,
            )

    def download(self, done: int, total: int) -> None:
        now = time.monotonic()
        if now - self._sent_at >= 0.2 or (total and done >= total):
            self._sent_at = now
            self._stage = "download"
            self._emit(
                "progress", id=self._id, stage="download", value=round(self._value, 4),
                done=done, total=total,
            )


class _Diarizer:
    """Telling the speakers apart in a separate process."""

    def __init__(self, pcm: Path, speakers: int | None):
        threads = max(2, (os.cpu_count() or 4) // 2 - 1)
        self._log = open(log_dir() / "diarize.log", "a", encoding="utf-8")
        self._proc = subprocess.Popen(
            [python_executable(), "-m", "vtekst.diarize_proc", str(pcm), str(speakers or 0), str(threads)],
            cwd=str(PROJECT_DIR),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=self._log,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
            encoding="utf-8",
        )
        die_with_us(self._proc.pid)
        self.progress = 0.0
        self.turns: list[Turn] | None = None
        self.error: str | None = None
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self) -> None:
        assert self._proc.stdout is not None
        for line in self._proc.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("ev") == "progress":
                self.progress = float(event["value"])
            elif event.get("ev") == "done":
                self.turns = [Turn(s, e, int(k)) for s, e, k in event["turns"]]
                self.progress = 1.0
            elif event.get("ev") == "error":
                self.error = event.get("message") or T("неизвестная ошибка", "unknown error")
        self._proc.wait()
        if self.turns is None and self.error is None:
            self.error = T(
                f"процесс завершился с кодом {self._proc.returncode}",
                f"the process ended with code {self._proc.returncode}",
            )

    def wait(self, on_tick: Callable[[float], None]) -> None:
        while self._thread.is_alive():
            on_tick(self.progress)
            self._thread.join(0.2)

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.kill()
        self._thread.join(2)
        self._log.close()


CONTEXT_FOR_VOICES = 180.0  # this much of the recording around the part helps to tell the voices apart
PAUSE_REACH = 15.0  # how far the edge of the part may be moved to reach a pause


def _no_speakers(reason: object) -> str:
    return T(
        f"Разделить по говорящим не получилось: {reason}",
        f"The speakers could not be separated: {reason}",
    )


def _slow_note(gpu_error: str) -> str:
    """Why the processor did the work although there is a graphics card."""
    if gpu_error:
        return T(
            "Видеокарта не подошла, поэтому распознавание шло на процессоре — "
            f"это намного медленнее ({gpu_error})",
            "The graphics card could not be used, so the processor did the work, "
            f"which is much slower ({gpu_error})",
        )
    return T(
        "Видеокарта была занята, поэтому распознавание шло на процессоре — "
        "это намного медленнее. Закройте игры и тяжёлые программы",
        "The graphics card was busy, so the processor did the work, "
        "which is much slower. Close games and heavy programs",
    )


def _snap_to_pauses(context, context_start: float, a: float, b: float) -> tuple[float, float]:
    """Moves the edges of the recognition to the nearest pauses.

    If the cut is in the middle of a word, the recognition goes astray and writes the whole
    part without full stops and capital letters. Extra words beyond the edges are dropped
    later.
    """
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    from .audio import SAMPLE_RATE

    low, high = a, b
    for span in get_speech_timestamps(context, VadOptions(min_silence_duration_ms=300)):
        s = context_start + span["start"] / SAMPLE_RATE
        e = context_start + span["end"] / SAMPLE_RATE
        if s < a < e:
            low = s if a - s <= PAUSE_REACH else a - PAUSE_REACH
        if s < b < e:
            high = e if e - b <= PAUSE_REACH else b + PAUSE_REACH
    context_end = context_start + len(context) / SAMPLE_RATE
    return max(context_start, low), min(context_end, high)


def _media(job: dict, emit: Callable[..., None], recognizer) -> dict[str, Any]:
    from .audio import SAMPLE_RATE, NoAudioError, decode_audio, media_duration

    job_id, path = job["id"], job["path"]
    options = job.get("options") or {}
    language = options.get("language") or "auto"
    quality = options.get("quality") or "accurate"
    speakers = options.get("speakers", "auto")
    separate = speakers != "off" and not (isinstance(speakers, int) and speakers < 2)

    report = _Reporter(emit, job_id)
    report.stage("decode")
    progress = lambda part: report.value(DECODE_SHARE * part)  # noqa: E731

    # Part of a recording. The times in the text count from the beginning of the file, not
    # of the part.
    start, end = options.get("start"), options.get("end")
    ranged = start is not None or end is not None
    if ranged:
        total = media_duration(path)
        a = max(0.0, float(start or 0.0))
        b = float(end) if end is not None else (total or a + 24 * 3600)
        if total:
            b = min(b, total)
        if b - a < 0.3:
            raise NoAudioError(T(
                "Отрезок слишком короткий — проверьте начало и конец",
                "The part is too short: check the start and the end",
            ))
        pad = max(10.0, (CONTEXT_FOR_VOICES - (b - a)) / 2)
        context_start = max(0.0, a - pad)
        context = decode_audio(path, progress, context_start, (min(total, b + pad) if total else b + pad))
        asr_start, asr_end = _snap_to_pauses(context, context_start, a, b)
        first = int(round((asr_start - context_start) * SAMPLE_RATE))
        audio = context[first : int(round((asr_end - context_start) * SAMPLE_RATE))]
        duration = b - a
    else:
        context = audio = decode_audio(path, progress)
        context_start = asr_start = 0.0
        a, b = 0.0, None
        duration = len(audio) / SAMPLE_RATE
    if len(audio) / SAMPLE_RATE < 0.3:
        raise NoAudioError(T("Запись слишком короткая", "The recording is too short"))

    notes: list[str] = []
    diarizer: _Diarizer | None = None
    pcm: Path | None = None
    turns: list[Turn] = []
    try:
        if separate:
            try:
                if not models.diarization_ready():
                    models.ensure_diarization(report.download)
                pcm = tmp_dir() / f"{job_id}.f32"
                context.tofile(pcm)  # the voices are told apart by the recording around the part
                diarizer = _Diarizer(pcm, speakers if isinstance(speakers, int) else None)
            except (models.DownloadError, OSError) as exc:
                notes.append(_no_speakers(exc))

        if not models.whisper_ready(quality):
            models.ensure_whisper(quality, report.download)
        report.stage("load")
        _release_translator()  # video memory for the recognition
        device = recognizer.load(quality)
        if device == "cpu" and recognizer.gpu_present:
            notes.append(_slow_note(recognizer.gpu_error))

        def overall(part: float) -> float:
            return DECODE_SHARE + (1 - DECODE_SHARE) * part

        report.stage("recognize")
        words, detected, confidence = recognizer.transcribe(
            audio,
            None if language == "auto" else language,
            on_segment=lambda s, e, t: emit(
                "segment", id=job_id, start=round(s + asr_start, 2), end=round(e + asr_start, 2), text=t
            ),
            on_progress=lambda part: report.value(
                overall(min(part, diarizer.progress) if diarizer else part)
            ),
        )
        if diarizer is not None:
            report.stage("speakers")
            diarizer.wait(lambda part: report.value(overall(part)))
            if diarizer.error:
                notes.append(_no_speakers(diarizer.error))
            else:
                turns = diarizer.turns or []
    finally:
        if diarizer is not None:
            diarizer.close()
        if pcm is not None:
            pcm.unlink(missing_ok=True)

    if ranged:
        words = [
            Word(w.start + asr_start, w.end + asr_start, w.text)
            for w in words
            if a <= asr_start + (w.start + w.end) / 2 <= b  # only the words from the part
        ]
        turns = [Turn(t.start + context_start, t.end + context_start, t.speaker) for t in turns]
    transcript = combine(words, turns)
    if not transcript.utterances:
        notes = [
            T("Речь в выбранном отрезке не найдена", "No speech was found in this part") if ranged
            else T("Речь в записи не найдена", "No speech was found in the recording")
        ]
    return {
        "kind": "media",
        "duration": round(duration, 2),
        "range": [round(a, 2), round(a + duration, 2)] if ranged else None,
        "language": detected,
        "language_confidence": round(confidence, 3),
        "speakers": transcript.speakers,
        "device": device,
        "words": [[round(w.start, 3), round(w.end, 3), w.text] for w in transcript.words],
        "utterances": [asdict(u) for u in transcript.utterances],
        "cues": [asdict(c) for c in transcript.cues],
        "note": ". ".join(notes) or None,
    }


def _document(job: dict, emit: Callable[..., None]) -> dict[str, Any]:
    emit("progress", id=job["id"], stage="extract", value=0.0)
    text, note = extract_text(job["path"])
    return {"kind": "document", "text": text, "note": note}


def _explain(exc: BaseException) -> str:
    """An explanation of an error that the user can understand."""
    from .audio import NoAudioError

    text = str(exc) or exc.__class__.__name__
    from .fetch import LinkError

    if isinstance(exc, (NoAudioError, DocumentError, models.DownloadError, LinkError)):
        return text
    if isinstance(exc, FileNotFoundError):
        return T(
            "Файл не найден — возможно, его переместили или удалили",
            "The file was not found: it may have been moved or deleted",
        )
    if isinstance(exc, PermissionError):
        return T(
            "Нет доступа к файлу — возможно, он открыт в другой программе",
            "No access to the file: it may be open in another program",
        )
    if isinstance(exc, MemoryError) or "out of memory" in text.lower():
        return T(
            "Не хватило памяти. Закройте игры и другие тяжёлые программы "
            "или выберите качество «Быстро»",
            "Not enough memory. Close games and other heavy programs "
            "or choose the Fast quality",
        )
    return T(f"Не получилось обработать файл: {text}", f"The file could not be converted: {text}")


# The translation model stays loaded between jobs until the recognition needs
# the video memory.
_translator: tuple[str, Any] | None = None
_TRANSLATOR_VRAM = {"accurate": 4700, "fast": 2500}


def _release_translator() -> None:
    global _translator
    if _translator is not None:
        _translator = None
        import gc

        gc.collect()


def _get_translator(quality: str, report: "_Reporter", recognizer):
    global _translator
    if _translator is not None and _translator[0] == quality:
        return _translator[1]
    _release_translator()
    recognizer.unload()  # video memory for the translation
    if not models.translator_ready(quality):
        models.ensure_translator(quality, report.download)
    report.stage("load")
    from .engine import free_vram_mb, gpu_ready
    from .translate import Translator

    gpu = gpu_ready()
    free = free_vram_mb() if gpu else None
    attempts = []
    if gpu and (free is None or free >= _TRANSLATOR_VRAM[quality]):
        attempts.append(("cuda", "int8_float16"))
    attempts.append(("cpu", "int8"))
    last_error: Exception | None = None
    for device, compute_type in attempts:
        try:
            translator = Translator(
                models.translator_dir(quality), device, compute_type,
                threads=max(2, (os.cpu_count() or 4) // 2),
            )
        except Exception as exc:  # no CUDA libraries, not enough memory
            last_error = exc
            continue
        translator.gpu_present = gpu
        _translator = (quality, translator)
        return translator
    raise RuntimeError(T(
        f"Не удалось загрузить модель перевода: {last_error}",
        f"The translation model could not be loaded: {last_error}",
    ))


def _translate(job: dict, emit: Callable[..., None], recognizer) -> dict[str, Any]:
    from .translate import translate_texts

    report = _Reporter(emit, job["id"])
    translator = _get_translator(job.get("quality") or "accurate", report, recognizer)
    report.stage("translate")
    texts = translate_texts(
        translator, job["texts"], job["target"], job.get("hint"), on_progress=report.value
    )
    note = None
    if translator.device == "cpu" and getattr(translator, "gpu_present", False):
        note = T(
            "Видеокарта была занята, поэтому перевод шёл на процессоре — это медленнее",
            "The graphics card was busy, so the processor did the translation, which is slower",
        )
    return {"kind": "translation", "target": job["target"], "texts": texts, "note": note}


def _fetch(job: dict, emit: Callable[..., None]) -> dict:
    """Downloads the sound from a link and returns the job with the path to the file in it."""
    from .fetch import cached, download, remember

    job_id = job["id"]
    report = _Reporter(emit, job_id)
    fetched = cached(job["url"], downloads_dir())
    if fetched is None:
        report.transfer("fetch", 0, 0)
        fetched = download(
            job["url"], downloads_dir(), job_id,
            lambda done, total: report.transfer("fetch", done, total),
        )
        remember(job["url"], fetched)
    emit("source", id=job_id, path=str(fetched.path), title=fetched.title)
    return {**job, "path": str(fetched.path), "title": fetched.title}


def run_job(job: dict, emit: Callable[..., None], recognizer) -> None:
    job_id = job.get("id", "")
    try:
        if job.get("kind") == "translate":
            emit("done", id=job_id, result=_translate(job, emit, recognizer))
            return
        if job.get("url") and not (job.get("path") and Path(job["path"]).is_file()):
            job = _fetch(job, emit)
        path = Path(job["path"])
        if not path.is_file():
            raise FileNotFoundError(str(path))
        # A download from a link is always sound, whatever extension the site gave it.
        kind = "audio" if job.get("url") else kind_of(path)
        if kind is None:
            raise DocumentError(why_unsupported(path))
        result = _document(job, emit) if kind == "document" else _media(job, emit, recognizer)
        if job.get("url"):
            result["title"] = job.get("title", "")
        emit("done", id=job_id, result=result)
    except Exception as exc:
        traceback.print_exc()
        emit("error", id=job_id, message=_explain(exc), detail=traceback.format_exc())


def _read_queue(queue_file: str) -> list[dict]:
    """The window may be rewriting the file at this very moment, so try several times."""
    for _ in range(10):
        try:
            return json.loads(Path(queue_file).read_text(encoding="utf-8")).get("jobs", [])
        except (OSError, ValueError):
            time.sleep(0.05)
    return []


def _prepare() -> None:
    """Before the big libraries are loaded for the first time: they read this when imported."""
    load_language()
    prepare_libraries()
    models.prepare_downloads()


def serve(queue_file: str) -> int:
    """The mode for the window: jobs from the queue file, events to the standard output."""
    emit = make_emitter(claim_stdout())
    _prepare()

    from .engine import Recognizer

    recognizer = Recognizer()
    finished: set[str] = set()
    emit("ready")
    while True:
        jobs = _read_queue(queue_file)
        job = next((j for j in jobs if j.get("id") not in finished), None)
        if job is None:
            emit("idle")
            return 0
        finished.add(job.get("id"))
        run_job(job, emit, recognizer)


def cli(argv: list[str]) -> int:
    """A manual start from a console: prints the progress and the final text."""
    from .formats import render_srt, render_text
    from .merge import Cue, Utterance

    _prepare()
    parser = argparse.ArgumentParser(prog="vtekst", description=T("Файл → текст", "File → text"))
    parser.add_argument("file")
    parser.add_argument("--language", default="auto", help="auto, en, uk, ru…")
    parser.add_argument("--quality", default="accurate", choices=["accurate", "fast"])
    parser.add_argument("--speakers", default="auto", help=T("auto, off или число", "auto, off or a number"))
    parser.add_argument("--no-timestamps", action="store_true")
    parser.add_argument("--start", help=T("начало отрезка, например 5:30", "start of the part, for example 5:30"))
    parser.add_argument("--end", help=T("конец отрезка, например 12:00", "end of the part, for example 12:00"))
    parser.add_argument("--out", help=T("куда сохранить .txt (и .srt рядом)", "where to save the .txt (and the .srt next to it)"))
    parser.add_argument("--json", help=T("куда сохранить полный результат", "where to save the full result"))
    args = parser.parse_args(argv)

    speakers: Any = args.speakers
    if speakers not in ("auto", "off"):
        speakers = int(speakers)
    outcome: dict[str, Any] = {}

    def emit(event: str, **fields: Any) -> None:
        if event == "progress":
            extra = ""
            if fields.get("total"):
                extra = f" {fields['done'] / 1e6:.0f}/{fields['total'] / 1e6:.0f} " + T("МБ", "MB")
            print(f"\r{fields['stage']:10s} {fields['value'] * 100:5.1f}%{extra}   ", end="", file=sys.stderr)
        elif event in ("done", "error"):
            print(file=sys.stderr)
            outcome.update(fields, ev=event)

    from .engine import Recognizer

    started = time.time()
    from .fetch import is_link

    job = {
        "id": "cli",
        "options": {"language": args.language, "quality": args.quality, "speakers": speakers},
    }
    from .audio import parse_clock

    for key in ("start", "end"):
        value = getattr(args, key)
        if value is not None:
            job["options"][key] = parse_clock(value)
    job["url" if is_link(args.file) else "path"] = args.file
    run_job(job, emit, Recognizer())
    if outcome.get("ev") != "done":
        print(outcome.get("message", T("Ошибка", "Error")), file=sys.stderr)
        return 1
    result = outcome["result"]
    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    if result["kind"] == "document":
        text = result["text"]
    else:
        utterances = [Utterance(**u) for u in result["utterances"]]
        text = render_text(utterances, None, not args.no_timestamps, result["duration"])
        took = time.time() - started
        print(
            T(
                f"язык: {result['language']}, говорящих: {result['speakers']}, "
                f"запись {result['duration']:.0f} с, обработка {took:.0f} с, "
                f"устройство: {result['device']}",
                f"language: {result['language']}, speakers: {result['speakers']}, "
                f"recording {result['duration']:.0f} s, work {took:.0f} s, "
                f"device: {result['device']}",
            ),
            file=sys.stderr,
        )
        if args.out:
            cues = [Cue(**c) for c in result["cues"]]
            Path(args.out).with_suffix(".srt").write_text(render_srt(cues), encoding="utf-8")
    if result.get("note"):
        print(T("примечание:", "note:"), result["note"], file=sys.stderr)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--queue":
        sys.exit(serve(sys.argv[2]))
    sys.exit(cli(sys.argv[1:]))
