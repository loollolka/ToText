"""Merging: the recognized words + "who spoke when" → utterances with their speakers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    text: str  # as the recognition gives it: with a space in front and punctuation marks


@dataclass(frozen=True)
class Turn:
    """A stretch where one person speaks."""

    start: float
    end: float
    speaker: int


@dataclass
class Utterance:
    """A paragraph of the finished text."""

    start: float
    end: float
    speaker: int | None
    text: str
    first: int = 0  # the words of the paragraph are words[first:last]
    last: int = 0


@dataclass
class Cue:
    """One subtitle."""

    start: float
    end: float
    speaker: int | None
    text: str


_SENTENCE_END = (".", "!", "?", "…", "。", "！", "？")
_CLOSERS = "\"'»”’)]}"

PHRASE_GAP = 0.8  # a pause after which a phrase counts as finished
DOMINANT_SHARE = 0.65  # with this share of a phrase a speaker gets the whole phrase
PARAGRAPH_CHARS = 700
PARAGRAPH_PAUSE = 2.0


def _ends_sentence(text: str) -> bool:
    return text.rstrip().rstrip(_CLOSERS).endswith(_SENTENCE_END)


def _duration(word: Word) -> float:
    return max(word.end - word.start, 0.02)


# --------------------------------------------------------------------------- #
# Who said each word
# --------------------------------------------------------------------------- #


def assign_word_speakers(words: Sequence[Word], turns: Sequence[Turn]) -> list[int | None]:
    """Gives every word the speaker whose stretch overlaps it most.

    A word outside all stretches gets the speaker who is nearest in time.
    """
    if not turns:
        return [None] * len(words)
    turns = sorted(turns, key=lambda t: (t.start, t.end))
    talk: dict[int, float] = {}
    for turn in turns:
        talk[turn.speaker] = talk.get(turn.speaker, 0.0) + (turn.end - turn.start)
    result: list[int | None] = []
    lo = 0
    for word in words:
        start = word.start
        end = max(word.end, start + 0.02)
        while lo < len(turns) - 1 and turns[lo].end < start:
            lo += 1
        overlap: dict[int, float] = {}
        j = lo
        while j < len(turns) and turns[j].start < end:
            shared = min(end, turns[j].end) - max(start, turns[j].start)
            if shared > 0:
                overlap[turns[j].speaker] = overlap.get(turns[j].speaker, 0.0) + shared
            j += 1
        if overlap:
            # When a word falls on two people at once (the voices overlap), it goes to the one
            # who speaks more in the recording: the recognition hears the main voice
            # and not the background.
            result.append(max(overlap, key=lambda s: (round(overlap[s], 2), talk.get(s, 0.0))))
            continue
        nearest = min(
            turns[max(0, lo - 1) : min(len(turns), j + 1)],
            key=lambda t: max(t.start - end, start - t.end, 0.0),
        )
        result.append(nearest.speaker)
    return result


def _phrases(words: Sequence[Word]) -> list[tuple[int, int]]:
    """The bounds of the phrases [start, end): at the end of a sentence or at a pause."""
    bounds: list[tuple[int, int]] = []
    begin = 0
    for i, word in enumerate(words):
        last = i == len(words) - 1
        gap = 0.0 if last else words[i + 1].start - word.end
        if last or _ends_sentence(word.text) or gap >= PHRASE_GAP:
            bounds.append((begin, i + 1))
            begin = i + 1
    return bounds


def _majority(words: Sequence[Word], speakers: Sequence[int | None], a: int, b: int):
    weight: dict[int | None, float] = {}
    for i in range(a, b):
        weight[speakers[i]] = weight.get(speakers[i], 0.0) + _duration(words[i])
    best = max(weight, key=lambda s: weight[s])
    return best, weight[best], sum(weight.values())


def smooth_speakers(words: Sequence[Word], speakers: Sequence[int | None]) -> list[int | None]:
    """Removes the "jitter" at the borders between speakers.

    Speakers almost always change between phrases and not in the middle of a word, so the
    whole phrase goes to the one who said most of it. If a phrase really has two speakers,
    it is split in one place.
    """
    result = list(speakers)
    for a, b in _phrases(words):
        best, best_weight, total = _majority(words, speakers, a, b)
        if b - a <= 3 or best_weight / total >= DOMINANT_SHARE:
            for i in range(a, b):
                result[i] = best
            continue
        # Look for a single point inside the phrase where the speaker changes.
        split_at, split_score, left_s, right_s = None, 0.0, best, best
        for k in range(a + 2, b - 1):
            ls, lw, _ = _majority(words, speakers, a, k)
            rs, rw, _ = _majority(words, speakers, k, b)
            if ls != rs and lw + rw > split_score:
                split_at, split_score, left_s, right_s = k, lw + rw, ls, rs
        if split_at is not None and split_score / total >= 0.8:
            for i in range(a, split_at):
                result[i] = left_s
            for i in range(split_at, b):
                result[i] = right_s
        else:
            for i in range(a, b):
                result[i] = best
    return result


def renumber(speakers: Sequence[int | None]) -> list[int | None]:
    """Numbers the speakers in the order they appear: whoever spoke first is 0."""
    mapping: dict[int, int] = {}
    out: list[int | None] = []
    for speaker in speakers:
        if speaker is None:
            out.append(None)
            continue
        if speaker not in mapping:
            mapping[speaker] = len(mapping)
        out.append(mapping[speaker])
    return out


# --------------------------------------------------------------------------- #
# Paragraphs and subtitles
# --------------------------------------------------------------------------- #


def _join(words: Sequence[Word]) -> str:
    return " ".join("".join(w.text for w in words).split())


def build_utterances(
    words: Sequence[Word], speakers: Sequence[int | None]
) -> list[Utterance]:
    """Paragraphs: a new one when the speaker changes, after a long pause or when it gets long."""
    result: list[Utterance] = []
    current: list[Word] = []
    begin = 0
    length = 0

    def flush(speaker: int | None, end_index: int) -> None:
        nonlocal current, length, begin
        text = _join(current)
        if text:
            result.append(
                Utterance(current[0].start, current[-1].end, speaker, text, begin, end_index)
            )
        current, length, begin = [], 0, end_index

    for i, word in enumerate(words):
        if current:
            same_speaker = speakers[i] == speakers[i - 1]
            previous = words[i - 1]
            pause = word.start - previous.end
            # A paragraph is broken at the end of a sentence; if there are no punctuation marks
            # (as in recordings that are hard to make out), at a noticeable pause.
            good_place = _ends_sentence(previous.text) or pause >= PHRASE_GAP
            too_long = length >= PARAGRAPH_CHARS
            runaway = length >= 2 * PARAGRAPH_CHARS and pause >= 0.25
            if not same_speaker:
                flush(speakers[i - 1], i)
            elif runaway or (good_place and (pause >= PARAGRAPH_PAUSE or too_long)):
                flush(speakers[i - 1], i)
        current.append(word)
        length += len(word.text)
    if current:
        flush(speakers[len(words) - 1], len(words))
    return result


def build_cues(
    words: Sequence[Word],
    speakers: Sequence[int | None],
    max_chars: int = 84,
    max_duration: float = 7.0,
    max_gap: float = 1.0,
    stretch: bool = True,
) -> list[Cue]:
    """Subtitles: short pieces, and none of them mixes the words of two speakers."""
    result: list[Cue] = []
    current: list[Word] = []
    length = 0

    def flush(speaker: int | None) -> None:
        nonlocal current, length
        text = _join(current)
        if text:
            result.append(Cue(current[0].start, current[-1].end, speaker, text))
        current, length = [], 0

    for i, word in enumerate(words):
        if current:
            previous = words[i - 1]
            piece = len(word.text)
            if (
                speakers[i] != speakers[i - 1]
                or word.start - previous.end > max_gap
                or length + piece > max_chars
                or word.end - current[0].start > max_duration
                or (_ends_sentence(previous.text) and length >= 30)
            ):
                flush(speakers[i - 1])
        current.append(word)
        length += len(word.text)
    if current:
        flush(speakers[len(words) - 1])
    if stretch:
        _stretch_short(result)
    return result


def _stretch_short(cues: list[Cue]) -> None:
    """A subtitle that is too short cannot be read in time: stretch it to a second
    unless the next one starts earlier."""
    for i, cue in enumerate(cues):
        limit = cues[i + 1].start - 0.05 if i + 1 < len(cues) else cue.start + 1.0
        if cue.end - cue.start < 1.0:
            cue.end = max(cue.end, min(cue.start + 1.0, limit))


def _paragraph_words(utterance: Utterance, words: Sequence[Word]) -> tuple[list[Word], bool]:
    """The words of a paragraph with their times, and whether these times are real."""
    original = list(words[utterance.first : utterance.last])
    if original and _join(original) == utterance.text:
        return original, True
    tokens = utterance.text.split()
    if not tokens:
        return [], True
    if len(tokens) == len(original):
        return [Word(w.start, w.end, " " + t) for w, t in zip(original, tokens)], True
    start = utterance.start
    span = max(utterance.end - start, 0.1)
    weights = [len(token) + 1 for token in tokens]
    total = float(sum(weights))
    result, at = [], start
    for token, weight in zip(tokens, weights):
        step = span * weight / total
        result.append(Word(at, at + step, " " + token))
        at += step
    return result, False


def utterance_words(utterance: Utterance, words: Sequence[Word]) -> list[Word]:
    """The words of a paragraph with their times.

    If the text of the paragraph was edited by hand, the times are given out again: word for
    word when the number of words is the same (a typo was corrected), otherwise by
    the length of the words within the paragraph.
    """
    return _paragraph_words(utterance, words)[0]


def cues_for(utterances: Sequence[Utterance], words: Sequence[Word]) -> list[Cue]:
    """Subtitles made from the paragraphs, with the manual corrections of text and speakers."""
    cues: list[Cue] = []
    for utterance in utterances:
        own, exact = _paragraph_words(utterance, words)
        # In a rewritten paragraph the times of the words are approximate, so it is cut
        # only by the length of the line and not by duration.
        limit = 7.0 if exact else float("inf")
        cues.extend(
            build_cues(own, [utterance.speaker] * len(own), max_duration=limit, stretch=False)
        )
    _stretch_short(cues)
    return cues


@dataclass
class Transcript:
    words: list[Word]
    utterances: list[Utterance]
    cues: list[Cue]
    speakers: int  # how many different speakers


def combine(words: Sequence[Word], turns: Sequence[Turn]) -> Transcript:
    """The whole way: words and stretches of speakers → paragraphs and subtitles."""
    words = [w for w in words if w.text.strip()]
    speakers = assign_word_speakers(words, turns)
    if turns:
        speakers = renumber(smooth_speakers(words, speakers))
    utterances = build_utterances(words, speakers)
    count = len({s for s in speakers if s is not None})
    return Transcript(words, utterances, cues_for(utterances, words), count)
