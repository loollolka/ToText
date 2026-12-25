"""Pictures for the README: run.pyw --shots <folder> --lang=en|ru

It is the real window, but all recordings, names and texts in it are made up. The settings
of this PC are not read (a temporary data folder) and nothing appears on the screen.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import wave
from pathlib import Path

from . import i18n
from .i18n import T

SIZE = (1180, 760)


def main(arguments: list[str]) -> int:
    folder, code = None, "en"
    for index, argument in enumerate(arguments):
        if argument == "--shots" and index + 1 < len(arguments):
            folder = Path(arguments[index + 1])
        elif argument.startswith("--shots="):
            folder = Path(argument[len("--shots="):])
        elif argument.startswith("--lang="):
            code = argument[len("--lang="):]
    if folder is None:
        return 2
    folder.mkdir(parents=True, exist_ok=True)
    data = Path(tempfile.mkdtemp(prefix="totext-shots-"))
    os.environ["TOTEXT_DATA"] = str(data)
    os.environ["QT_SCALE_FACTOR"] = "1.5"
    i18n.set_language(code)
    try:
        _Studio(folder, data).make_all()
    finally:
        shutil.rmtree(data, ignore_errors=True)
    return 0


def _silence(path: Path, seconds: int) -> Path:
    """A recording for the player to show the length of."""
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(1)
        out.setframerate(8000)
        out.writeframes(b"\x80" * 8000 * seconds)
    return path


def _spoken(lines: list[tuple], **extra) -> dict:
    """The result of a recording from lines (start in seconds, speaker, text[, translation])."""
    utterances = []
    for start, speaker, text, *translation in lines:
        utterance = {"start": float(start), "end": start + 6.0, "speaker": speaker, "text": text}
        if translation:
            utterance["tr"] = translation[0]
        utterances.append(utterance)
    return {"kind": "media", "device": "cuda", "note": None, "cues": [], "utterances": utterances,
            "speakers": len({line[1] for line in lines}), **extra}


class _Studio:
    def __init__(self, folder: Path, data: Path):
        from PySide6.QtCore import Qt

        from . import theme
        from .app import create_application
        from .window import MainWindow

        self.folder, self.data = folder, data
        self.app = create_application()
        MainWindow._system_palette = staticmethod(lambda: theme.DARK)
        self.window = MainWindow()
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.window.resize(*SIZE)
        self.window.show()

    def wait(self, ready=lambda: False, seconds: float = 0.4) -> None:
        from PySide6.QtCore import QEvent

        end = time.time() + seconds
        while time.time() < end and not ready():
            self.app.processEvents()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)  # a real event loop does this by itself
            time.sleep(0.01)

    def save(self, name: str) -> None:
        self.wait()
        self.window.grab().save(str(self.folder / f"{name}.png"))

    def add(self, name: str, seconds: int = 1, **values):
        path = self.data / name
        if path.suffix == ".wav":
            _silence(path, seconds)
        else:
            path.write_bytes(b"")
        self.window.add_paths([str(path)])
        return self.change(list(self.window._items.values())[-1], **values)

    def add_link(self, url: str, **values):
        self.window.add_links([url])
        return self.change(list(self.window._items.values())[-1], **values)

    def change(self, item, **values):
        for key, value in values.items():
            setattr(item, key, value)
        self.window._update_row(item)
        return item

    def select(self, item) -> None:
        self.window._selected = None
        self.window._select(item.id)
        self.window._show_selected()
        if item.playable:
            self.wait(lambda: self.window.player.duration > 0, 5)

    def play_to(self, seconds: int) -> None:
        """The player as it looks in the middle of a recording. Nothing is played."""
        self.window.player.slider.setValue(seconds * 1000)
        self.window.player._update_time(seconds * 1000)

    def make_all(self) -> None:
        from . import theme

        window = self.window
        self.save("Start")

        meeting = self.add(T("совещание о мастерской.wav", "workshop meeting.wav"), 1634, state="done", result=_spoken([
            (0, 0, T("Доброе утро. Сегодня решаем, когда открывать веломастерскую и что для этого осталось.",
                     "Good morning. Today we decide when to open the bicycle workshop and what is still missing.")),
            (9, 1, T("Инструменты приедут в последнюю неделю февраля. Верстаки уже стоят, вчера проверила.",
                     "The tools arrive in the last week of February. The benches are in place, I checked yesterday.")),
            (20, 0, T("Значит, первое марта — слишком рано. Какой день ты предлагаешь?",
                      "So the first of March is too early. Which day do you suggest?")),
            (27, 1, T("Пятнадцатое. Это суббота, и у нас будет две недели, чтобы всё разложить и проверить.",
                      "The fifteenth. It is a Saturday, and it gives us two weeks to sort everything and test it.")),
            (38, 2, T("Мне подходит. К этому времени я закончу вывеску и страницу с расписанием.",
                      "That works for me. I can finish the sign and the page with the schedule by then.")),
            (47, 0, T("Отлично. Тогда цены: я бы оставил простой ремонт бесплатным, а за детали брали бы по закупке.",
                      "Great. Now the prices: I would keep small repairs free and charge only what the parts cost.")),
            (59, 1, T("Согласна. Напишу поставщику про цепи и камеры и вечером пришлю ответ.",
                      "I agree. I will ask the supplier about chains and tubes and send you the answer tonight.")),
            (68, 2, T("И нужна коробка для пожертвований. У меня есть старый ящик от инструментов, он подойдёт.",
                      "And we need a donation box. I have an old toolbox that would do.")),
        ], language=T("ru", "en"), duration=1634.0), names={0: T("Марк", "Mark"), 1: T("Анна", "Anna"), 2: T("Лео", "Leo")})
        link = self.add_link("https://www.youtube.com/watch?v=example", state="running", stage="recognize", value=0.46)
        window._on_source(link.id, str(self.data / "video.m4a"), T("Как починить переднее колесо", "How to true a front wheel"))
        self.add(T("голосовая заметка.m4a", "voice note.m4a"), state="queued")
        rules = self.add(T("правила мастерской.pdf", "workshop rules.pdf"), state="done", result={"kind": "document", "text": T(
            "Правила мастерской\n\n"
            "1. Мастерская открыта по субботам с десяти до четырёх. Записываться заранее не нужно.\n\n"
            "2. Инструменты общие. После работы верни каждый на свой контур на стене.\n\n"
            "3. Мы показываем, как чинить, а чинишь ты сам. Так в следующий раз получится без нас.\n\n"
            "4. Детали продаём по той цене, по которой купили сами. Список висит у входа.\n\n"
            "5. Дети до двенадцати лет работают вместе со взрослым.",
            "Rules of the workshop\n\n"
            "1. The workshop is open on Saturdays from ten to four. There is no need to book.\n\n"
            "2. The tools are shared. After work, put each one back on its outline on the wall.\n\n"
            "3. We show you how to repair, and you do the repair. Next time you can do it without us.\n\n"
            "4. We sell parts for the price we paid for them. The list hangs at the entrance.\n\n"
            "5. Children under twelve work together with an adult.",
        )})
        window._refresh_actions()
        self.select(meeting)
        self.play_to(27)
        self.save("Transcript")

        foreign = self.add(T("interview.wav", "interview_ua.wav"), 412, state="done", result=_spoken([
            (0, 0, "…", {"ru": "Расскажите, с чего началась ваша пекарня.",
                         "en": "Tell us how your bakery started."}),
            (6, 1, "…", {"ru": "С одной печи и рецепта моей бабушки. Первые полгода я пекла только хлеб и продавала его соседям.",
                         "en": "With one oven and my grandmother's recipe. For the first half a year I baked only bread and sold it to the neighbours."}),
            (18, 0, "…", {"ru": "А когда вы поняли, что пора открывать магазин?",
                          "en": "And when did you know that it was time to open a shop?"}),
            (24, 1, "…", {"ru": "Когда очередь у двери стала длиннее, чем наш двор. Тогда мы сняли маленькое помещение рядом с рынком.",
                          "en": "When the queue at the door became longer than our yard. Then we rented a small place next to the market."}),
            (37, 0, "…", {"ru": "Что оказалось самым трудным?", "en": "What was the hardest part?"}),
            (41, 1, "…", {"ru": "Вставать в три часа ночи. К этому не привыкаешь, но запах свежего хлеба помогает.",
                          "en": "Getting up at three in the morning. You never get used to it, but the smell of fresh bread helps."}),
        ], language=T("en", "uk"), duration=412.0), names={0: T("Ведущий", "Host"), 1: T("Оксана", "Oksana")})
        self.select(foreign)
        window._show_version(foreign, T("ru", "en"))
        self.play_to(24)
        self.save("Translation")

        talk = self.add(T("лекция.wav", "lecture.wav"), 5405, start=330.0, end=720.0)
        self.select(talk)
        window.meta.set_full_text(T(r"D:\Записи", r"D:\Recordings"))
        self.play_to(720)
        self.save("Part")

        self.select(rules)
        window._palette = theme.LIGHT
        window._apply_theme()
        window._render_selected()
        self.save("Document")

        window._items.clear()  # otherwise closing asks about the unfinished files
        window.close()
