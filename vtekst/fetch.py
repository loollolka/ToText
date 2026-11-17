"""Скачивание звука по ссылке: YouTube и сотни других сайтов (через yt-dlp).

Качается только звуковая дорожка — это быстрее и меньше места. Видео для
расшифровки не нужно, а проигрыватель под текстом играет этот же звук.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

Progress = Callable[[int, int], None]  # скачано байт, всего байт (0 — неизвестно)

UPDATE_HINT = "Если ссылка открывается в браузере, обновите загрузчик: меню «⋯» → «Обновить загрузчик видео»"


class LinkError(RuntimeError):
    """Ссылку не получилось скачать; сообщение показывается пользователю."""


@dataclass
class Fetched:
    path: Path
    title: str
    duration: float | None


_LINK = re.compile(r"^https?://[^\s/?#]+\.[^\s/?#]+\S*$", re.IGNORECASE)


def is_link(text: str) -> bool:
    """Похоже ли это на ссылку на страницу в интернете."""
    return bool(_LINK.match(text.strip()))


def find_links(text: str) -> list[str]:
    """Все ссылки из вставленного текста — по одной на строку или через пробел."""
    return [part for part in text.split() if is_link(part)]


def host_of(url: str) -> str:
    """youtube.com — для подписи источника."""
    host = urlparse(url).netloc.lower()
    for prefix in ("www.", "m.", "music."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    return "youtube.com" if host == "youtu.be" else host


def short_link(url: str) -> str:
    """Короткая подпись ссылки, пока название видео ещё неизвестно."""
    parsed = urlparse(url)
    tail = parsed.path.rstrip("/")
    if parsed.query:
        tail += "?" + parsed.query
    return host_of(url) + tail


def safe_filename(title: str, limit: int = 120) -> str:
    """Название видео, пригодное для имени файла в Windows."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title)
    name = " ".join(name.split()).strip(" .")
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))}
    if name.upper() in reserved:
        name = f"_{name}"
    return name[:limit].rstrip(" .") or "Расшифровка"


def explain(message: str) -> str:
    """Понятное объяснение ошибки загрузчика."""
    text = message.replace("ERROR: ", "").strip()
    lowered = text.lower()
    rules = [
        (("unsupported url",), "Эта ссылка не поддерживается. Нужна ссылка на страницу с видео или аудио"),
        (("private video",), "Видео закрытое — его может смотреть только владелец"),
        (("confirm your age", "age-restricted", "inappropriate for some users"),
         "У видео ограничение по возрасту — без входа в аккаунт его не скачать"),
        (("not a bot",), "YouTube просит подтвердить, что вы не робот. Попробуйте позже"),
        (("members-only", "join this channel", "members only"), "Видео только для спонсоров канала"),
        (("video unavailable", "this video is unavailable", "has been removed", "not available in your country",
          "no longer available"),
         "Видео недоступно: его удалили или закрыли для вашей страны"),
        (("premieres in", "this live event will begin", "is_upcoming"), "Эфир ещё не начался"),
        (("getaddrinfo", "failed to resolve", "name or service not known", "timed out", "connection",
          "network is unreachable", "unable to download webpage"),
         "Не удалось скачать: нет соединения с интернетом или сайт не отвечает"),
    ]
    for needles, explanation in rules:
        if any(needle in lowered for needle in needles):
            return explanation
    short = re.sub(r"^\[[^\]]+\]\s*[^:]{0,40}:\s*", "", text).strip()
    if len(short) > 160:
        short = short[:157] + "…"
    return f"Не удалось скачать: {short}. {UPDATE_HINT}"


class _Quiet:
    """Загрузчик пишет предупреждения в журнал работы, а не в окно."""

    def debug(self, message: str) -> None:
        pass

    def info(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        print(f"yt-dlp: {message}", file=sys.stderr)

    def error(self, message: str) -> None:
        print(f"yt-dlp: {message}", file=sys.stderr)


def _deno_path() -> str | None:
    """Движок JavaScript: без него YouTube отдаёт не все форматы."""
    try:
        from deno import find_deno_bin

        return find_deno_bin()
    except Exception:
        return None


def download(url: str, folder: Path, name: str, on_progress: Progress | None = None) -> Fetched:
    """Скачивает звук по ссылке в folder/name.<расширение>."""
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
        "format": "bestaudio/best",  # только звук; если отдельного нет — файл целиком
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
    }
    deno = _deno_path()
    if deno:
        params["js_runtimes"] = {"deno": {"path": deno}}

    try:
        with yt_dlp.YoutubeDL(params) as ydl:
            found = ydl.extract_info(url, download=False, process=False)
            if found.get("_type") in ("playlist", "multi_video"):
                raise LinkError("Это ссылка на плейлист или канал. Вставьте ссылку на одно видео")
            if found.get("is_live") or found.get("live_status") == "is_live":
                raise LinkError("Прямые трансляции не поддерживаются — дождитесь, пока эфир закончится")
            info = ydl.process_ie_result(found, download=True)
    except LinkError:
        raise
    except DownloadError as exc:
        raise LinkError(explain(str(exc))) from exc
    except Exception as exc:  # сбой самого загрузчика или сети
        raise LinkError(explain(f"{exc.__class__.__name__}: {exc}")) from exc

    downloads = info.get("requested_downloads") or []
    path = Path(downloads[0]["filepath"]) if downloads and downloads[0].get("filepath") else None
    if path is None or not path.is_file():
        matches = sorted(folder.glob(f"{name}.*"))
        path = next((p for p in matches if p.suffix not in (".part", ".ytdl")), None)
    if path is None or not path.is_file():
        raise LinkError("Видео не скачалось — попробуйте ещё раз")
    title = (info.get("title") or "").strip() or short_link(url)
    duration = info.get("duration")
    return Fetched(path, title, float(duration) if duration else None)


# --------------------------------------------------------------------------- #
# Уже скачанное: та же ссылка повторно не качается (файлы живут 3 дня)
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
    """Убирает недокачанное и то, что скачано больше KEEP_DAYS дней назад."""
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
