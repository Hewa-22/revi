"""
O16 (stage 3): the small program that reads the text of course files, so that PyMuPDF (and the other readers) never
run in the app's own threads: the window never waits for a big file (about 2 s for 500,000 characters). The app runs
it in the background (app/reading.py), like the OCR (app/ocr.py):
    python -m app.read
It reads ONE request (a JSON line) from stdin and prints ONE JSON line:
    {"files": ["C:/.../a.pdf", ...]}   ->  {"files": [{"status": "ok", "text": ..., "scanned": false}, ...]}
                                           (a file that cannot be read: {"status": "failed", "reason": ..., "detail": ...})
    {"images": {"file": ..., "folder": ..., "limit": 10}}  ->  {"names": ["page-01.png", ...], "pages": 12}
    (Q5: with "pages": [4, 5, 6], only those pages: page-04.png, page-05.png, page-06.png)
    a request that could not be done   ->  {"error": "why"}
"""
import json
import sys
from pathlib import Path

import pymupdf

from app import extract

# The image fallback (a scan Windows OCR could not read): the long side of a page image in pixels (Claude makes
# bigger pictures smaller anyway).
IMAGE_SIDE = 1568


def read_files(paths: list[str]) -> list[dict]:
    """The text of each file, in the same order (a scan: scanned is true, its text comes from OCR)."""
    answers = []
    for name in paths:
        try:
            result = extract.extract(Path(name))
        except extract.ExtractError as error:
            answers.append({"status": "failed", "reason": error.reason, "detail": str(error)[:200]})
        except OSError as error:
            answers.append({"status": "failed", "reason": "unreadable", "detail": str(error)[:200]})
        else:
            answers.append({"status": "ok", "text": result.text, "scanned": result.scanned})
    return answers


def save_page_images(path: Path, folder: Path, limit: int, pages: list[int] | None = None) -> tuple[list[str], int]:
    """Save the first `limit` pages of a PDF (or a photo) as page-01.png, page-02.png... (Q5: or the `pages` asked,
    at most `limit`, each named by its own number). Returns (the picture names, the number of pages of the file)."""
    names = []
    # PyMuPDF opens photos too, as a document of one page.
    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise extract.ExtractError("password")
        wanted = [number for number in pages if 1 <= number <= document.page_count] if pages else \
            list(range(1, document.page_count + 1))
        for number in wanted[:limit]:
            page = document[number - 1]
            zoom = IMAGE_SIDE / max(page.rect.width, page.rect.height)
            name = f"page-{number:02d}.png"
            page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).save(str(folder / name))
            names.append(name)
        return names, document.page_count


def answer(request: dict) -> dict:
    """The answer to one request; never raises (the app must always get an answer)."""
    try:
        if "images" in request:
            images = request["images"]
            names, pages = save_page_images(Path(images["file"]), Path(images["folder"]), int(images["limit"]),
                                            [int(number) for number in images.get("pages") or []])
            return {"names": names, "pages": pages}
        return {"files": read_files([str(name) for name in request.get("files", [])])}
    except extract.ExtractError as error:
        return {"error": str(error)[:300]}
    except Exception as error:
        return {"error": f"{type(error).__name__}: {error}"[:300]}


def main() -> int:
    """The small separate program: one request on stdin, one JSON line on stdout (UTF-8: French accents as they are)."""
    try:
        request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except ValueError as error:
        result = {"error": f"the request was not JSON: {error}"[:300]}
    else:
        result = answer(request if isinstance(request, dict) else {})
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
