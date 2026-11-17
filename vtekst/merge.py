"""Склейка: слова из распознавания + «кто когда говорил» → реплики по ролям."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    text: str  # как выдаёт распознавание: с пробелом в начале и знаками препинания


@dataclass(frozen=True)
class Turn:
    """Отрезок, на котором говорит один человек."""

    start: float
    end: float
    speaker: int


@dataclass
class Utterance:
    """Абзац итогового текста."""

    start: float
    end: float
    speaker: int | None
    text: str
    first: int = 0  # слова абзаца — words[first:last]
    last: int = 0


@dataclass
class Cue:
    """Один субтитр."""

    start: float
    end: float
    speaker: int | None
    text: str


_SENTENCE_END = (".", "!", "?", "…", "。", "！", "？")
_CLOSERS = "\"'»”’)]}"

PHRASE_GAP = 0.8  # пауза, после которой фраза считается законченной
DOMINANT_SHARE = 0.65  # доля фразы, при которой она целиком отдаётся одному говорящему
PARAGRAPH_CHARS = 700
PARAGRAPH_PAUSE = 2.0


def _ends_sentence(text: str) -> bool:
    return text.rstrip().rstrip(_CLOSERS).endswith(_SENTENCE_END)


def _duration(word: Word) -> float:
    return max(word.end - word.start, 0.02)


# --------------------------------------------------------------------------- #
# Кто произнёс каждое слово
# --------------------------------------------------------------------------- #


def assign_word_speakers(words: Sequence[Word], turns: Sequence[Turn]) -> list[int | None]:
    """Каждому слову — говорящий, чей отрезок перекрывает его сильнее всего.

    Слово, не попавшее ни в один отрезок, получает ближайшего по времени говорящего.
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
            # Когда слово целиком попадает на двоих сразу (голоса наложились),
            # оно достаётся тому, кто в записи говорит больше: распознавание
            # слышит главный голос, а не фон.
            result.append(max(overlap, key=lambda s: (round(overlap[s], 2), talk.get(s, 0.0))))
            continue
        nearest = min(
            turns[max(0, lo - 1) : min(len(turns), j + 1)],
            key=lambda t: max(t.start - end, start - t.end, 0.0),
        )
        result.append(nearest.speaker)
    return result


def _phrases(words: Sequence[Word]) -> list[tuple[int, int]]:
    """Границы фраз [начало, конец): по концу предложения или по паузе."""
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
    """Убирает «дребезг» на границах реплик.

    Говорящие почти всегда меняются между фразами, а не посреди слова, поэтому
    фраза целиком отдаётся тому, кто произнёс её большую часть. Если во фразе
    честно два говорящих, она делится в одном месте.
    """
    result = list(speakers)
    for a, b in _phrases(words):
        best, best_weight, total = _majority(words, speakers, a, b)
        if b - a <= 3 or best_weight / total >= DOMINANT_SHARE:
            for i in range(a, b):
                result[i] = best
            continue
        # Ищем одну точку смены говорящего внутри фразы.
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
    """Нумерует говорящих по порядку появления: кто заговорил первым — тот 0."""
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
# Абзацы и субтитры
# --------------------------------------------------------------------------- #


def _join(words: Sequence[Word]) -> str:
    return " ".join("".join(w.text for w in words).split())


def build_utterances(
    words: Sequence[Word], speakers: Sequence[int | None]
) -> list[Utterance]:
    """Абзацы: новый при смене говорящего, после долгой паузы или когда абзац длинный."""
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
            # Абзац рвём на конце предложения; если знаков препинания нет
            # (так бывает в неразборчивых записях) — на заметной паузе.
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
    """Субтитры: короткие куски, которые не рвутся посреди чужой реплики."""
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
    """Слишком короткий субтитр не успевают прочитать: тянем его до секунды,
    если следующий не начинается раньше."""
    for i, cue in enumerate(cues):
        limit = cues[i + 1].start - 0.05 if i + 1 < len(cues) else cue.start + 1.0
        if cue.end - cue.start < 1.0:
            cue.end = max(cue.end, min(cue.start + 1.0, limit))


def _paragraph_words(utterance: Utterance, words: Sequence[Word]) -> tuple[list[Word], bool]:
    """Слова абзаца со временем и признак, что время у слов настоящее."""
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
    """Слова абзаца со временем.

    Если текст абзаца правили вручную, время раздаётся заново: слово в слово,
    когда число слов не изменилось (обычная правка опечатки), иначе — по длине
    слов в пределах абзаца.
    """
    return _paragraph_words(utterance, words)[0]


def cues_for(utterances: Sequence[Utterance], words: Sequence[Word]) -> list[Cue]:
    """Субтитры по абзацам — с учётом ручных правок текста и говорящих."""
    cues: list[Cue] = []
    for utterance in utterances:
        own, exact = _paragraph_words(utterance, words)
        # У переписанного абзаца время слов приблизительное, поэтому режем его
        # только по длине строки, а не по длительности.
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
    speakers: int  # сколько разных говорящих


def combine(words: Sequence[Word], turns: Sequence[Turn]) -> Transcript:
    """Полный путь: слова и отрезки говорящих → абзацы и субтитры."""
    words = [w for w in words if w.text.strip()]
    speakers = assign_word_speakers(words, turns)
    if turns:
        speakers = renumber(smooth_speakers(words, speakers))
    utterances = build_utterances(words, speakers)
    count = len({s for s in speakers if s is not None})
    return Transcript(words, utterances, cues_for(utterances, words), count)
