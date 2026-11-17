import os
import zipfile

import pytest

from vtekst.documents import DocumentError, extract_text, kind_of, why_unsupported

PHRASE = "Привіт, світе! Їжак і ґанок."


def test_kinds():
    assert kind_of("запись.MP3") == "audio"
    assert kind_of("clip.mkv") == "video"
    assert kind_of("отчёт.pdf") == "document"
    assert kind_of("архив.rar") is None


def test_unsupported_messages():
    assert ".docx" in why_unsupported("старый.doc")
    assert "Картинки" in why_unsupported("скан.jpg")
    with pytest.raises(DocumentError):
        extract_text("архив.rar")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1251", "utf-16"])
def test_plain_text_encodings(tmp_path, encoding):
    text = "Обычный текст в старой кодировке.\nДругий рядок: їжак і ґанок, щастя."
    path = tmp_path / "note.txt"
    path.write_bytes(text.encode(encoding))
    assert extract_text(path)[0].strip() == text


def test_docx_keeps_order_of_paragraphs_and_tables(tmp_path):
    from docx import Document

    doc = Document()
    doc.add_paragraph("Перед таблицей")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Имя", "Роль"
    table.cell(1, 0).text, table.cell(1, 1).text = "Олена", "Редактор"
    doc.add_paragraph(PHRASE)
    path = tmp_path / "doc.docx"
    doc.save(path)
    text, note = extract_text(path)
    assert note is None
    assert text.split("\n") == ["Перед таблицей", "Имя\tРоль", "Олена\tРедактор", PHRASE, ""]


def test_pptx(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Заголовок"
    box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(4), Inches(1))
    box.text_frame.text = PHRASE
    slide.notes_slide.notes_text_frame.text = "не забыть"
    path = tmp_path / "deck.pptx"
    deck.save(path)
    text, _ = extract_text(path)
    assert text.startswith("Слайд 1\n")
    assert "Заголовок" in text and PHRASE in text and "Заметки: не забыть" in text


def test_xlsx(tmp_path):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Данные"
    sheet.append(["Город", "Население"])
    sheet.append(["Київ", 2952301])
    sheet.append([None, None])
    path = tmp_path / "table.xlsx"
    book.save(path)
    text, _ = extract_text(path)
    assert text == "Лист: Данные\nГород\tНаселение\nКиїв\t2952301\n"


def test_rtf_with_cyrillic(tmp_path):
    body = "".join(f"\\u{ord(ch)}?" if ord(ch) > 127 else ch for ch in PHRASE)
    path = tmp_path / "doc.rtf"
    path.write_bytes(("{\\rtf1\\ansi\\ansicpg1251\\deff0 " + body + "\\par}").encode("ascii"))
    assert extract_text(path)[0].strip() == PHRASE


def test_html_skips_scripts(tmp_path):
    path = tmp_path / "page.html"
    path.write_text(
        "<html><head><title>Тема</title><style>p{color:red}</style></head>"
        f"<body><h1>Шапка</h1><p>{PHRASE}</p><script>alert(1)</script></body></html>",
        encoding="utf-8",
    )
    assert extract_text(path)[0] == f"Шапка\n{PHRASE}\n"


def test_odt(tmp_path):
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text>'
        "<text:h>Глава</text:h>"
        f"<text:p>{PHRASE}<text:s text:c=\"2\"/>ще<text:line-break/>рядок</text:p>"
        "</office:text></office:body></office:document-content>"
    )
    path = tmp_path / "doc.odt"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("content.xml", content)
    assert extract_text(path)[0] == f"Глава\n{PHRASE}  ще\nрядок\n"


def test_fb2_in_windows_1251(tmp_path):
    xml = (
        '<?xml version="1.0" encoding="windows-1251"?>'
        '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0"><description/>'
        "<body><section><title><p>Глава первая</p></title>"
        "<p>Первый абзац.</p><p>Второй <emphasis>абзац</emphasis>.</p></section></body>"
        "</FictionBook>"
    )
    path = tmp_path / "book.fb2"
    path.write_bytes(xml.encode("cp1251"))
    text, _ = extract_text(path)
    assert "Глава первая" in text and "Второй абзац." in text


def test_epub_follows_reading_order(tmp_path):
    path = tmp_path / "book.epub"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        )
        archive.writestr(
            "OEBPS/content.opf",
            '<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
            '<item id="b" href="second.xhtml"/><item id="a" href="first.xhtml"/></manifest>'
            '<spine><itemref idref="a"/><itemref idref="b"/></spine></package>',
        )
        archive.writestr("OEBPS/first.xhtml", "<html><body><p>Начало</p></body></html>")
        archive.writestr("OEBPS/second.xhtml", f"<html><body><p>{PHRASE}</p></body></html>")
    assert extract_text(path)[0] == f"Начало\n\n{PHRASE}\n"


@pytest.fixture(scope="module")
def qt_app():
    # Обычная платформа, не offscreen: в offscreen у Qt нет шрифтов, и текст
    # попадает в PDF кривыми — извлекать было бы нечего.
    os.environ.pop("QT_QPA_PLATFORM", None)
    from PySide6.QtGui import QGuiApplication

    yield QGuiApplication.instance() or QGuiApplication([])


def _make_pdf(path, pages):
    from PySide6.QtGui import QFont, QPainter, QPdfWriter

    writer = QPdfWriter(str(path))
    painter = QPainter(writer)
    painter.setFont(QFont("Arial", 14))
    for index, text in enumerate(pages):
        if index:
            writer.newPage()
        if text:
            painter.drawText(400, 800, text)
    painter.end()


def test_pdf_with_cyrillic(tmp_path, qt_app):
    path = tmp_path / "doc.pdf"
    _make_pdf(path, ["Первая страница", PHRASE])
    text, note = extract_text(path)
    assert note is None
    assert text == f"Первая страница\n\n{PHRASE}\n"


def test_pdf_reports_pages_without_text(tmp_path, qt_app):
    path = tmp_path / "mixed.pdf"
    _make_pdf(path, ["Есть текст на странице", ""])
    text, note = extract_text(path)
    assert "Есть текст" in text
    assert note == "Страниц без текста: 1 из 2 — похоже, это сканы"


def test_pdf_without_any_text_is_an_error(tmp_path, qt_app):
    path = tmp_path / "scan.pdf"
    _make_pdf(path, ["", ""])
    with pytest.raises(DocumentError, match="скан"):
        extract_text(path)


def test_broken_file_gives_readable_error(tmp_path):
    path = tmp_path / "broken.docx"
    path.write_bytes(b"this is not a zip archive")
    with pytest.raises(DocumentError, match="не читается"):
        extract_text(path)


def test_clock_parsing():
    from vtekst.audio import parse_clock

    assert parse_clock("5:30") == 330
    assert parse_clock("01:02:03") == 3723
    assert parse_clock("90") == 90
    assert parse_clock(" 1:05,5 ") == 65.5
    assert parse_clock("") is None
    assert parse_clock("5:75") is None  # минут и секунд не бывает больше 59
    assert parse_clock("пять") is None
    assert parse_clock("1:2:3:4") is None
