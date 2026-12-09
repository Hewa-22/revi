"""Checks for reading text from files (no AI, no internet)."""
import pymupdf
import pytest

from app import extract, scanner
from tools import make_samples


def test_every_type_the_scanner_finds_can_be_read():
    assert set(extract.READERS) == scanner.SUPPORTED_EXTENSIONS


def test_pdf(tmp_path):
    path = tmp_path / "C1.pdf"
    make_samples.make_pdf(path)
    result = extract.extract(path)
    assert result.kind == "pdf" and result.pages == 2
    assert "=== Page 1 ===" in result.text and "=== Page 2 ===" in result.text
    assert "Série 3 à rendre le vendredi 20 novembre 2026." in result.text
    assert result.headings == ["Chapitre 1 : les limites", "Chapitre 2 : la continuité"]
    assert not result.scanned
    assert result.tokens > 0


def test_scanned_pdf_and_photo_need_ocr(tmp_path):
    scan = tmp_path / "scan.pdf"
    make_samples.make_scanned_pdf(scan)
    assert extract.extract(scan).scanned

    photo = tmp_path / "photo.png"
    make_samples.make_photo(photo)
    result = extract.extract(photo)
    assert result.kind == "image" and result.scanned and result.text == ""


def test_password_protected_pdf(tmp_path):
    path = tmp_path / "secret.pdf"
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "secret")
    document.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="user", owner_pw="owner")
    with pytest.raises(extract.ExtractError) as error:
        extract.extract(path)
    assert error.value.reason == "password"


def test_damaged_and_missing_files(tmp_path):
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"this is not a pdf")
    with pytest.raises(extract.ExtractError) as error:
        extract.extract(broken)
    assert error.value.reason == "damaged"

    with pytest.raises(extract.ExtractError) as error:
        extract.extract(tmp_path / "nothing.pdf")
    assert error.value.reason == "not_found"


def test_word(tmp_path):
    path = tmp_path / "serie3.docx"
    make_samples.make_docx(path)
    result = extract.extract(path)
    assert "## Série 3 : limites et continuité" in result.text
    assert "À rendre le vendredi 20 novembre 2026 sur Moodle." in result.text
    assert "Exercice | Points" in result.text
    assert result.headings[0] == "Série 3 : limites et continuité"


def test_powerpoint(tmp_path):
    path = tmp_path / "TP02.pptx"
    make_samples.make_pptx(path)
    result = extract.extract(path)
    assert result.pages == 2
    assert "=== Slide 1 ===" in result.text and "## TP 2 : intégrales" in result.text
    assert "Rendre le rapport le 27 novembre 2026." in result.text
    assert "Notes: Montrer un exemple au tableau." in result.text
    assert result.headings == ["TP 2 : intégrales", "Méthode des rectangles"]


def test_web_page_keeps_only_the_visible_text(tmp_path):
    path = tmp_path / "planning.html"
    make_samples.make_html(path)
    result = extract.extract(path)
    assert result.title == "Planning — Analyse I | HEIA-FR"
    assert "# Planning du semestre" in result.text
    # Bold words stay inside their sentence.
    assert "Semaine 1 : limites et continuité." in result.text
    assert "Examen | 60 %" in result.text
    # Code, styles and comments are not visible text.
    for hidden in ("visits", "font-family", "commentaire"):
        assert hidden not in result.text


# A page of a course site, as site builders write them: the site's frame (a "skip" link, the
# header with a search box, the menu, the table of contents, the footer) around the lesson.
SITE_PAGE = """<html><head><title>DNS - Cours</title></head><body>
<div><a href="#dns">Aller au contenu</a></div>
<header><span>Technologies Internet</span><div role="search">Rechercher</div></header>
<nav><ul><li>A01</li><li>A02</li>{menu}</ul></nav>
<main>
  <div class="sidebar"><nav><a href="#exemple">Table des matières</a></nav></div>
  <article><h1 id="dns">DNS</h1><p>{lesson}</p>
  <aside>Attention : examen le 16 novembre.</aside>
  <p>Voir <a href="#exemple">l'exemple plus bas</a>.</p></article>
</main>
<footer>Copyright 2026 HEIA-FR</footer></body></html>"""


def site_page(menu: str = "", lesson: str = "Le DNS traduit les noms.") -> bytes:
    return SITE_PAGE.format(menu=menu, lesson=lesson).encode("utf-8")


def test_a_web_page_gives_its_lesson_without_the_sites_frame():
    result = extract.html_to_text(site_page())
    # The lesson, with its notice box and its own links.
    assert result.text.splitlines() == [
        "# DNS", "Le DNS traduit les noms.", "Attention : examen le 16 novembre.", "Voir l'exemple plus bas."]
    for frame in ("Aller au contenu", "Technologies Internet", "Rechercher", "A01", "Table des matières", "Copyright"):
        assert frame not in result.text
    # The whole page is still measured, and the title and headings are still found.
    assert result.page_chars > result.chars
    assert (result.title, result.main_heading, result.headings) == ("DNS - Cours", "DNS", ["DNS"])


def test_a_new_entry_in_the_menu_does_not_change_the_lesson():
    # The bug of 2026-11-09: two new weeks in the menu made 48 pages look "changed".
    before = extract.html_to_text(site_page())
    after = extract.html_to_text(site_page(menu="<li>A09</li><li>A10</li>"))
    assert after.fingerprint == before.fingerprint and after.page_chars > before.page_chars
    changed = extract.html_to_text(site_page(lesson="Le DNS traduit les noms de domaine."))
    assert changed.fingerprint != before.fingerprint  # a real change of the lesson


def test_what_is_inside_the_lesson_stays_even_a_header():
    # An article may have a header and a footer of its own: they are part of the lesson.
    page = ("<body><header>Mon site</header><article><header><h1>Série 3</h1><p>À rendre le 20 novembre.</p>"
            "</header><p>Exercice 1.</p><footer>Auteur : le professeur</footer></article><footer>Contact</footer></body>")
    assert extract.html_to_text(page.encode()).text.splitlines() == [
        "# Série 3", "À rendre le 20 novembre.", "Exercice 1.", "Auteur : le professeur"]
    # The same with "role" instead of the tags (older site builders).
    page = ('<div role="banner">Mon site</div><div role="navigation">Menu</div>'
            '<div role="main"><div role="contentinfo">Mis à jour le 3 mai</div><p>Leçon.</p></div>'
            '<div role="contentinfo">Contact</div>')
    assert extract.html_to_text(page.encode()).text.splitlines() == ["Mis à jour le 3 mai", "Leçon."]


def test_a_title_in_the_sites_header_and_a_page_that_is_only_a_menu():
    # The page's title was in the header that is left out: the lesson keeps it.
    page = "<body><header><h1>Chapitre 2</h1></header><div><p>Texte du chapitre.</p></div></body>"
    assert extract.html_to_text(page.encode()).text == "# Chapitre 2\nTexte du chapitre."
    # Nothing but a menu: better the menu than an empty text.
    page = '<body><nav><a href="c1.html">Chapitre 1</a> <a href="c2.html">Chapitre 2</a></nav></body>'
    assert extract.html_to_text(page.encode()).text == "Chapitre 1 Chapitre 2"


def test_saved_web_page_mhtml(tmp_path):
    path = tmp_path / "page.mhtml"
    make_samples.make_mhtml(path)
    result = extract.extract(path)
    assert result.kind == "mhtml"
    assert "Série 3 à rendre le 20 novembre 2026." in result.text


def test_mhtml_without_charset_is_still_read(tmp_path):
    # Chrome writes "Content-Type: text/html" without saying the encoding.
    raw = (
        'MIME-Version: 1.0\r\nContent-Type: multipart/related; type="text/html"; boundary="B"\r\n\r\n'
        "--B\r\nContent-Type: text/html\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n"
        "<html><body><p>Examen le 15 d=C3=A9cembre</p></body></html>\r\n--B--\r\n"
    )
    path = tmp_path / "chrome.mhtml"
    path.write_bytes(raw.encode("ascii"))
    assert "Examen le 15 décembre" in extract.extract(path).text


def test_fingerprint_ignores_spaces_but_not_words():
    fingerprint = extract.text_fingerprint("Examen le 15 décembre")
    assert fingerprint == extract.text_fingerprint("  Examen   le\n15 décembre ")
    assert fingerprint != extract.text_fingerprint("Examen le 16 décembre")


def test_same_visible_text_gives_the_same_fingerprint(tmp_path):
    # Different code, different script, same visible words -> same fingerprint.
    one = tmp_path / "one.html"
    two = tmp_path / "two.html"
    one.write_text("<p>Examen le <b>15 décembre</b></p><script>var n = 1;</script>", encoding="utf-8")
    two.write_text("<div>\n  <p>Examen le\n <b>15 décembre</b></p>\n<script>var n = 2;</script></div>", encoding="utf-8")
    assert extract.extract(one).fingerprint == extract.extract(two).fingerprint
