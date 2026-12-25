"""Starts the background worker and turns its events into signals for the window."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from PySide6.QtCore import QIODevice, QObject, QProcess, QProcessEnvironment, Signal

from .i18n import ENVIRONMENT, T, language
from .paths import PROJECT_DIR, downloads_dir, log_dir, tmp_dir
from .procio import die_with_us, python_executable

log = logging.getLogger(__name__)


class Runner(QObject):
    """The queue of jobs and the process that does them.

    The worker takes the jobs from the queue file itself, one after another. To cancel means
    to end the process: this works at once at any stage.
    """

    started = Signal(str)  # the worker took up a job
    progress = Signal(str, str, float, object, object)  # id, stage, share, downloaded, total
    segment = Signal(str, float, float, str)  # id, start, end, text
    finished = Signal(str, dict)  # id, result
    failed = Signal(str, str)  # id, message
    source = Signal(str, str, str)  # id, path to the downloaded sound, title
    idle = Signal()  # the queue is over or the work was stopped

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._jobs: list[dict] = []
        self._current: str | None = None
        self._process: QProcess | None = None
        self._buffer = b""
        self._stopping = False
        self._queue_file = tmp_dir() / f"queue-{os.getpid()}.json"

    # ------------------------------------------------------------------ #

    @property
    def running(self) -> bool:
        return self._process is not None

    @property
    def current(self) -> str | None:
        return self._current

    def enqueue(self, jobs: list[dict]) -> None:
        self._jobs.extend(jobs)
        self._write_queue()
        if self._process is None and self._jobs:
            self._start()

    def remove(self, job_id: str) -> None:
        """Removes a job; if it is being done right now, interrupts it."""
        self._jobs = [job for job in self._jobs if job["id"] != job_id]
        self._write_queue()
        if self._current == job_id and self._process is not None:
            self._current = None
            self._restart()

    def stop(self) -> None:
        """Stops everything: the current job and the queue."""
        self._jobs = []
        self._current = None
        self._write_queue()
        self._kill()
        self.idle.emit()

    def shutdown(self) -> None:
        self._jobs = []
        self._kill()
        self._queue_file.unlink(missing_ok=True)

    # ------------------------------------------------------------------ #

    def _write_queue(self) -> None:
        data = json.dumps({"jobs": self._jobs}, ensure_ascii=False)
        temporary = self._queue_file.with_suffix(".tmp")
        temporary.write_text(data, encoding="utf-8")
        # The worker may be reading the queue right now, and then Windows does not let us
        # replace the file. Reading takes milliseconds: wait and try again.
        for _ in range(40):
            try:
                os.replace(temporary, self._queue_file)
                return
            except PermissionError:
                time.sleep(0.025)
        try:
            self._queue_file.write_text(data, encoding="utf-8")
        except OSError as exc:
            log.warning("the queue file could not be updated: %s", exc)
        temporary.unlink(missing_ok=True)

    def _start(self) -> None:
        process = QProcess(self)
        process.setProgram(python_executable())
        process.setArguments(["-m", "vtekst.worker", "--queue", str(self._queue_file)])
        process.setWorkingDirectory(str(PROJECT_DIR))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONUTF8", "1")
        environment.insert(ENVIRONMENT, language())  # messages in the language of the window
        process.setProcessEnvironment(environment)
        process.setStandardErrorFile(
            str(log_dir() / "worker.log"), QIODevice.OpenModeFlag.Append
        )
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._ended)
        process.errorOccurred.connect(self._broken)
        self._process, self._buffer, self._stopping = process, b"", False
        process.start()
        if process.waitForStarted(5000):
            die_with_us(process.processId())

    def _kill(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        self._stopping = True
        process.readyReadStandardOutput.disconnect(self._read)
        process.finished.disconnect(self._ended)
        process.errorOccurred.disconnect(self._broken)
        process.kill()
        process.waitForFinished(3000)
        process.deleteLater()
        remove_audio_leftovers()

    def _restart(self) -> None:
        self._kill()
        if self._jobs:
            self._start()
        else:
            self.idle.emit()

    def _read(self) -> None:
        if self._process is None:
            return
        self._buffer += bytes(self._process.readAllStandardOutput())
        *lines, self._buffer = self._buffer.split(b"\n")
        for line in lines:
            try:
                event = json.loads(line.decode("utf-8"))
            except ValueError:
                continue
            self._handle(event)

    def _handle(self, event: dict) -> None:
        kind, job_id = event.get("ev"), event.get("id", "")
        if kind == "progress":
            if job_id != self._current:
                self._current = job_id
                self.started.emit(job_id)
            self.progress.emit(
                job_id, event.get("stage", ""), float(event.get("value", 0.0)),
                event.get("done"), event.get("total"),
            )
        elif kind == "segment":
            self.segment.emit(job_id, event["start"], event["end"], event["text"])
        elif kind == "source":
            self.source.emit(job_id, event["path"], event.get("title", ""))
        elif kind in ("done", "error"):
            self._jobs = [job for job in self._jobs if job["id"] != job_id]
            self._write_queue()
            self._current = None
            if kind == "done":
                self.finished.emit(job_id, event["result"])
            else:
                self.failed.emit(job_id, event.get("message", T("Ошибка", "Error")))

    def _ended(self, *_args) -> None:
        process, self._process = self._process, None
        if process is not None:
            process.deleteLater()
        if self._stopping:
            return
        remove_audio_leftovers()
        crashed, self._current = self._current, None
        if crashed is not None:
            # The worker died in the middle of a job (for example, it ran out of memory).
            self._jobs = [job for job in self._jobs if job["id"] != crashed]
            self._write_queue()
            self.failed.emit(
                crashed,
                T("Обработка прервалась неожиданно. Чаще всего не хватает памяти: "
                  "закройте тяжёлые программы или выберите качество «Быстро»",
                  "The conversion stopped unexpectedly. Most often there is not enough memory: "
                  "close heavy programs or choose the Fast quality"),
            )
        if self._jobs:
            self._start()  # jobs were added while the worker was ending
        else:
            self.idle.emit()

    def _broken(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._process = None
            failed, self._jobs = self._jobs, []
            for job in failed:
                self.failed.emit(job["id"], T(
                    "Не удалось запустить обработчик", "The background process could not be started"
                ))
            self.idle.emit()


def remove_audio_leftovers() -> None:
    """Deletes the sound that the worker could not clean up because it was stopped.
    A window has only one worker, so once it has stopped nobody needs this sound
    any more."""
    partial = [*downloads_dir().glob("*.part"), *downloads_dir().glob("*.ytdl")]
    for leftover in [*tmp_dir().glob("*.f32"), *partial]:
        try:
            leftover.unlink()
        except OSError:
            pass
