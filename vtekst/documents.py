"""Gets the text out of documents: PDF, Word, PowerPoint, Excel and others."""

from __future__ import annotations

import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from .i18n import T

AUDIO_EXTENSIONS = {
    ".mp3", ".wav", ".m4a", ".ogg", ".oga", ".opus", ".flac", ".aac", ".wma",
    ".amr", ".aiff", ".aif", ".mka", ".ac3", ".3ga", ".caf",
}
VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v", ".mpg",
    ".mpeg", ".ts", ".mts", ".m2ts", ".3gp", ".vob", ".ogv",
}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".csv", ".tsv", ".log", ".json", ".xml", ".ini", ".yaml",
    ".yml", ".srt", ".vtt", ".tex",
}
DOCUMENT_EXTENSIONS = TEXT_EXTENSIONS | {
    ".pdf", ".docx", ".pptx", ".xlsx", ".xlsm", ".rtf", ".odt", ".html", ".htm",
    ".fb2", ".epub",
}
MEDIA_EXTENSIONS = AUDIO_EXTENSIONS | VIDEO_EXTENSIONS
SUPPORTED_EXTENSIONS = MEDIA_EXTENSIONS | DOCUMENT_EXTENSIONS

_OLD_OFFICE = {".doc": ".docx", ".xls": ".xlsx", ".ppt": ".pptx"}
_IMAGES = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".heic"}


class DocumentError(RuntimeError):
    """No text could be taken from the file; the message is shown to the user."""


def kind_of(path: str | Path) -> str | None:
    """Returns "audio", "video", "document" or None if this type of file is not supported."""
    suffix = Path(path).suffix.lower()
    if suffix in AUDIO_EXTENSIONS:
        return "audio"
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    if suffix in DOCUMENT_EXTENSIONS:
        return "document"
    return None


def why_unsupported(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in _OLD_OFFICE:
        return T(
            f"Старый формат {suffix} не поддерживается. Откройте файл в офисной "
            f"программе и сохраните как {_OLD_OFFICE[suffix]}",
            f"The old format {suffix} is not supported. Open the file in an office "
            f"program and save it as {_OLD_OFFICE[suffix]}",
        )
    if suffix in _IMAGES:
        return T(
            "Картинки и сканы пока не поддерживаются: в них нет готового текста",
            "Pictures and scans are not supported yet: there is no ready text in them",
        )
    if not suffix:
        return T("Файлы без расширения не поддерживаются", "Files without an extension are not supported")
    return T(f"Формат {suffix} не поддерживается", f"The format {suffix} is not supported")


def extract_text(path: str | Path) -> tuple[str, str | None]:
    """Returns (text, note). There is a note if the text is not complete."""
    path = Path(path)
    suffix = path.suffix.lower()
    readers = {
        ".pdf": _pdf,
        ".docx": _docx,
        ".pptx": _pptx,
        ".xlsx": _xlsx,
        ".xlsm": _xlsx,
        ".rtf": _rtf,
        ".odt": _odt,
        ".html": _html_file,
        ".htm": _html_file,
        ".fb2": _fb2,
        ".epub": _epub,
    }
    try:
        if suffix in readers:
            text, note = readers[suffix](path)
        elif suffix in TEXT_EXTENSIONS:
            text, note = _decode(path.read_bytes()), None
        else:
            raise DocumentError(why_unsupported(path))
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError(T(
            f"Файл не читается: возможно, он повреждён ({exc})",
            f"The file cannot be read: it may be damaged ({exc})",
        )) from exc
    return _tidy(text), note


def _tidy(text: str) -> str:
    """Removes trailing spaces and extra empty lines."""
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out: list[str] = []
    blank = 0
    for line in lines:
        blank = blank + 1 if not line else 0
        if blank <= 2:
            out.append(line)
    return "\n".join(out).strip() + "\n"


def _decode(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    from charset_normalizer import from_bytes

    best = from_bytes(data).best()
    if best is not None:
        return str(best)
    return data.decode("cp1251", errors="replace")


# --------------------------------------------------------------------------- #
# The formats, one by one
# --------------------------------------------------------------------------- #


def _pdf(path: Path) -> tuple[str, str | None]:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise DocumentError(T(
                "PDF защищён паролем — снимите защиту и попробуйте снова",
                "The PDF has a password: remove it and try again",
            )) from exc
        raise
    pages: list[str] = []
    empty = 0
    try:
        for index in range(len(pdf)):
            page = pdf[index]
            textpage = page.get_textpage()
            text = textpage.get_text_bounded().strip()
            textpage.close()
            page.close()
            if len(text) < 10:
                empty += 1
            pages.append(text)
    finally:
        pdf.close()
    if not pages:
        raise DocumentError(T("В PDF нет страниц", "The PDF has no pages"))
    if empty == len(pages):
        raise DocumentError(T(
            "В этом PDF нет текста — похоже, это скан. Сканы пока не поддерживаются",
            "This PDF has no text: it looks like a scan. Scans are not supported yet",
        ))
    note = None
    if empty:
        note = T(
            f"Страниц без текста: {empty} из {len(pages)} — похоже, это сканы",
            f"Pages without text: {empty} of {len(pages)}, they look like scans",
        )
    return "\n\n".join(p for p in pages if p), note


def _docx(path: Path) -> tuple[str, str | None]:
    from docx import Document
    from docx.table import Table

    blocks: list[str] = []
    for item in Document(str(path)).iter_inner_content():
        if isinstance(item, Table):
            blocks.append(_docx_table(item))
        else:
            blocks.append(item.text)
    return "\n".join(blocks), None


def _docx_table(table) -> str:
    rows = []
    for row in table.rows:
        cells: list[str] = []
        seen = set()
        for cell in row.cells:  # merged cells come up several times
            if id(cell._tc) in seen:
                continue
            seen.add(id(cell._tc))
            cells.append(" ".join(cell.text.split()))
        rows.append("\t".join(cells))
    return "\n".join(rows)


def _pptx(path: Path) -> tuple[str, str | None]:
    from pptx import Presentation

    def shape_text(shape) -> list[str]:
        if shape.shape_type == 6:  # a group of shapes
            return [t for inner in shape.shapes for t in shape_text(inner)]
        if getattr(shape, "has_table", False) and shape.has_table:
            return [
                "\t".join(" ".join(c.text.split()) for c in row.cells)
                for row in shape.table.rows
            ]
        if shape.has_text_frame and shape.text_frame.text.strip():
            return [shape.text_frame.text]
        return []

    slides: list[str] = []
    for number, slide in enumerate(Presentation(str(path)).slides, start=1):
        parts = [t for shape in slide.shapes for t in shape_text(shape)]
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append(T("Заметки", "Notes") + f": {notes}")
        slides.append(T("Слайд", "Slide") + f" {number}\n" + "\n".join(parts))
    return "\n\n".join(slides), None


def _xlsx(path: Path) -> tuple[str, str | None]:
    from openpyxl import load_workbook

    book = load_workbook(str(path), read_only=True, data_only=True)
    sheets: list[str] = []
    try:
        for sheet in book.worksheets:
            rows: list[str] = []
            for row in sheet.iter_rows(values_only=True):
                cells = ["" if value is None else str(value) for value in row]
                while cells and not cells[-1]:
                    cells.pop()
                if cells:
                    rows.append("\t".join(cells))
            if rows:
                sheets.append(T("Лист", "Sheet") + f": {sheet.title}\n" + "\n".join(rows))
    finally:
        book.close()
    return "\n\n".join(sheets), None


def _rtf(path: Path) -> tuple[str, str | None]:
    from striprtf.striprtf import rtf_to_text

    raw = path.read_bytes().decode("latin-1")
    return rtf_to_text(raw, errors="ignore"), None


_ODF_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


def _odt(path: Path) -> tuple[str, str | None]:
    with zipfile.ZipFile(path) as archive:
        root = ElementTree.fromstring(archive.read("content.xml"))

    def inline(node) -> str:
        parts = [node.text or ""]
        for child in node:
            tag = child.tag.replace(_ODF_TEXT, "")
            if tag == "s":
                parts.append(" " * int(child.get(f"{_ODF_TEXT}c", "1")))
            elif tag == "tab":
                parts.append("\t")
            elif tag == "line-break":
                parts.append("\n")
            else:
                parts.append(inline(child))
            parts.append(child.tail or "")
        return "".join(parts)

    paragraphs = [
        inline(node)
        for node in root.iter()
        if node.tag in (f"{_ODF_TEXT}p", f"{_ODF_TEXT}h")
    ]
    return "\n".join(paragraphs), None


class _HtmlText(HTMLParser):
    _SKIP = {"script", "style", "head", "noscript", "template", "svg"}
    _BLOCK = {
        "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section",
        "article", "blockquote", "pre", "table", "ul", "ol", "dd", "dt", "header",
        "footer", "title",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _html_to_text(markup: str) -> str:
    parser = _HtmlText()
    parser.feed(markup)
    parser.close()
    lines = [" ".join(line.split()) for line in "".join(parser.parts).split("\n")]
    return "\n".join(line for line in lines if line)


def _html_file(path: Path) -> tuple[str, str | None]:
    return _html_to_text(_decode(path.read_bytes())), None


def _fb2(path: Path) -> tuple[str, str | None]:
    root = ElementTree.fromstring(path.read_bytes())

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    lines: list[str] = []
    for body in (node for node in root if local(node.tag) == "body"):
        for node in body.iter():
            name = local(node.tag)
            if name in ("p", "v", "subtitle", "text-author"):
                lines.append(" ".join("".join(node.itertext()).split()))
            elif name in ("empty-line", "title", "section"):
                lines.append("")
    return "\n".join(lines), None


def _epub(path: Path) -> tuple[str, str | None]:
    with zipfile.ZipFile(path) as archive:
        container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
        opf_path = next(
            node.get("full-path") for node in container.iter() if node.tag.endswith("rootfile")
        )
        opf = ElementTree.fromstring(archive.read(opf_path))
        base = opf_path.rsplit("/", 1)[0] + "/" if "/" in opf_path else ""
        items = {
            node.get("id"): node.get("href")
            for node in opf.iter()
            if node.tag.endswith("}item")
        }
        chapters: list[str] = []
        for node in opf.iter():
            if node.tag.endswith("}itemref"):
                href = items.get(node.get("idref"))
                if not href:
                    continue
                try:
                    data = archive.read(base + href.split("#")[0])
                except KeyError:
                    continue
                text = _html_to_text(_decode(data))
                if text:
                    chapters.append(text)
    if not chapters:
        raise DocumentError(T("В книге не нашлось текста", "There is no text in the book"))
    return "\n\n".join(chapters), None
