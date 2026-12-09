"""
Creates small example course files of every type the app reads, to test it by hand.
The tests use the same files.

Use
    .venv\\Scripts\\python tools\\make_samples.py                  (creates the folder samples\\)
    .venv\\Scripts\\python tools\\make_samples.py "C:/Users/<you>/Documents/Etudes/Exemple"
"""
import sys
from email.message import EmailMessage
from pathlib import Path

import docx
import pptx
import pymupdf

# A few lines of a typical French course.
LESSON = [
    "Chapitre 1 : les limites",
    "Une limite décrit le comportement d'une fonction près d'un point.",
    "Série 3 à rendre le vendredi 20 novembre 2026.",
    "Examen écrit : mardi 15 décembre 2026 (60 % de la note), TP : 40 %.",
]

HTML_PAGE = """<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><title>Planning — Analyse I | HEIA-FR</title>
<style>body { font-family: sans-serif; }</style>
<script>var visits = 1234;</script></head>
<body>
<nav><a href="/">Accueil</a> <a href="/cours">Cours</a></nav>
<h1>Planning du semestre</h1>
<p>Semaine 1 : <b>limites</b> et continuité.</p>
<h2>Évaluation</h2>
<table><tr><th>Partie</th><th>Poids</th></tr><tr><td>Examen</td><td>60 %</td></tr><tr><td>TP</td><td>40 %</td></tr></table>
<p>Examen écrit le <strong>15 décembre 2026</strong>.</p>
<!-- un commentaire invisible -->
</body></html>
"""

MHTML_PAGE = """<html><head><title>Analyse I – Semaine 3</title></head>
<body><h1>Semaine 3 : dérivées</h1><p>Série 3 à rendre le 20 novembre 2026.</p></body></html>
"""


def make_pdf(path: Path) -> None:
    """A 2-page course PDF with a big title, a table of contents and a useless title property."""
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 60), "HEIA-FR · Analyse I", fontsize=10)
    page.insert_text((72, 120), "Introduction aux limites", fontsize=24)
    for number, line in enumerate(LESSON):
        page.insert_text((72, 170 + 20 * number), line, fontsize=11)
    page = document.new_page()
    page.insert_text((72, 72), "Chapitre 2 : la continuité", fontsize=16)
    page.insert_text((72, 100), "Une fonction est continue si son graphe ne fait pas de saut.", fontsize=11)
    document.set_toc([[1, "Chapitre 1 : les limites", 1], [1, "Chapitre 2 : la continuité", 2]])
    # A typical useless title: the app must ignore it.
    document.set_metadata({"title": "Microsoft Word - C1.docx"})
    document.save(path)


def page_picture() -> pymupdf.Pixmap:
    """A picture of a printed page, like a scan or a photo of a sheet."""
    source = pymupdf.open()
    page = source.new_page()
    page.insert_text((72, 100), "Série 4 : dérivées", fontsize=20)
    for number, line in enumerate(LESSON[1:]):
        page.insert_text((72, 140 + 22 * number), line, fontsize=12)
    return page.get_pixmap(dpi=150)


def make_scanned_pdf(path: Path) -> None:
    """A PDF that contains only a picture of the page (no real text): it needs OCR."""
    document = pymupdf.open()
    page = document.new_page()
    page.insert_image(page.rect, pixmap=page_picture())
    document.save(path)


def make_photo(path: Path) -> None:
    """A photo of a sheet (PNG)."""
    page_picture().save(path)


def make_docx(path: Path) -> None:
    """A Word exercise sheet with headings and a table."""
    document = docx.Document()
    document.core_properties.title = "Série 3"
    document.add_heading("Série 3 : limites et continuité", level=1)
    document.add_paragraph("À rendre le vendredi 20 novembre 2026 sur Moodle.")
    document.add_heading("Exercice 1", level=2)
    document.add_paragraph("Calculer la limite de (x² − 1)/(x − 1) quand x tend vers 1.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Exercice"
    table.cell(0, 1).text = "Points"
    table.cell(1, 0).text = "1"
    table.cell(1, 1).text = "4"
    document.save(path)


def make_pptx(path: Path) -> None:
    """Two PowerPoint slides with a title, text and speaker notes."""
    presentation = pptx.Presentation()
    layout = presentation.slide_layouts[1]  # "Title and Content"
    slide = presentation.slides.add_slide(layout)
    slide.shapes.title.text = "TP 2 : intégrales"
    slide.placeholders[1].text = "Calculer l'aire sous une courbe.\nRendre le rapport le 27 novembre 2026."
    slide.notes_slide.notes_text_frame.text = "Montrer un exemple au tableau."
    slide = presentation.slides.add_slide(layout)
    slide.shapes.title.text = "Méthode des rectangles"
    slide.placeholders[1].text = "Diviser l'intervalle en n parties égales."
    presentation.save(path)


def make_html(path: Path) -> None:
    """A saved course web page (with code, styles and a comment that must be ignored)."""
    path.write_text(HTML_PAGE, encoding="utf-8")


def make_mhtml(path: Path) -> None:
    """A web page saved as one file (.mhtml), built like Edge/Chrome do."""
    message = EmailMessage()
    message["Subject"] = "Analyse I – Semaine 3"
    message["Snapshot-Content-Location"] = "https://example.ch/cours/analyse/semaine3.html"
    message.set_content(MHTML_PAGE, subtype="html", cte="quoted-printable")
    message.make_related()
    path.write_bytes(message.as_bytes())


# File name -> how to make it. The names show what the display names do.
SAMPLES = {
    "C1.pdf": make_pdf,                           # -> "Cours 1 – Introduction aux limites"
    "serie3 (1).docx": make_docx,                 # "(1)" removed -> "Série 3 : limites et continuité"
    "TP02_Integrales.pptx": make_pptx,            # -> "TP 2 – Integrales"
    "Planning du cours.html": make_html,
    "Page Moodle enregistree.mhtml": make_mhtml,
    "scan_0001.pdf": make_scanned_pdf,            # scanned: needs OCR (Stage 7)
    "photo_tableau.png": make_photo,
}


def make_all(folder: Path) -> list[Path]:
    """Create all sample files in `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, make in SAMPLES.items():
        path = folder / name
        make(path)
        paths.append(path)
    return paths


if __name__ == "__main__":
    default_folder = Path(__file__).resolve().parent.parent / "samples"
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else default_folder
    for created in make_all(target):
        print("created:", created)
