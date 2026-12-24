"""Модели: где лежат и как скачиваются при первом использовании."""

from __future__ import annotations

import errno
import os
import shutil
import tarfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .i18n import T, gigabytes
from .paths import models_dir, tmp_dir

# done, total — в байтах; total == 0 значит «размер пока неизвестен».
Progress = Callable[[int, int], None]


def _present(path: Path, tries: int = 6) -> bool:
    """Есть ли файл. Проверка иногда на долю секунды ошибается (файл занят
    антивирусом или диском), а лишнее скачивание — это гигабайты, поэтому
    перед «нет» проверяем ещё несколько раз."""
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


def prepare_downloads() -> None:
    """Настройки huggingface_hub. Он читает их при импорте, поэтому вызывать надо
    в самом начале процесса, до faster_whisper."""
    for name, value in {
        "HF_HOME": str(tmp_dir() / "huggingface"),  # всё своё — в папке данных программы
        "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",  # модели открытые, ключ аккаунта им не нужен
        "HF_HUB_DISABLE_XET": "1",  # обычная загрузка: ускоритель xet иногда зависает
        "HF_HUB_DOWNLOAD_TIMEOUT": "60",
    }.items():
        os.environ.setdefault(name, value)


# --------------------------------------------------------------------------- #
# Распознавание речи (Whisper)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ModelSpec:
    quality: str
    name: str
    repo: str
    folder: str
    megabytes: int  # сколько скачивается


WHISPER: dict[str, ModelSpec] = {
    "accurate": ModelSpec(
        "accurate", "large-v3", "Systran/faster-whisper-large-v3", "whisper-large-v3", 3091
    ),
    "fast": ModelSpec(
        "fast",
        "large-v3-turbo",
        "dropbox-dash/faster-whisper-large-v3-turbo",
        "whisper-large-v3-turbo",
        1622,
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
        listing = f"the folder cannot be read: {exc}"
    import time

    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} pid={os.getpid()} downloading {what}: {folder} ; files: {listing}"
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
    """Ищет большой model.bin тремя способами: проверки файлов изредка
    ошибаются, а лишнее скачивание — это гигабайты."""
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
    """Модель на месте, даже если отметка .ok потерялась: большой model.bin и
    рядом словарь (без него распознавание не запустится)."""
    if not _big_model_file(folder, min_size) or not _present(folder / "tokenizer.json"):
        return False
    try:
        if not (folder / ".ok").is_file():
            (folder / ".ok").write_text("ok", encoding="utf-8")
    except OSError:
        pass
    return True


def _to_download(spec: ModelSpec) -> int:
    """Сколько МБ скачается при первом использовании; 0 — модель уже есть.
    Быстрая проверка для подсказок в окне, без повторов."""
    return 0 if (models_dir() / spec.folder / "model.bin").is_file() else spec.megabytes


def _check_space(folder: Path, megabytes: int) -> None:
    """Место на диске лучше проверить до скачивания, а не посреди него."""
    partial = sum(p.stat().st_size for p in folder.rglob("*.incomplete"))
    free = shutil.disk_usage(folder).free / 1e6
    if free + partial / 1e6 < megabytes + 100:
        drive = folder.resolve().drive
        raise DownloadError(T(
            f"Не хватает места на диске ({drive}): модели нужно {gigabytes(megabytes)}, свободно {gigabytes(free)}",
            f"Not enough disk space ({drive}): the model needs {gigabytes(megabytes)}, {gigabytes(free)} is free",
        ))


def _fetch_model(spec: ModelSpec, files: list[str], progress: Progress | None) -> Path:
    prepare_downloads()
    import huggingface_hub

    folder = models_dir() / spec.folder
    _why_download(spec.name, folder)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        _check_space(folder, spec.megabytes)
        huggingface_hub.snapshot_download(
            spec.repo,
            local_dir=str(folder),
            allow_patterns=files,
            tqdm_class=_reporting_tqdm(progress),
        )
    except DownloadError:
        raise
    except Exception as exc:  # сеть, диск, сервер
        raise DownloadError(_explain(exc)) from exc
    if not (folder / "model.bin").is_file() or not (folder / "tokenizer.json").is_file():
        raise DownloadError(T("Модель скачалась не полностью", "The model was not downloaded completely"))
    (folder / ".ok").write_text("ok", encoding="utf-8")
    return folder


def whisper_dir(quality: str) -> Path:
    return models_dir() / WHISPER[quality].folder


def whisper_ready(quality: str) -> bool:
    return _complete(whisper_dir(quality))


def whisper_to_download(quality: str) -> int:
    return _to_download(WHISPER[quality])


def ensure_whisper(quality: str, progress: Progress | None = None) -> Path:
    """Возвращает папку с моделью, при необходимости скачивая её."""
    if whisper_ready(quality):
        return whisper_dir(quality)
    return _fetch_model(WHISPER[quality], _WHISPER_FILES, progress)


# --------------------------------------------------------------------------- #
# Перевод (NLLB, Meta) — «Точно» и «Быстро»
# --------------------------------------------------------------------------- #

TRANSLATORS: dict[str, ModelSpec] = {
    "accurate": ModelSpec("accurate", "nllb-200-3.3B", "OpenNMT/nllb-200-3.3B-ct2-int8", "nllb-200-3.3b", 3379),
    "fast": ModelSpec("fast", "nllb-200-1.3B", "OpenNMT/nllb-200-distilled-1.3B-ct2-int8", "nllb-200-1.3b", 1401),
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


def translator_to_download(quality: str) -> int:
    return _to_download(TRANSLATORS[quality])


def ensure_translator(quality: str, progress: Progress | None = None) -> Path:
    """Папка с моделью перевода; скачивает её при первом использовании."""
    if translator_ready(quality):
        return translator_dir(quality)
    return _fetch_model(TRANSLATORS[quality], _TRANSLATOR_FILES, progress)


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
        _why_download("speech segmentation", folder)
        archive = folder / SEGMENTATION_ARCHIVE
        download(SEGMENTATION_URL, archive, progress)
        try:
            _extract_member(archive, "model.onnx", segmentation)
        finally:
            archive.unlink(missing_ok=True)
    if not _present(embedding):
        _why_download("voice prints", folder)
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
            raise DownloadError(T(
                "Соединение оборвалось, файл скачан не полностью",
                "The connection was lost, the file is not complete",
            ))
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
    raise DownloadError(T(
        f"В архиве {archive.name} нет файла {filename}", f"The archive {archive.name} has no file {filename}"
    ))


def _explain(exc: BaseException) -> str:
    text = str(exc) or exc.__class__.__name__
    if getattr(exc, "errno", None) == errno.ENOSPC:
        return T("Не удалось скачать модель: кончилось место на диске",
                 "The model could not be downloaded: the disk is full")
    network = (urllib.error.URLError, ConnectionError, TimeoutError, OSError)
    lowered = text.lower()
    if isinstance(exc, network) or "connect" in lowered or "resolve" in lowered:
        return T(
            "Не удалось скачать модель: нет соединения с интернетом. "
            "Модель скачивается один раз, дальше программа работает без сети. "
            f"({text})",
            "The model could not be downloaded: there is no internet connection. "
            "The model is downloaded once, after that the program works offline. "
            f"({text})",
        )
    return T(f"Не удалось скачать модель: {text}", f"The model could not be downloaded: {text}")
