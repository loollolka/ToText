from vtekst.translate import assemble, guess_language, plan, split_sentences, translate_texts


def test_language_by_letters():
    assert guess_language("Привіт, як справи? Їжак і ґанок.") == "uk"
    assert guess_language("Привет, как дела? Это объём.") == "ru"
    assert guess_language("Hello, how are you?") == "en"
    assert guess_language("Ну, так.", hint="uk") == "uk"  # the text does not tell, so the hint decides
    assert guess_language("Ну, так.") == "ru"
    assert guess_language("Ну що, домовились.") == "uk"  # "що" is a Ukrainian word
    assert guess_language("Да, конечно, договорились.") == "ru"
    assert guess_language("Я з'їв п'ять яблук") == "uk"  # an apostrophe inside a word
    assert guess_language("Він мені сказав, що буде пізно.") == "uk"
    assert guess_language("12:30 — 15%") is None


def test_sentences_are_split_but_abbreviations_survive_mostly():
    text = "Привет! Как дела? Всё хорошо. Ну... посмотрим."
    assert split_sentences(text) == ["Привет!", "Как дела?", "Всё хорошо.", "Ну... посмотрим."]
    assert split_sentences("") == []


def test_mixed_speech_only_foreign_sentences_are_translated():
    layout, jobs = plan(["Ну що, домовились. Да, конечно, договорились."], target="ru")
    assert jobs == [("Ну що, домовились.", "uk")]  # the Russian phrase stays as it is
    result = assemble(layout, ["Ну что, договорились."])
    assert result == ["Ну что, договорились. Да, конечно, договорились."]


def test_lines_are_kept():
    layout, jobs = plan(["Глава 1\n\nДобрий день. Як справи?"], target="en", hint="uk")
    assert [j[0] for j in jobs] == ["Глава 1", "Добрий день.", "Як справи?"]
    texts = assemble(layout, ["Chapter 1", "Good afternoon.", "How are you?"])
    assert texts == ["Chapter 1\n\nGood afternoon. How are you?"]


class FakeTranslator:
    def __init__(self):
        self.seen = []

    def sentences(self, items, target, on_progress=None, batch=16):
        self.seen.extend(items)
        if on_progress:
            on_progress(len(items))
        return [f"<{target}:{text}>" for text, _language in items]


def test_translate_texts_uses_the_model_only_where_needed():
    fake = FakeTranslator()
    progress = []
    out = translate_texts(fake, ["Hello there.", "Привет.", ""], "ru", on_progress=progress.append)
    assert out == ["<ru:Hello there.>", "Привет.", ""]
    assert fake.seen == [("Hello there.", "en")]
    assert progress[-1] == 1.0


def test_dash_added_by_the_model_is_removed():
    from vtekst.translate import tidy

    assert tidy("Yes, of course.", "- Да, конечно.") == "Да, конечно."
    assert tidy("— Ну что?", "— Ну що?") == "— Ну що?"  # the original had a dash, so it stays
    assert tidy("Hello.", "  Привет.  ") == "Привет."
