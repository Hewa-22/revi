"""
Reads the text of scans and photos with Windows' own text recognition (OCR): free, on this PC,
no AI (Stage 7). Windows 11 includes it; it needs the French OCR language, installed here.

The app runs this file as a small separate program, one file at a time:
    python -m app.ocr "C:/.../scan.pdf"
It prints one JSON line: {"status": ..., "text": ..., "pages": ..., "language": ..., "note": ...}
That way the window never freezes, and the PDF library (PyMuPDF) is never used by two threads.

"status"
  ok           readable text was found
  too_little   almost no text (handwriting, drawings...): the page images can be sent to the AI
               instead, after asking you
  unavailable  Windows text recognition cannot be used on this PC (nothing is saved)
  failed       the file itself cannot be read (damaged, password...): kept, never read again
  later        P32: not read now for another reason (the file in use, a sleep, Windows OCR stopping...): nothing
               is saved, and it is read again at the next start
"""
import asyncio
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterator

import pymupdf

from app import extract

# The course material is French.
LANGUAGE = "fr-FR"
# Pages without one big picture are drawn at this resolution before reading.
DPI = 300
# Pictures read as they are (Windows also turns phone photos the right way up).
PICTURE_SUFFIXES = {".png", ".jpg", ".jpeg"}
# Windows refuses bigger pictures: at most this many pixels on each side (it says 10000 here).
MAX_SIDE = 10_000
# P32: MuPDF's errors that say the page itself is broken (its others, like memory, may pass: read again later).
DAMAGED_PAGE = (pymupdf.mupdf.FzErrorFormat, pymupdf.mupdf.FzErrorSyntax, pymupdf.mupdf.FzErrorUnsupported)


@dataclass
class OcrResult:
    """What the OCR read in one file."""

    status: str        # ok, too_little, unavailable, failed, later
    text: str = ""     # with "=== Page N ===" lines for PDFs, like extract.py
    pages: int = 0
    language: str = ""
    note: str = ""     # why, when it is not "ok"


class OcrUnavailable(Exception):
    """Windows text recognition cannot be used (not installed, no language...)."""


def read_file(path: Path, recognize: Callable[[bytes], str] | None = None) -> OcrResult:
    """Read the text of one scanned PDF or one picture. `recognize(picture) -> text`: only the
    tests change it (they never need Windows OCR)."""
    language = ""
    if recognize is None:
        try:
            recognize, language = windows_recognizer(LANGUAGE)
        except OcrUnavailable as error:
            return OcrResult("unavailable", note=str(error))
    try:
        texts = [recognize(picture).strip() for picture in page_pictures(path)]
    except extract.ExtractError as error:
        return OcrResult("failed", note=error.reason)   # P32: the file's own problem
    except Exception as error:
        return OcrResult("later", note=f"{type(error).__name__}: {error}"[:200])

    is_pdf = path.suffix.lower() == ".pdf"
    if is_pdf:
        # The same page lines as extract.py, so long scans are split at pages like other PDFs.
        text = "\n\n".join(f"=== Page {number} ===\n{page_text}" for number, page_text in enumerate(texts, start=1))
    else:
        text = "\n".join(texts)
    # The same rule as for spotting a scan: half of the pages or more almost empty.
    almost_empty = sum(1 for page_text in texts if len("".join(page_text.split())) < extract.MIN_LETTERS_PER_PAGE)
    status = "too_little" if not texts or almost_empty / len(texts) >= 0.5 else "ok"
    return OcrResult(status, text, len(texts), language)


def page_pictures(path: Path) -> Iterator[bytes]:
    """The pages of a file as pictures, one after the other: a picture file as it is, and each
    page of a PDF drawn at page_dpi()."""
    if path.suffix.lower() in PICTURE_SUFFIXES:
        yield path.read_bytes()
        return
    # P32: a file that cannot be opened now (in use, gone) raises OSError here: PyMuPDF would call it damaged.
    with open(path, "rb"):
        pass
    try:
        document = pymupdf.open(path)
    except pymupdf.FileDataError as error:
        raise extract.ExtractError("damaged", str(error)) from error
    with document:
        if document.needs_pass:
            raise extract.ExtractError("password")
        for page in document:
            zoom = page_dpi(page) / 72
            # A very large page (a poster) is drawn smaller, under Windows' limit.
            longest = max(page.rect.width, page.rect.height) * zoom
            if longest > MAX_SIDE - 1:
                zoom *= (MAX_SIDE - 1) / longest
            try:
                picture = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")
            except DAMAGED_PAGE as error:
                raise extract.ExtractError("damaged", str(error)) from error
            yield picture


def page_dpi(page) -> float:
    """A scanned page is one big picture. Drawn at the picture's OWN resolution it is read best:
    drawn bigger (200 or 300 dpi instead of 150), "40 %" was read as "40 0/0". Other pages: DPI."""
    page_area = page.rect.width * page.rect.height
    for picture in page.get_image_info():
        box = pymupdf.Rect(picture["bbox"])
        if page_area and box.width * box.height >= 0.8 * page_area:
            # Pixels per inch of the picture (1 inch = 72 points).
            native = max(picture["width"], picture["height"]) / (max(box.width, box.height) / 72)
            # A very rough picture is made twice as big, so small letters have enough pixels.
            return native * 2 if native < 120 else native
    return DPI


def windows_recognizer(language: str) -> tuple[Callable[[bytes], str], str]:
    """Windows' text recognition for this language (else for your Windows languages).
    Returns (recognize, the language used). Raises OcrUnavailable."""
    try:
        # Only imported here: the rest of the app never needs these Windows parts.
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine
    except ImportError as error:
        raise OcrUnavailable(f"the winrt packages are missing ({error})") from error
    engine = None
    if OcrEngine.is_language_supported(Language(language)):
        engine = OcrEngine.try_create_from_language(Language(language))
    if engine is None:
        engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise OcrUnavailable("no text recognition language is installed in Windows")

    def recognize(picture: bytes) -> str:
        return asyncio.run(_recognize(engine, picture))

    return recognize, engine.recognizer_language.language_tag


async def _recognize(engine, picture: bytes) -> str:
    """Read the text of one picture (PNG or JPEG bytes)."""
    from winrt.windows.graphics.imaging import (
        BitmapAlphaMode,
        BitmapDecoder,
        BitmapPixelFormat,
        BitmapTransform,
        ColorManagementMode,
        ExifOrientationMode,
    )
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    # Windows reads pictures from a "stream": we put the bytes into one in memory.
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(picture)
    await writer.store_async()
    await writer.flush_async()
    writer.detach_stream()
    stream.seek(0)
    try:
        decoder = await BitmapDecoder.create_async(stream)
    except OSError as error:   # P32: not a picture Windows can read (a broken photo): the file's own problem
        raise extract.ExtractError("damaged", str(error)) from error
    transform = BitmapTransform()
    longest = max(decoder.pixel_width, decoder.pixel_height)
    if longest > MAX_SIDE:
        # A huge photo is made smaller first.
        transform.scaled_width = int(decoder.pixel_width * MAX_SIDE / longest)
        transform.scaled_height = int(decoder.pixel_height * MAX_SIDE / longest)
    bitmap = await decoder.get_software_bitmap_async(
        BitmapPixelFormat.BGRA8, BitmapAlphaMode.PREMULTIPLIED, transform,
        ExifOrientationMode.RESPECT_EXIF_ORIENTATION, ColorManagementMode.DO_NOT_COLOR_MANAGE,
    )
    result = await engine.recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines)


def main(arguments: list[str] | None = None) -> int:
    """The small separate program: read one file, print one JSON line."""
    arguments = sys.argv[1:] if arguments is None else arguments
    if len(arguments) != 1:
        print("usage: python -m app.ocr <file>", file=sys.stderr)
        return 2
    try:
        result = read_file(Path(arguments[0]))
    except Exception as error:  # the app must always get an answer
        result = OcrResult("failed", note=f"{type(error).__name__}: {error}"[:200])
    # UTF-8 bytes, so French accents arrive as they are.
    sys.stdout.buffer.write((json.dumps(asdict(result), ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
