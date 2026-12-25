"""Turns the utterances into the finished text (.txt) and subtitles (.srt)."""

from __future__ import annotations

from typing import Mapping, Sequence

from .i18n import T
from .merge import Cue, Utterance


def default_name(speaker: int) -> str:
    return T("Спикер", "Speaker") + f" {speaker + 1}"


def speaker_name(speaker: int, names: Mapping[int, str] | None) -> str:
    custom = (names or {}).get(speaker, "").strip()
    return custom or default_name(speaker)


def clock(seconds: float, with_hours: bool) -> str:
    """12:05 or 1:12:05: one format for the whole text."""
    total = int(max(seconds, 0))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if with_hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def duration_label(seconds: float) -> str:
    return clock(seconds, seconds >= 3600)


def render_text(
    utterances: Sequence[Utterance],
    names: Mapping[int, str] | None = None,
    timestamps: bool = True,
    duration: float = 0.0,
) -> str:
    with_hours = max(duration, utterances[-1].end if utterances else 0.0) >= 3600
    blocks = []
    for item in utterances:
        prefix = ""
        if timestamps:
            prefix += f"[{clock(item.start, with_hours)}] "
        if item.speaker is not None:
            prefix += f"{speaker_name(item.speaker, names)}: "
        blocks.append(prefix + item.text)
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def _srt_time(seconds: float) -> str:
    millis = int(round(max(seconds, 0) * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def render_srt(cues: Sequence[Cue], names: Mapping[int, str] | None = None) -> str:
    """The name of the speaker stands in the first subtitle of every turn."""
    blocks = []
    previous: int | None = None
    for number, cue in enumerate(cues, start=1):
        text = cue.text
        if cue.speaker is not None and cue.speaker != previous:
            text = f"{speaker_name(cue.speaker, names)}: {text}"
        previous = cue.speaker
        blocks.append(f"{number}\n{_srt_time(cue.start)} --> {_srt_time(cue.end)}\n{text}\n")
    return "\n".join(blocks)


def range_label(start: float | None, end: float | None) -> str:
    """Like "05:00–12:30" or "05:00–end"."""
    hours = max(start or 0.0, end or 0.0) >= 3600
    first = clock(start or 0.0, hours)
    last = clock(end, hours) if end is not None else T("конец", "end")
    return f"{first}–{last}"
