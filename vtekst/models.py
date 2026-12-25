"""The models: where they are kept and how they are downloaded at the first use."""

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

# done and total are in bytes; total == 0 means "the size is not known yet".
Progress = Callable[[int, int], None]


def _present(path: Path, tries: int = 6) -> bool:
    """Is the file there? The check is sometimes wrong for a split second (an antivirus or the
    disk keeps the file busy), and a needless download means gigabytes, so before saying
    "no" it is repeated a few times."""
    import time

    for attempt in range(tries):
        if path.is_file():
            return True
        try:  # a second way: the list of files in the folder instead of the data of the file itself
            if path.name in os.listdir(path.parent):
                return True
        except OSError:
            pass
        if attempt < tries - 1:
            time.sleep(0.25)
    return False


class DownloadError(RuntimeError):
    """The model could not be downloaded (usually there is no internet)."""


def prepare_downloads() -> None:
    """Settings for huggingface_hub. It reads them when it is imported, so this has to be
    called at the very start of the process, before faster_whisper."""
    for name, value in {
        "HF_HOME": str(tmp_dir() / "huggingface"),  # everything of ours stays in the data folder of the program
        "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",  # the models are open, they do not need an account key
        "HF_HUB_DISABLE_XET": "1",  # a plain download: the xet accelerator sometimes hangs
        "HF_HUB_DOWNLOAD_TIMEOUT": "60",
    }.items():
        os.environ.setdefault(name, value)


# --------------------------------------------------------------------------- #
# Speech recognition (Whisper)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ModelSpec:
    quality: str
    name: str
    repo: str
    folder: str
    megabytes: int  # how much is downloaded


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
    """Writes to the log who decided to download a model and why, to find needless downloads."""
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
    try:  # a log of its own, so that other messages do not bury it
        from .paths import log_dir

        with open(log_dir() / "models.log", "a", encoding="utf-8") as out:
            out.write(line + "\n" + "".join(traceback.format_stack()) + "\n")
    except OSError:
        pass


def _big_model_file(folder: Path, min_size: int) -> bool:
    """Looks for the big model.bin in three ways: the checks of files are sometimes wrong,
    and a needless download means gigabytes."""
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
    """The model is in place even if the .ok mark got lost: the big model.bin with the
    vocabulary next to it (without that the recognition does not start)."""
    if not _big_model_file(folder, min_size) or not _present(folder / "tokenizer.json"):
        return False
    try:
        if not (folder / ".ok").is_file():
            (folder / ".ok").write_text("ok", encoding="utf-8")
    except OSError:
        pass
    return True


def _to_download(spec: ModelSpec) -> int:
    """How many MB will be downloaded at the first use; 0: the model is already there.
    A quick check for the hints in the window, without repeats."""
    return 0 if (models_dir() / spec.folder / "model.bin").is_file() else spec.megabytes


def _check_space(folder: Path, megabytes: int) -> None:
    """It is better to check the free disk space before the download than in the middle of it."""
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
    except Exception as exc:  # network, disk, server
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
    """Returns the folder with the model and downloads it if needed."""
    if whisper_ready(quality):
        return whisper_dir(quality)
    return _fetch_model(WHISPER[quality], _WHISPER_FILES, progress)


# --------------------------------------------------------------------------- #
# Translation (NLLB, Meta): "Accurate" and "Fast"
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
    """The folder with the translation model; downloads it at the first use."""
    if translator_ready(quality):
        return translator_dir(quality)
    return _fetch_model(TRANSLATORS[quality], _TRANSLATOR_FILES, progress)


class _Null:
    def write(self, _text: str) -> int:
        return 0

    def flush(self) -> None:
        pass


def _reporting_tqdm(progress: Progress | None):
    """A progress bar class for huggingface_hub that calls progress instead of using the console."""
    from huggingface_hub.utils import tqdm as hf_tqdm

    class Reporter(hf_tqdm):
        def __init__(self, *args, **kwargs):
            # Only the counter of bytes written to the disk matters here.
            name = kwargs.get("name") or ""
            self._bytes_bar = (
                kwargs.get("unit") == "B" and name == "huggingface_hub.snapshot_download"
            )
            kwargs["disable"] = False  # otherwise tqdm does not count
            kwargs["file"] = _Null()
            super().__init__(*args, **kwargs)

        def display(self, *args, **kwargs):  # noqa: D401 - instead of writing to the console
            if progress is not None and getattr(self, "_bytes_bar", False):
                progress(int(self.n or 0), int(self.total or 0))
            return True

    return Reporter


# --------------------------------------------------------------------------- #
# Telling the speakers apart
# --------------------------------------------------------------------------- #

_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"

SEGMENTATION_ARCHIVE = "sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
SEGMENTATION_URL = f"{_RELEASES}/speaker-segmentation-models/{SEGMENTATION_ARCHIVE}"
SEGMENTATION_FILE = "pyannote-segmentation-3-0.onnx"

# The model of voiceprints. Of the four that were tried, only this one and one more
# told the voices apart cleanly; this one had the widest gap between "same" and "other".
# The authors have a typo in the tag of the release ("recongition"): it must stay so.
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
    """Returns the paths (segmentation model, voiceprint model)."""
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
    """Downloads the whole file; an unfinished one is never left at the destination."""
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
