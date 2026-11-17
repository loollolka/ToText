"""Модели: где лежат и как скачиваются при первом использовании."""

from __future__ import annotations

import os
import tarfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .paths import models_dir

# done, total — в байтах; total == 0 значит «размер пока неизвестен».
Progress = Callable[[int, int], None]


def _present(path: Path, tries: int = 6) -> bool:
    """Есть ли файл. На этом компьютере проверка иногда на долю секунды
    ошибается (файл занят антивирусом или диском), а лишнее скачивание —
    это гигабайты, поэтому перед «нет» проверяем ещё несколько раз."""
    import time

    for attempt in range(tries):
        if path.is_file():
            return True
        try:  # второй способ: список файлов папки, а не сведения о самом файле
            if path.name in os.listdir(path.parent):
                return True
        except OSError:
            pass
        if attempt < tries - 1:
            time.sleep(0.25)
    return False


class DownloadError(RuntimeError):
    """Модель не удалось скачать (обычно нет интернета)."""


# --------------------------------------------------------------------------- #
# Распознавание речи (Whisper)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class WhisperSpec:
    quality: str
    name: str
    repo: str
    folder: str


WHISPER: dict[str, WhisperSpec] = {
    "accurate": WhisperSpec(
        "accurate", "large-v3", "Systran/faster-whisper-large-v3", "whisper-large-v3"
    ),
    "fast": WhisperSpec(
        "fast",
        "large-v3-turbo",
        "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        "whisper-large-v3-turbo",
    ),
}

_WHISPER_FILES = [
    "config.json",
    "preprocessor_config.json",
    "model.bin",
    "tokenizer.json",
    "vocabulary.*",
]


def _why_download(what: str, folder: Path) -> None:
    """Пишет в журнал, кто и почему решил качать модель — чтобы найти лишние скачивания."""
    import sys
    import traceback

    try:
        listing = {p.name: p.stat().st_size for p in folder.iterdir() if p.is_file()} if folder.is_dir() else None
    except OSError as exc:
        listing = f"не прочитать папку: {exc}"
    import time

    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} pid={os.getpid()} качаю {what}: {folder} ; файлы: {listing}"
    print(f"[models] {line}", file=sys.stderr)
    traceback.print_stack(file=sys.stderr)
    sys.stderr.flush()
    try:  # отдельный журнал: его не перекрывают другие сообщения
        from .paths import log_dir

        with open(log_dir() / "models.log", "a", encoding="utf-8") as out:
            out.write(line + "\n" + "".join(traceback.format_stack()) + "\n")
    except OSError:
        pass


def _big_model_file(folder: Path, min_size: int) -> bool:
    """Ищет большой model.bin тремя способами: проверки файлов на этом
    компьютере изредка ошибаются, а лишнее скачивание — это гигабайты."""
    import time

    for attempt in range(8):
        for check in (
            lambda: (folder / "model.bin").stat().st_size,
            lambda: os.path.getsize(os.path.join(str(folder), "model.bin")),
            lambda: next(e.stat().st_size for e in os.scandir(folder) if e.name == "model.bin"),
        ):
            try:
                if check() >= min_size:
                    return True
            except (OSError, StopIteration):
                pass
        if attempt < 7:
            time.sleep(0.25)
    return False


def _complete(folder: Path, min_size: int = 50_000_000) -> bool:
    """Модель на месте, даже если отметка .ok потерялась: большой model.bin."""
    if not _big_model_file(folder, min_size):
        return False
    try:
        if not (folder / ".ok").is_file():
            (folder / ".ok").write_text("ok", encoding="utf-8")
    except OSError:
        pass
    return True


def whisper_dir(quality: str) -> Path:
    return models_dir() / WHISPER[quality].folder


def whisper_ready(quality: str) -> bool:
    return _complete(whisper_dir(quality))


def ensure_whisper(quality: str, progress: Progress | None = None) -> Path:
    """Возвращает папку с моделью, при необходимости скачивая её."""
    folder = whisper_dir(quality)
    if whisper_ready(quality):
        return folder

    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")  # обычная загрузка: ускоритель xet у тебя зависал
    os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "60")
    import huggingface_hub

    _why_download(f"распознавание ({quality})", folder)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        huggingface_hub.snapshot_download(
            WHISPER[quality].repo,
            local_dir=str(folder),
            allow_patterns=_WHISPER_FILES,
            tqdm_class=_reporting_tqdm(progress),
        )
    except Exception as exc:  # сеть, диск, сервер
        raise DownloadError(_explain(exc)) from exc
    if not (folder / "model.bin").is_file():
        raise DownloadError("Модель скачалась не полностью")
    (folder / ".ok").write_text("ok", encoding="utf-8")
    return folder


# --------------------------------------------------------------------------- #
# Перевод (NLLB, Meta) — «Точно» и «Быстро»
# --------------------------------------------------------------------------- #

TRANSLATORS: dict[str, WhisperSpec] = {
    "accurate": WhisperSpec("accurate", "nllb-200-3.3B", "OpenNMT/nllb-200-3.3B-ct2-int8", "nllb-200-3.3b"),
    "fast": WhisperSpec("fast", "nllb-200-1.3B", "OpenNMT/nllb-200-distilled-1.3B-ct2-int8", "nllb-200-1.3b"),
}

_TRANSLATOR_FILES = [
    "config.json",
    "model.bin",
    "shared_vocabulary.json",
    "tokenizer.json",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "generation_config.json",
]


def translator_dir(quality: str) -> Path:
    return models_dir() / TRANSLATORS[quality].folder


def translator_ready(quality: str) -> bool:
    return _complete(translator_dir(quality))


def ensure_translator(quality: str, progress: Progress | None = None) -> Path:
    """Папка с моделью перевода; скачивает её при первом использовании."""
    folder = translator_dir(quality)
    if translator_ready(quality):
        return folder
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")  # обычная загрузка: ускоритель xet у тебя зависал
    os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "60")
    import huggingface_hub

    _why_download(f"перевод ({quality})", folder)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        huggingface_hub.snapshot_download(
            TRANSLATORS[quality].repo,
            local_dir=str(folder),
            allow_patterns=_TRANSLATOR_FILES,
            tqdm_class=_reporting_tqdm(progress),
        )
    except Exception as exc:
        raise DownloadError(_explain(exc)) from exc
    if not (folder / "model.bin").is_file() or not (folder / "tokenizer.json").is_file():
        raise DownloadError("Модель перевода скачалась не полностью")
    (folder / ".ok").write_text("ok", encoding="utf-8")
    return folder


class _Null:
    def write(self, _text: str) -> int:
        return 0

    def flush(self) -> None:
        pass


def _reporting_tqdm(progress: Progress | None):
    """Класс-индикатор для huggingface_hub, который вместо консоли зовёт progress."""
    from huggingface_hub.utils import tqdm as hf_tqdm

    class Reporter(hf_tqdm):
        def __init__(self, *args, **kwargs):
            # Нас интересует только счётчик байтов, записанных на диск.
            name = kwargs.get("name") or ""
            self._bytes_bar = (
                kwargs.get("unit") == "B" and name == "huggingface_hub.snapshot_download"
            )
            kwargs["disable"] = False  # иначе tqdm не ведёт счёт
            kwargs["file"] = _Null()
            super().__init__(*args, **kwargs)

        def display(self, *args, **kwargs):  # noqa: D401 - вместо вывода в консоль
            if progress is not None and getattr(self, "_bytes_bar", False):
                progress(int(self.n or 0), int(self.total or 0))
            return True

    return Reporter


# --------------------------------------------------------------------------- #
# Разделение по говорящим
# --------------------------------------------------------------------------- #

_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"

SEGMENTATION_ARCHIVE = "sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
SEGMENTATION_URL = f"{_RELEASES}/speaker-segmentation-models/{SEGMENTATION_ARCHIVE}"
SEGMENTATION_FILE = "pyannote-segmentation-3-0.onnx"

# Модель голосовых отпечатков. Из четырёх проверенных только она и ещё одна
# чисто различали голоса; у этой разрыв «свой/чужой» оказался самым широким.
# В названии тега релиза у авторов опечатка («recongition») — так и должно быть.
EMBEDDING_FILE = "nemo_en_titanet_large.onnx"
EMBEDDING_BASE_URL = f"{_RELEASES}/speaker-recongition-models"


def diarization_dir() -> Path:
    path = models_dir() / "diarization"
    path.mkdir(parents=True, exist_ok=True)
    return path


def diarization_ready() -> bool:
    folder = diarization_dir()
    return _present(folder / SEGMENTATION_FILE) and _present(folder / EMBEDDING_FILE)


def ensure_diarization(progress: Progress | None = None) -> tuple[Path, Path]:
    """Возвращает пути (модель сегментации, модель голосовых отпечатков)."""
    folder = diarization_dir()
    segmentation = folder / SEGMENTATION_FILE
    embedding = folder / EMBEDDING_FILE

    if not _present(segmentation):
        _why_download("сегментацию речи", folder)
        archive = folder / SEGMENTATION_ARCHIVE
        download(SEGMENTATION_URL, archive, progress)
        try:
            _extract_member(archive, "model.onnx", segmentation)
        finally:
            archive.unlink(missing_ok=True)
    if not _present(embedding):
        _why_download("голосовые отпечатки", folder)
        download(f"{EMBEDDING_BASE_URL}/{EMBEDDING_FILE}", embedding, progress)
    return segmentation, embedding


def download(url: str, dest: Path, progress: Progress | None = None) -> Path:
    """Скачивает файл целиком; недокачанный файл на месте назначения не остаётся."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as response, open(part, "wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = response.read(1 << 18)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, total)
        if total and done != total:
            raise DownloadError("Соединение оборвалось, файл скачан не полностью")
        os.replace(part, dest)
    except DownloadError:
        part.unlink(missing_ok=True)
        raise
    except Exception as exc:
        part.unlink(missing_ok=True)
        raise DownloadError(_explain(exc)) from exc
    return dest


def _extract_member(archive: Path, filename: str, dest: Path) -> None:
    with tarfile.open(archive, "r:bz2") as tar:
        for member in tar:
            if member.isfile() and Path(member.name).name == filename:
                source = tar.extractfile(member)
                if source is None:
                    break
                part = dest.with_name(dest.name + ".part")
                with source, open(part, "wb") as out:
                    while True:
                        chunk = source.read(1 << 20)
                        if not chunk:
                            break
                        out.write(chunk)
                os.replace(part, dest)
                return
    raise DownloadError(f"В архиве {archive.name} нет файла {filename}")


def _explain(exc: BaseException) -> str:
    text = str(exc) or exc.__class__.__name__
    network = (urllib.error.URLError, ConnectionError, TimeoutError, OSError)
    lowered = text.lower()
    if isinstance(exc, network) or "connect" in lowered or "resolve" in lowered:
        return (
            "Не удалось скачать модель: нет соединения с интернетом. "
            "Модель скачивается один раз, дальше программа работает без сети. "
            f"({text})"
        )
    return f"Не удалось скачать модель: {text}"
