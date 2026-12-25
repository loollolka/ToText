"""Translation of text on this computer: the NLLB model (Meta) through CTranslate2.

Every sentence is translated on its own: given a whole paragraph, the model often loses
sentences. The language is worked out for every sentence, so in mixed speech (Ukrainian
together with Russian) the phrases that already are in the wanted language stay as they
are.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Sequence

from .i18n import T

# Language codes of the NLLB model
CODES = {
    "uk": "ukr_Cyrl",
    "ru": "rus_Cyrl",
    "en": "eng_Latn",
    "be": "bel_Cyrl",
    "pl": "pol_Latn",
    "de": "deu_Latn",
    "fr": "fra_Latn",
    "es": "spa_Latn",
    "it": "ita_Latn",
    "cs": "ces_Latn",
    "tr": "tur_Latn",
}
TARGETS = ("ru", "uk", "en")  # the languages the program translates into
NAMES = {"ru": "Русский", "uk": "Українська", "en": "English"}


def target_title(language: str) -> str:
    """The caption in the "Translate" menu."""
    return {
        "ru": T("На русский", "Into Russian"),
        "uk": T("На украинский", "Into Ukrainian"),
        "en": T("На английский", "Into English"),
    }[language]


_CYRILLIC = set("абвгдеёжзийклмнопрстуфхцчшщъыьэюяіїєґў")
_UKRAINIAN = set("іїєґ")
_RUSSIAN = set("ыэъё")
_LATIN_LANGUAGES = {"en", "pl", "de", "fr", "es", "it", "cs", "tr"}
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+(?=[«\"“„(\[A-ZА-ЯЁІЇЄҐ0-9])")
_WORD = re.compile(r"[a-zа-яёіїєґў'’ʼ]+")
# Frequent words that show the language when a phrase has no special letters.
_UK_WORDS = {
    "що", "це", "як", "але", "або", "від", "він", "вона", "вони", "мені", "дякую", "будь",
    "щоб", "коли", "цей", "ця", "ці", "його", "має", "буде", "зараз", "сьогодні", "чи",
    "немає", "треба", "щось", "навіть", "дуже", "теж", "тобто", "ось", "вже", "лише",
    "тільки", "чому", "бо", "де", "й", "якщо", "ще", "добре", "мене", "тебе", "себе",
    "нема", "хто", "куди", "тепер", "трохи", "можу", "хочу", "кажу", "бачив", "звісно",
}
_RU_WORDS = {
    "что", "это", "как", "но", "или", "он", "она", "они", "мне", "спасибо", "будет",
    "сейчас", "сегодня", "нужно", "надо", "тоже", "очень", "где", "почему", "потому",
    "только", "уже", "ещё", "еще", "даже", "конечно", "ладно", "хорошо", "и", "его",
    "если", "когда", "какой", "какая", "какие", "вот", "чтобы", "тебя", "меня", "себя",
    "нет", "да", "кто", "куда", "теперь", "немного", "могу", "хочу", "говорю", "видел",
}


def guess_language(text: str, hint: str | None = None) -> str | None:
    """The language of a text: uk, ru, en (or the hint if the text does not tell)."""
    lowered = text.lower()
    letters = [c for c in lowered if c.isalpha()]
    if not letters:
        return None
    cyrillic = sum(c in _CYRILLIC for c in letters)
    latin = sum("a" <= c <= "z" for c in letters)
    if latin > cyrillic:
        return hint if hint in _LATIN_LANGUAGES else "en"
    if cyrillic == 0:
        return hint
    words = _WORD.findall(lowered)
    ukrainian = 2 * sum(c in _UKRAINIAN for c in letters) + sum(w in _UK_WORDS for w in words)
    ukrainian += 2 * sum(1 for w in words if re.search(r"[а-яіїєґ]['’ʼ][а-яіїєґ]", w))  # as in м'ясо
    russian = 2 * sum(c in _RUSSIAN for c in letters) + sum(w in _RU_WORDS for w in words)
    if ukrainian > russian:
        return "uk"
    if russian > ukrainian:
        return "ru"
    if hint in ("uk", "ru", "be"):
        return hint
    return "ru"


_DASHES = ("-", "—", "–")


def tidy(source: str, translated: str) -> str:
    """Removes the dash at the start that the model likes to add on its own."""
    text = translated.strip()
    if text[:1] in _DASHES and source.lstrip()[:1] not in _DASHES:
        text = text[1:].lstrip()
    return text


def split_sentences(text: str) -> list[str]:
    return [part for part in _SENTENCE_END.split(text.strip()) if part]


class Translator:
    """A loaded translation model."""

    def __init__(self, folder: Path, device: str, compute_type: str, threads: int = 4):
        import ctranslate2
        from tokenizers import Tokenizer

        self.device = device
        self._model = ctranslate2.Translator(
            str(folder), device=device, compute_type=compute_type, intra_threads=threads
        )
        self._tokenizer = Tokenizer.from_file(str(Path(folder) / "tokenizer.json"))

    def sentences(
        self,
        items: Sequence[tuple[str, str]],
        target: str,
        on_progress: Callable[[int], None] | None = None,
        batch: int = 16,
    ) -> list[str]:
        """Translates sentences: [(text, language), …] → [translation, …]."""
        tokenizer = self._tokenizer
        results: list[str] = [""] * len(items)
        # Sentences of similar length go into one batch: it is faster this way.
        order = sorted(range(len(items)), key=lambda i: len(items[i][0]))
        done = 0
        for begin in range(0, len(order), batch):
            chunk = order[begin : begin + batch]
            sources = [
                [CODES[items[i][1]]]
                + tokenizer.encode(items[i][0], add_special_tokens=False).tokens[:400]
                + ["</s>"]
                for i in chunk
            ]
            outputs = self._model.translate_batch(
                sources,
                target_prefix=[[CODES[target]]] * len(chunk),
                beam_size=4,
                max_decoding_length=512,
                repetition_penalty=1.1,
            )
            for i, output in zip(chunk, outputs):
                tokens = output.hypotheses[0][1:]  # the language code comes first
                ids = [tokenizer.token_to_id(t) for t in tokens]
                text = tokenizer.decode([x for x in ids if x is not None], skip_special_tokens=True)
                results[i] = tidy(items[i][0], text)
            done += len(chunk)
            if on_progress is not None:
                on_progress(done)
        return results


def plan(texts: Sequence[str], target: str, hint: str | None = None):
    """Splits the texts into sentences and decides which of them to translate.

    Returns (parts, jobs): parts has, for every line of every text, a list of
    (sentence, number of the job or None); jobs is a list of (sentence, language).
    """
    jobs: list[tuple[str, str]] = []
    layout: list[list[list[tuple[str, int | None]]]] = []
    for text in texts:
        lines = []
        for line in text.split("\n"):
            line_hint = guess_language(line, hint) or hint
            parts = []
            for sentence in split_sentences(line):
                language = guess_language(sentence, line_hint)
                if language is None or language == target or language not in CODES:
                    parts.append((sentence, None))  # numbers, already in the wanted language and so on
                else:
                    parts.append((sentence, len(jobs)))
                    jobs.append((sentence, language))
            lines.append(parts)
        layout.append(lines)
    return layout, jobs


def assemble(layout, translated: Sequence[str]) -> list[str]:
    """Puts the translated sentences back into texts with the same lines."""
    texts = []
    for lines in layout:
        out_lines = []
        for parts in lines:
            out_lines.append(" ".join(translated[job] if job is not None else s for s, job in parts))
        texts.append("\n".join(out_lines))
    return texts


def translate_texts(
    translator: Translator,
    texts: Sequence[str],
    target: str,
    hint: str | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> list[str]:
    layout, jobs = plan(texts, target, hint)
    if not jobs:
        return assemble(layout, [])
    translated = translator.sentences(
        jobs, target, (lambda done: on_progress(done / len(jobs))) if on_progress else None
    )
    return assemble(layout, translated)
