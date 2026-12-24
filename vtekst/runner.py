"""Запускает фоновый обработчик и переводит его события в сигналы для окна."""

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
    """Очередь заданий и процесс, который их выполняет.

    Обработчик сам берёт задания из файла очереди по порядку. Отмена — это
    завершение процесса: так она срабатывает мгновенно на любом этапе.
    """

    started = Signal(str)  # обработчик взялся за задание
    progress = Signal(str, str, float, object, object)  # id, этап, доля, скачано, всего
    segment = Signal(str, float, float, str)  # id, начало, конец, текст
    finished = Signal(str, dict)  # id, результат
    failed = Signal(str, str)  # id, сообщение
    source = Signal(str, str, str)  # id, путь к скачанному звуку, название
    idle = Signal()  # очередь закончилась или обработку остановили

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
        """Убирает задание; если оно выполняется прямо сейчас — прерывает его."""
        self._jobs = [job for job in self._jobs if job["id"] != job_id]
        self._write_queue()
        if self._current == job_id and self._process is not None:
            self._current = None
            self._restart()

    def stop(self) -> None:
        """Останавливает всё: и текущее задание, и очередь."""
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
        # Обработчик может читать очередь именно сейчас, и тогда Windows не даёт
        # подменить файл. Чтение занимает миллисекунды — ждём и пробуем снова.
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
        environment.insert(ENVIRONMENT, language())  # сообщения — на языке окна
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
            # Обработчик умер посреди задания (например, не хватило памяти).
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
            self._start()  # задания добавили, пока обработчик завершался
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
    """Удаляет звук, который обработчик не успел убрать за собой, потому что его
    остановили. Обработчик у окна один, так что после его остановки этот звук
    уже никому не нужен."""
    partial = [*downloads_dir().glob("*.part"), *downloads_dir().glob("*.ytdl")]
    for leftover in [*tmp_dir().glob("*.f32"), *partial]:
        try:
            leftover.unlink()
        except OSError:
            pass
