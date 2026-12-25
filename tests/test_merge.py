from vtekst.formats import clock, render_srt, render_text
from vtekst.merge import (
    Utterance,
    cues_for,
    utterance_words,
    Turn,
    Word,
    assign_word_speakers,
    build_cues,
    build_utterances,
    combine,
    smooth_speakers,
)


def words_from(text: str, start: float = 0.0, step: float = 0.4) -> list[Word]:
    """Words in a row, step seconds each."""
    out, t = [], start
    for token in text.split():
        out.append(Word(t, t + step * 0.9, " " + token))
        t += step
    return out


def test_word_takes_speaker_with_biggest_overlap():
    words = [Word(0.0, 1.0, " раз"), Word(1.0, 2.0, " два")]
    turns = [Turn(0.0, 1.2, 0), Turn(1.2, 3.0, 1)]
    assert assign_word_speakers(words, turns) == [0, 1]


def test_word_outside_turns_goes_to_nearest():
    words = [Word(5.0, 5.3, " далеко")]
    turns = [Turn(0.0, 1.0, 0), Turn(4.0, 4.8, 1), Turn(9.0, 10.0, 2)]
    assert assign_word_speakers(words, turns) == [1]


def test_no_turns_means_no_speakers():
    assert assign_word_speakers(words_from("раз два"), []) == [None, None]


def test_stray_word_is_pulled_into_its_phrase():
    words = words_from("Это одна длинная фраза одного человека.")
    speakers = [0, 0, 0, 1, 0, 0]
    assert smooth_speakers(words, speakers) == [0] * 6


def test_real_change_inside_phrase_is_split_once():
    words = words_from("я думаю что да а я думаю что нет")
    speakers = [0, 0, 0, 0, 1, 1, 1, 1, 1]
    assert smooth_speakers(words, speakers) == speakers


def test_short_reply_between_phrases_keeps_its_speaker():
    words = words_from("Вы согласны? Так. Тогда идём дальше.")
    speakers = [0, 0, 1, 0, 0, 0]
    assert smooth_speakers(words, speakers) == speakers


def test_utterance_starts_on_speaker_change():
    words = words_from("Привет. Привет. Как дела?")
    result = build_utterances(words, [0, 1, 1, 1])
    assert [(u.speaker, u.text) for u in result] == [(0, "Привет."), (1, "Привет. Как дела?")]


def test_long_pause_starts_new_paragraph_for_same_speaker():
    words = [Word(0.0, 0.5, " Первое."), Word(5.0, 5.5, " Второе.")]
    result = build_utterances(words, [0, 0])
    assert [u.text for u in result] == ["Первое.", "Второе."]
    assert result[1].start == 5.0


def test_cues_respect_length_and_speaker():
    words = words_from("слово " * 40, step=0.3)
    speakers = [0] * 20 + [1] * 20
    cues = build_cues(words, speakers)
    assert all(len(c.text) <= 84 for c in cues)
    assert all(c.end - c.start <= 7.0 + 1e-6 for c in cues)
    # no subtitle mixes two speakers
    assert sum(c.speaker == 0 for c in cues) and sum(c.speaker == 1 for c in cues)
    assert " ".join(c.text for c in cues).split() == ["слово"] * 40


def test_short_cue_is_stretched_but_not_into_next():
    words = [Word(0.0, 0.2, " Да."), Word(0.6, 3.0, " Продолжаем разговор.")]
    cues = build_cues(words, [0, 1])
    assert cues[0].end <= cues[1].start
    assert cues[0].end > 0.2


def test_combine_numbers_speakers_by_first_appearance():
    words = words_from("Здравствуйте. Добрый день.")
    turns = [Turn(0.0, 0.4, 7), Turn(0.4, 1.3, 3)]
    t = combine(words, turns)
    assert t.speakers == 2
    assert [u.speaker for u in t.utterances] == [0, 1]
    assert t.cues[0].speaker == 0


def test_combine_without_turns_gives_plain_paragraphs():
    t = combine(words_from("Просто текст без ролей."), [])
    assert t.speakers == 0
    assert t.utterances[0].speaker is None


def test_clock_formats():
    assert clock(65, with_hours=False) == "01:05"
    assert clock(3725, with_hours=True) == "1:02:05"


def test_render_text_variants():
    utterances = combine(
        words_from("Привет. Здравствуйте."), [Turn(0.0, 0.4, 0), Turn(0.4, 1.0, 1)]
    ).utterances
    full = render_text(utterances, {1: "Олена"}, timestamps=True, duration=10)
    assert full == "[00:00] Спикер 1: Привет.\n\n[00:00] Олена: Здравствуйте.\n"
    plain = render_text(utterances, None, timestamps=False, duration=10)
    assert plain == "Спикер 1: Привет.\n\nСпикер 2: Здравствуйте.\n"


def test_render_text_uses_hours_for_long_recordings():
    utterances = combine([Word(3700.0, 3701.0, " Поздно.")], []).utterances
    assert render_text(utterances, None, True, 4000).startswith("[1:01:40] Поздно.")


def test_render_srt_names_speaker_once_per_turn():
    words = words_from("Раз два три. Четыре пять шесть. Семь.")
    turns = [Turn(0.0, 2.3, 0), Turn(2.3, 3.0, 1)]
    srt = render_srt(combine(words, turns).cues, None)
    assert srt.count("Спикер 1:") == 1
    assert srt.count("Спикер 2:") == 1
    assert srt.startswith("1\n00:00:00,000 --> ")


def test_unpunctuated_speech_still_breaks_into_paragraphs():
    # 400 words without a single full stop, with a pause of a second after every twenty
    words, t = [], 0.0
    for i in range(400):
        words.append(Word(t, t + 0.3, " слово"))
        t += 1.4 if i % 20 == 19 else 0.35
    paragraphs = build_utterances(words, [0] * 400)
    assert len(paragraphs) > 1
    assert max(len(p.text) for p in paragraphs) <= 1500
    assert sum(len(p.text.split()) for p in paragraphs) == 400


def test_paragraph_knows_its_words():
    words = words_from("Привет. Привет. Как дела?")
    t = combine(words, [Turn(0.0, 0.4, 0), Turn(0.4, 2.0, 1)])
    assert [(u.first, u.last) for u in t.utterances] == [(0, 1), (1, 4)]
    assert utterance_words(t.utterances[1], t.words) == t.words[1:4]


def test_corrected_word_keeps_its_timing():
    t = combine(words_from("Покладіть зброю, Дартаньяне."), [])
    paragraph = t.utterances[0]
    paragraph.text = "Покладіть зброю, д'Артаньяне."
    fixed = utterance_words(paragraph, t.words)
    assert [w.text.strip() for w in fixed] == ["Покладіть", "зброю,", "д'Артаньяне."]
    assert [(w.start, w.end) for w in fixed] == [(w.start, w.end) for w in t.words]


def test_rewritten_paragraph_spreads_over_its_time():
    t = combine(words_from("раз два три четыре"), [])
    paragraph = t.utterances[0]
    paragraph.text = "Один длинный и совсем другой текст абзаца."
    spread = utterance_words(paragraph, t.words)
    assert spread[0].start == paragraph.start
    assert abs(spread[-1].end - paragraph.end) < 1e-6
    assert all(a.end <= b.start + 1e-9 for a, b in zip(spread, spread[1:]))


def test_subtitles_follow_edits_and_speaker_changes():
    words = words_from("Добрий день. Як справи?")
    t = combine(words, [Turn(0.0, 2.0, 0)])
    assert len(t.utterances) == 1
    t.utterances[0].text = "Добрий вечір. Як справи?"
    t.utterances[0].speaker = 3
    cues = cues_for(t.utterances, t.words)
    assert " ".join(c.text for c in cues) == "Добрий вечір. Як справи?"
    assert {c.speaker for c in cues} == {3}
    srt = render_srt(cues, {3: "Тарас"})
    assert "Тарас: Добрий вечір." in srt


def test_deleted_paragraph_disappears_from_subtitles():
    words = words_from("Перший. Другий.", step=1.5)
    t = combine(words, [Turn(0.0, 1.4, 0), Turn(1.4, 3.0, 1)])
    kept = [u for u in t.utterances if u.speaker == 1]
    assert " ".join(c.text for c in cues_for(kept, t.words)) == "Другий."


def test_old_results_without_word_ranges_still_render():
    # a result without words (as in a file processed by the previous version)
    paragraph = Utterance(1.0, 3.0, 0, "Текст без слов")
    cues = cues_for([paragraph], [])
    assert cues and cues[0].text == "Текст без слов"


def test_rewritten_short_paragraph_stays_one_subtitle():
    # a paragraph that lasts long was rewritten with a short text: one subtitle
    words = [Word(i * 1.5, i * 1.5 + 1.2, f" слово{i}") for i in range(12)]
    t = combine(words, [])
    t.utterances[0].text = "Короткая правка"
    cues = cues_for(t.utterances, t.words)
    assert [c.text for c in cues] == ["Короткая правка"]


def test_overlapping_background_voice_does_not_take_main_speakers_words():
    # The main voice speaks a lot; the one in the background "covers" the whole end.
    words = words_from("И это всё что можно сказать.", start=16.5, step=0.3)
    turns = [Turn(1.3, 14.0, 0), Turn(14.1, 19.0, 1), Turn(16.8, 18.6, 0)]
    speakers = smooth_speakers(words, assign_word_speakers(words, turns))
    assert speakers == [0] * len(words)
