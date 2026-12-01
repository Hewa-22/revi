"""
Reads the text of course files on this PC (no AI, free).

Every reader returns an ExtractedText with:
  - the text, with markers that say where each part comes from:
    "=== Page 3 ===" (PDF), "=== Slide 2 ===" (PowerPoint), "## Title" for headings
  - the number of pages or slides, the title written inside the file, its headings
  - scanned = True when the text must come from OCR (scans and photos, Stage 7)
"""
import email
import email.policy
import hashlib
import logging
import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import pymupdf
from bs4 import BeautifulSoup, Comment, NavigableString

# C2f: python-docx and python-pptx are imported where they are used (about 0.2 s of the app's start; the reading
# program reads Word and PowerPoint files, the app itself seldom does).

logger = logging.getLogger(__name__)

# A PDF page with fewer letters than this is "almost empty" (probably a scanned picture).
MIN_LETTERS_PER_PAGE = 30

# Rough rule for French text: about 1 token for every 3.5 characters ("Show text" window).
# The AI estimates use the provider's own numbers (app/ai/provider.py).
CHARS_PER_TOKEN = 3.5

# HTML tags that start a new line (paragraphs, list items, table rows...).
BLOCK_TAGS = [
    "p", "div", "section", "article", "header", "footer", "nav", "aside", "main", "form",
    "ul", "ol", "li", "dl", "dt", "dd", "table", "tr", "pre", "blockquote", "address",
    "figure", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6", "br", "hr",
]

# The "frame" of a web site: what is around the lesson, the same on every page. A web page says
# itself which parts they are, with these tags (or with the "role" it gives a tag):
#   - the menus: <nav> (the site's menu, the tabs, the table of contents, "previous / next")
#   - the site's own <header> and <footer> (its name, the search box, the copyright line)
# The frame is left out of a page's text: when the menu gets a new entry, the lessons did not
# change (on 2026-11-09 two new weeks in a course site's menu made 48 pages look "changed"), and
# the AI does not need the menu. Everything else stays, also notes and notices (<aside>).
MENU_TAGS = ("nav",)
MENU_ROLES = ("navigation", "search")
FRAME_TAGS = ("header", "footer")
FRAME_ROLES = ("banner", "contentinfo")
# A <header> or <footer> inside one of these is part of the lesson (the title block of an article).
LESSON_TAGS = ("main", "article", "section")
# What you never see on a page, so no part of its lesson (the downloader's "lists" too, Q8a: a link in a drawing
# is not a list of files).
HIDDEN_TAGS = ("script", "style", "noscript", "template", "svg", "head")
# P27: code (<pre>) keeps its lines and spaces. While the page is read, its text waits beside the page and this
# mark (with its number) takes its place: nothing else of the page has a NUL character.
CODE_MARK = re.compile("\x00code(\\d+)\x00")


class ExtractError(Exception):
    """The file cannot be read. `reason` is one of: not_found, unsupported, password, damaged."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


@dataclass
class ExtractedText:
    """The text read from one file, and facts about it."""

    kind: str                  # "pdf", "docx", "pptx", "html", "mhtml" or "image"
    text: str
    pages: int | None = None   # PDF pages or PowerPoint slides (Word has no fixed pages)
    title: str = ""            # the title written inside the file, if any
    headings: list[str] = field(default_factory=list)
    scanned: bool = False      # True = the text must come from OCR
    main_heading: str = ""     # web pages: the first <h1>, the page's own title
    ocr: bool = False          # True = the text was read by Windows OCR (Stage 7)
    # Web pages: the length of ALL the visible text, with the site's menus, header and footer
    # (`text` is the lesson only). 0 for the other kinds of files.
    page_chars: int = 0

    @property
    def chars(self) -> int:
        return len(self.text)

    @property
    def tokens(self) -> int:
        return estimate_tokens(len(self.text))

    @property
    def fingerprint(self) -> str:
        return text_fingerprint(self.text)


def with_ocr(result: ExtractedText, ocr_text: str) -> ExtractedText:
    """The same scan, with the text Windows OCR read in it (Stage 7, app/ocr.py)."""
    return replace(result, text=ocr_text, scanned=False, ocr=True)


def estimate_tokens(chars: int) -> int:
    """About how many AI "tokens" a text of this length uses."""
    return math.ceil(chars / CHARS_PER_TOKEN)


def text_fingerprint(text: str) -> str:
    """A fingerprint of the WORDS only: extra spaces and line breaks do not change it.
    Used for web pages: when a page's code changes but its visible text does not,
    the fingerprint stays the same, so nothing is analyzed again for nothing."""
    words_only = " ".join(text.split())
    return hashlib.sha256(words_only.encode("utf-8")).hexdigest()


def extract(path: Path) -> ExtractedText:
    """Read the text of one file. Raises ExtractError if it cannot be read."""
    if not path.is_file():
        raise ExtractError("not_found")
    reader = READERS.get(path.suffix.lower())
    if reader is None:
        raise ExtractError("unsupported")
    try:
        return reader(path)
    except ExtractError:
        raise
    except Exception as error:
        # Each library raises its own kinds of errors for damaged files.
        logger.warning("Could not read %s: %s", path.name, error)
        raise ExtractError("damaged", str(error)) from error


def read_pdf(path: Path) -> ExtractedText:
    """PDF: the text of each page, the table of contents and the title."""
    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise ExtractError("password")
        parts = []
        almost_empty_pages = 0
        for number, page in enumerate(document, start=1):
            # sort=True reads the text from top to bottom, also on slides with columns.
            page_text = page.get_text(sort=True).strip()
            letters = len("".join(page_text.split()))
            if letters < MIN_LETTERS_PER_PAGE:
                almost_empty_pages += 1
            parts.append(f"=== Page {number} ===\n{page_text}")
        headings = [title for _level, title, _page in document.get_toc()]
        title = (document.metadata or {}).get("title") or ""
        page_count = document.page_count

    # Half of the pages or more are almost empty: it is probably a scan.
    scanned = page_count > 0 and almost_empty_pages / page_count >= 0.5
    return ExtractedText("pdf", "\n\n".join(parts), page_count, title.strip(), headings, scanned)


def read_docx(path: Path) -> ExtractedText:
    """Word: paragraphs and tables in their order, headings marked with "##"."""
    import docx
    from docx.text.paragraph import Paragraph

    document = docx.Document(path)
    lines, headings = [], []
    for block in document.iter_inner_content():
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if not text:
                continue
            if _is_heading(block):
                headings.append(text)
                lines.append(f"## {text}")
            else:
                lines.append(text)
        else:
            # A table: one line per row, " | " between cells.
            for row in block.rows:
                lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    title = document.core_properties.title or ""
    return ExtractedText("docx", "\n".join(lines), None, title.strip(), headings)


def _is_heading(paragraph) -> bool:
    """True for a Word paragraph in a heading style ("Heading 1", "Titre 1", "Title"...)."""
    style = paragraph.style
    name = (style.name or "").lower() if style is not None else ""
    return name.startswith(("heading", "titre", "title"))


def read_pptx(path: Path) -> ExtractedText:
    """PowerPoint: for each slide, its title, its texts and tables, and the speaker notes."""
    import pptx

    presentation = pptx.Presentation(path)
    parts, headings = [], []
    for number, slide in enumerate(presentation.slides, start=1):
        lines = []
        title_shape = slide.shapes.title
        title_id = title_shape.shape_id if title_shape is not None else None
        if title_shape is not None and title_shape.has_text_frame:
            title = " ".join(title_shape.text_frame.text.split())
            if title:
                headings.append(title)
                lines.append(f"## {title}")
        for shape in _all_shapes(slide.shapes):
            if shape.shape_id != title_id:
                lines.extend(_shape_lines(shape))
        if slide.has_notes_slide:
            notes_frame = slide.notes_slide.notes_text_frame
            if notes_frame is not None and notes_frame.text.strip():
                lines.append("Notes: " + " ".join(notes_frame.text.split()))
        parts.append(f"=== Slide {number} ===\n" + "\n".join(lines))
    title = presentation.core_properties.title or ""
    return ExtractedText("pptx", "\n\n".join(parts), len(presentation.slides), title.strip(), headings)


def _all_shapes(shapes):
    """All shapes of a slide, also those inside groups."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _all_shapes(shape.shapes)
        else:
            yield shape


def _shape_lines(shape) -> list[str]:
    """The text lines of one shape (text box or table)."""
    lines = []
    if shape.has_text_frame:
        # PowerPoint uses "\v" for a line break inside a paragraph.
        text = shape.text_frame.text.replace("\v", "\n")
        lines.extend(line.strip() for line in text.splitlines() if line.strip())
    if shape.has_table:
        for row in shape.table.rows:
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    return lines


def read_html(path: Path) -> ExtractedText:
    """A web page saved as .html."""
    return html_to_text(path.read_bytes(), None, "html")


def read_mhtml(path: Path) -> ExtractedText:
    """A web page saved as one file (.mhtml), like "Save as... Webpage, single file" in Edge/Chrome.
    Inside, it is built like an e-mail: we take its HTML part."""
    data = path.read_bytes()
    message = email.message_from_bytes(data, policy=email.policy.default)
    for part in message.walk():
        if part.get_content_type() == "text/html":
            html = part.get_payload(decode=True) or b""
            return html_to_text(html, part.get_content_charset(), "mhtml")
    # No HTML part: maybe it is plain HTML with a .mht name.
    return html_to_text(data, None, "mhtml")


def html_to_text(data: bytes, charset: str | None = None, kind: str = "html") -> ExtractedText:
    """The text of a web page's LESSON: what you see, without code, styles and comments, and
    without the site's frame (its menus, its own header and footer: see MENU_TAGS above).
    Also used by the website downloader (Stage 3) to see if a page really changed."""
    # BeautifulSoup finds the encoding by itself (UTF-8, Windows-1252...) when charset is None.
    soup = BeautifulSoup(data, "html.parser", from_encoding=charset)
    title = soup.title.get_text(" ", strip=True) if soup.title else ""

    # 1. Remove what you never see on the page.
    for tag in soup(HIDDEN_TAGS):
        tag.decompose()
    for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
        comment.extract()

    # 2. P27: code (<pre>) keeps its lines and spaces: its text is kept apart, a mark in its place.
    code = []
    for block in soup.find_all("pre"):
        if block.find_parent("pre") is not None:
            continue   # inside another <pre>: part of its text already
        for line_break in block.find_all("br"):
            line_break.replace_with("\n")
        code.append(block.get_text())
        block.clear()
        block.append(f"\x00code{len(code) - 1}\x00")

    # 3. Elsewhere, spaces and line breaks in the page's code mean nothing: one space is enough.
    for text in soup.find_all(string=True):
        if type(text) is NavigableString:
            text.replace_with(re.sub(r"\s+", " ", text))

    # 4. Mark headings: <h2>Évaluation</h2> becomes "## Évaluation".
    headings = []
    main_heading = ""
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        heading = tag.get_text(" ", strip=True)
        if heading:
            headings.append(heading)
            if tag.name == "h1" and not main_heading:
                main_heading = heading
            tag.string = "#" * int(tag.name[1]) + " " + heading

    # 5. A new line after each block, and " | " between table cells.
    for tag in soup.find_all(BLOCK_TAGS):
        tag.insert_after("\n")
    for cell in soup.find_all(["td", "th"]):
        cell.insert_after(" | ")

    # 6. The lesson: the page without the site's frame. The whole page is only measured (the
    #    downloader uses its length to notice pages that are empty without JavaScript).
    whole = _visible_lines(soup, code)
    remove_site_frame(soup)
    lesson = _visible_lines(soup, code)
    if not lesson:
        # Nothing is left: a page that is only a menu. Better its menu than nothing.
        lesson = whole
    elif main_heading and not any(line.startswith("# ") for line in lesson):
        # The page's title was in the site's header: the lesson keeps it as its first line.
        lesson.insert(0, "# " + main_heading)
    return ExtractedText(kind, "\n".join(lesson), 1, title, headings, main_heading=main_heading,
                         page_chars=len("\n".join(whole)))


def _visible_lines(soup, code: list[str] = ()) -> list[str]:
    """The lines of text of a page (or of what is left of it), without empty lines. A code block (P27) comes
    back with its own lines and spaces; a text just before or after it stays on its first or last line, as
    before P27, so the words of the lesson, and its fingerprint, do not change."""
    lines = []
    for raw in soup.get_text().splitlines():
        if "\x00code" not in raw:
            line = " ".join(raw.split()).strip(" |")
            if line:
                lines.append(line)
            continue
        pieces = CODE_MARK.split(raw)        # text, code number, text, code number, text…
        current, spaced = " ".join(pieces[0].split()), pieces[0][-1:].isspace()
        for number, after in zip(pieces[1::2], pieces[2::2]):
            text = code[int(number)]
            block = _code_lines(text)
            if block:
                # A space where the old text had one (any space or line break between two words).
                gap = " " if current and (spaced or text[:1].isspace()) and not block[0][:1].isspace() else ""
                lines.append(current + gap + block[0])
                lines += block[1:-1]
                current = block[-1] if len(block) > 1 else lines.pop()
                spaced = text[-1:].isspace()
            tail = " ".join(after.split())
            if tail:
                current += (" " if current and (spaced or after[:1].isspace()) else "") + tail
            spaced = spaced if not tail else after[-1:].isspace()
        if current.strip(" |"):
            lines.append(current.rstrip())
    return lines


def _code_lines(text: str) -> list[str]:
    """A code block's lines with their spaces, without the empty lines at its start and end."""
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def remove_site_frame(soup) -> None:
    """Take the site's frame out of a page: every menu, and the header and footer of the site
    (not the ones inside the lesson: an article may have a header of its own). Q8a: the downloader uses it too."""
    for tag in soup.find_all(_is_menu):
        if not tag.decomposed:  # not already removed with a menu around it
            tag.decompose()
    for tag in soup.find_all(_is_frame):
        if not tag.decomposed and not _inside_lesson(tag):
            tag.decompose()
    # Links that only jump inside the same page ("Skip to content", "Back to top"), outside the
    # lesson: they are buttons of the frame too.
    for link in soup.find_all("a", href=True):
        if not link.decomposed and link["href"].startswith("#") and not _inside_lesson(link):
            link.decompose()


def _is_menu(tag) -> bool:
    return tag.name in MENU_TAGS or tag.get("role") in MENU_ROLES


def _is_frame(tag) -> bool:
    return tag.name in FRAME_TAGS or tag.get("role") in FRAME_ROLES


def _inside_lesson(tag) -> bool:
    """Is this tag inside the page's main part, an article or a section?"""
    return any(parent.name in LESSON_TAGS or parent.get("role") == "main" for parent in tag.parents)


def read_image(path: Path) -> ExtractedText:
    """A photo or scan: no text here. Windows OCR reads it (app/ocr.py, Stage 7)."""
    return ExtractedText("image", "", 1, "", [], scanned=True)


# Which reader for which file type. Must contain exactly the types the scanner looks for.
READERS = {
    ".pdf": read_pdf,
    ".docx": read_docx,
    ".pptx": read_pptx,
    ".html": read_html,
    ".htm": read_html,
    ".mhtml": read_mhtml,
    ".mht": read_mhtml,
    ".png": read_image,
    ".jpg": read_image,
    ".jpeg": read_image,
}
