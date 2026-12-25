"""Downloads the sound from a link: YouTube and hundreds of other sites (through yt-dlp).

Only the sound track is downloaded: it is faster and takes less space. The video is not
needed for a transcript, and the player under the text plays this same sound.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from .i18n import T
from .paths import tmp_dir

Progress = Callable[[int, int], None]  # bytes downloaded, bytes in all (0: unknown)


def update_hint() -> str:
    return T(
        "Если ссылка открывается в браузере, обновите загрузчик: меню «⋯» → «Обновить загрузчик видео»",
        "If the link opens in the browser, update the downloader: menu ⋯ → Update the video downloader",
    )


class LinkError(RuntimeError):
    """The link could not be downloaded; the message is shown to the user."""


@dataclass
class Fetched:
    path: Path
    title: str
    duration: float | None


_LINK = re.compile(r"^https?://[^\s/?#]+\.[^\s/?#]+\S*$", re.IGNORECASE)


def is_link(text: str) -> bool:
    """Does this look like a link to a web page?"""
    return bool(_LINK.match(text.strip()))


def find_links(text: str) -> list[str]:
    """All links from a pasted text: one per line or separated by spaces."""
    return [part for part in text.split() if is_link(part)]


def host_of(url: str) -> str:
    """youtube.com, for the caption of the source."""
    host = urlparse(url).netloc.lower()
    for prefix in ("www.", "m.", "music."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    return "youtube.com" if host == "youtu.be" else host


def short_link(url: str) -> str:
    """A short caption of a link while the title of the video is not known yet."""
    parsed = urlparse(url)
    tail = parsed.path.rstrip("/")
    if parsed.query:
        tail += "?" + parsed.query
    return host_of(url) + tail


def safe_filename(title: str, limit: int = 120) -> str:
    """The title of a video, fit for a file name in Windows."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title)
    name = " ".join(name.split()).strip(" .")
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))}
    if name.upper() in reserved:
        name = f"_{name}"
    return name[:limit].rstrip(" .") or T("Расшифровка", "Transcript")


def explain(message: str) -> str:
    """An understandable explanation of a downloader error."""
    text = message.replace("ERROR: ", "").strip()
    lowered = text.lower()
    rules = [
        (("unsupported url",),
         T("Эта ссылка не поддерживается. Нужна ссылка на страницу с видео или аудио",
           "This link is not supported. It should lead to a page with a video or audio")),
        (("private video",),
         T("Видео закрытое — его может смотреть только владелец",
           "The video is private: only its owner can watch it")),
        (("confirm your age", "age-restricted", "inappropriate for some users"),
         T("У видео ограничение по возрасту — без входа в аккаунт его не скачать",
           "The video has an age limit: it cannot be downloaded without signing in")),
        (("not a bot",),
         T("YouTube просит подтвердить, что вы не робот. Попробуйте позже",
           "YouTube asks to confirm that you are not a robot. Try again later")),
        (("members-only", "join this channel", "members only"),
         T("Видео только для спонсоров канала", "The video is only for members of the channel")),
        (("video unavailable", "this video is unavailable", "has been removed", "not available in your country",
          "no longer available"),
         T("Видео недоступно: его удалили или закрыли для вашей страны",
           "The video is not available: it was removed or is closed for your country")),
        (("premieres in", "this live event will begin", "is_upcoming"),
         T("Эфир ещё не начался", "The broadcast has not started yet")),
        (("getaddrinfo", "failed to resolve", "name or service not known", "timed out", "connection",
          "network is unreachable", "unable to download webpage"),
         T("Не удалось скачать: нет соединения с интернетом или сайт не отвечает",
           "The download failed: there is no internet connection or the site does not answer")),
    ]
    for needles, explanation in rules:
        if any(needle in lowered for needle in needles):
            return explanation
    short = re.sub(r"^\[[^\]]+\]\s*[^:]{0,40}:\s*", "", text).strip()
    if len(short) > 160:
        short = short[:157] + "…"
    return T("Не удалось скачать", "The download failed") + f": {short}. {update_hint()}"


class _Quiet:
    """The downloader writes its warnings to the log and not to the window."""

    def debug(self, message: str) -> None:
        pass

    def info(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        print(f"yt-dlp: {message}", file=sys.stderr)

    def error(self, message: str) -> None:
        print(f"yt-dlp: {message}", file=sys.stderr)


def _deno_path() -> str | None:
    """A JavaScript engine: without it YouTube does not offer all formats."""
    try:
        from deno import find_deno_bin

        return find_deno_bin()
    except Exception:
        return None


def download(url: str, folder: Path, name: str, on_progress: Progress | None = None) -> Fetched:
    """Downloads the sound from a link to folder/name.<extension>."""
    import yt_dlp
    from yt_dlp.utils import DownloadError

    def hook(state: dict) -> None:
        if on_progress is None:
            return
        if state.get("status") == "downloading":
            total = state.get("total_bytes") or state.get("total_bytes_estimate") or 0
            on_progress(int(state.get("downloaded_bytes") or 0), int(total))
        elif state.get("status") == "finished":
            size = int(state.get("total_bytes") or state.get("downloaded_bytes") or 0)
            on_progress(size, size)

    folder.mkdir(parents=True, exist_ok=True)
    params = {
        "format": "bestaudio/best",  # sound only; if there is no separate one, the whole file
        "outtmpl": str(folder / f"{name}.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "logger": _Quiet(),
        "progress_hooks": [hook],
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 30,
        "cachedir": str(tmp_dir() / "yt-dlp"),  # everything of ours stays in the data folder of the program
    }
    deno = _deno_path()
    if deno:
        os.environ.setdefault("DENO_DIR", str(tmp_dir() / "deno"))
        params["js_runtimes"] = {"deno": {"path": deno}}

    try:
        with yt_dlp.YoutubeDL(params) as ydl:
            found = ydl.extract_info(url, download=False, process=False)
            if found.get("_type") in ("playlist", "multi_video"):
                raise LinkError(T(
                    "Это ссылка на плейлист или канал. Вставьте ссылку на одно видео",
                    "This is a link to a playlist or a channel. Paste a link to one video",
                ))
            if found.get("is_live") or found.get("live_status") == "is_live":
                raise LinkError(T(
                    "Прямые трансляции не поддерживаются — дождитесь, пока эфир закончится",
                    "Live broadcasts are not supported: wait until it ends",
                ))
            info = ydl.process_ie_result(found, download=True)
    except LinkError:
        raise
    except DownloadError as exc:
        raise LinkError(explain(str(exc))) from exc
    except Exception as exc:  # a failure of the downloader itself or of the network
        raise LinkError(explain(f"{exc.__class__.__name__}: {exc}")) from exc

    downloads = info.get("requested_downloads") or []
    path = Path(downloads[0]["filepath"]) if downloads and downloads[0].get("filepath") else None
    if path is None or not path.is_file():
        matches = sorted(folder.glob(f"{name}.*"))
        path = next((p for p in matches if p.suffix not in (".part", ".ytdl")), None)
    if path is None or not path.is_file():
        raise LinkError(T("Видео не скачалось — попробуйте ещё раз", "The video was not downloaded: try again"))
    title = (info.get("title") or "").strip() or short_link(url)
    duration = info.get("duration")
    return Fetched(path, title, float(duration) if duration else None)


# --------------------------------------------------------------------------- #
# Already downloaded: the same link is not downloaded again (files are kept for 3 days)
# --------------------------------------------------------------------------- #

KEEP_DAYS = 3


def _index_file(folder: Path) -> Path:
    return folder / "index.json"


def _read_index(folder: Path) -> dict:
    import json

    try:
        return json.loads(_index_file(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cached(url: str, folder: Path) -> Fetched | None:
    entry = _read_index(folder).get(url)
    if not entry:
        return None
    path = folder / entry.get("file", "")
    if not entry.get("file") or not path.is_file():
        return None
    return Fetched(path, entry.get("title") or short_link(url), entry.get("duration"))


def remember(url: str, fetched: Fetched) -> None:
    import json
    import time

    folder = fetched.path.parent
    index = _read_index(folder)
    index[url] = {
        "file": fetched.path.name, "title": fetched.title,
        "duration": fetched.duration, "time": time.time(),
    }
    try:
        _index_file(folder).write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def prune(folder: Path) -> None:
    """Removes unfinished downloads and whatever was downloaded more than KEEP_DAYS days ago."""
    import time

    limit = time.time() - KEEP_DAYS * 86400
    for path in folder.glob("*"):
        if path.name == "index.json":
            continue
        try:
            if path.suffix in (".part", ".ytdl") or path.stat().st_mtime < limit:
                path.unlink()
        except OSError:
            pass
