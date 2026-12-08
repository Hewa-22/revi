"""Checks for display names (guessed for free; the real file is never renamed)."""
import pymupdf
import pytest

from app import db, display_name, scanner
from tools import make_samples

# "parametrize" runs the same test once for each line of examples.


@pytest.mark.parametrize(
    "stem, expected",
    [
        ("C1", "Cours 1"),
        ("C01_Introduction_aux_limites (1)", "Cours 1 – Introduction aux limites"),
        ("serie3 (1)", "Série 3"),
        ("TP-02 - Copie", "TP 2"),
        ("Chap2.Derivees", "Chapitre 2 – Derivees"),
        ("W3_slides", "Semaine 3 – slides"),
        ("rapport final", "Rapport final"),
        ("Copie de cours", "Cours"),
        ("Analyse_c", "Analyse c"),
    ],
)
def test_clean_file_name(stem, expected):
    assert display_name.clean_file_name(stem) == expected


@pytest.mark.parametrize(
    "stem, subject, expected",
    [
        ("ELEC_C1", "Electronique", "Cours 1"),                 # "ELEC" only repeats the subject
        ("ANA_TP3_Integrales", "Analyse", "TP 3 – Integrales"),
        ("Analyse de Fourier", "Analyse", "Analyse de Fourier"),  # a real name: kept as it is
        ("ELEC_C1", "Physique", "ELEC Cours 1"),                 # another subject: "ELEC" is kept
    ],
)
def test_subject_abbreviation_is_removed(stem, subject, expected):
    assert display_name.clean_file_name(stem, subject) == expected


@pytest.mark.parametrize(
    "from_name, title, expected",
    [
        ("Cours 1", "Introduction aux limites", "Cours 1 – Introduction aux limites"),
        ("Cours 1", "Cours 1 : Introduction", "Cours 1 : Introduction"),
        ("Cours 1", "Cours n°1 : Base, appareils", "Cours n°1 : Base, appareils"),
        ("Cours 1", "COURS N° 01 - Base", "COURS N° 01 - Base"),
        ("IMG 2041", "Dérivées partielles", "Dérivées partielles"),
        ("Rapport de laboratoire", "Autre titre", "Rapport de laboratoire"),
        ("Cours 1", "", "Cours 1"),
    ],
)
def test_combine_file_name_and_title(from_name, title, expected):
    assert display_name.combine(from_name, title) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Microsoft Word - C1.docx", ""),
        ("Présentation PowerPoint", ""),
        ("HEIA-FR", ""),
        ("Planning — Analyse I | HEIA-FR", "Planning — Analyse I"),
        ("  Introduction   aux limites ", "Introduction aux limites"),
    ],
)
def test_clean_title(raw, expected):
    assert display_name.clean_title(raw) == expected


def test_big_title_on_first_page_skips_the_school_name(tmp_path):
    path = tmp_path / "C1.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 60), "HEIA-FR", fontsize=30)
    page.insert_text((72, 120), "Introduction aux limites", fontsize=24)
    for number in range(5):
        page.insert_text((72, 170 + 20 * number), f"Ligne de texte normal {number}", fontsize=11)
    document.save(path)
    assert display_name.guess_display_name(path) == "Cours 1 – Introduction aux limites"


def test_title_page_with_a_two_line_title(tmp_path):
    # Built like a real slide course: the first page has a big 2-line title, an author line,
    # and the next pages use big slide text too. File name "ELEC_C1" in the subject Electronique.
    path = tmp_path / "ELEC_C1.pdf"
    document = pymupdf.open()
    page = document.new_page(width=720, height=540)
    page.insert_text((60, 400), "Cours n°1 : Base, appareils", fontsize=26)
    page.insert_text((60, 431), "et composants", fontsize=26)
    page.insert_text((60, 518), "Damien Nguyen | 22.09.2026 | API", fontsize=10)
    for number in range(3):
        slide = document.new_page(width=720, height=540)
        slide.insert_text((60, 80), f"Partie {number + 1}", fontsize=28)
        for line in range(6):
            slide.insert_text((60, 140 + 40 * line), "Texte de la diapositive, assez long.", fontsize=22)
    document.save(path)
    assert display_name.guess_display_name(path, "Electronique") == "Cours n°1 : Base, appareils et composants"


@pytest.mark.parametrize(
    "file_name, expected",
    [
        ("C1.pdf", "Cours 1 – Introduction aux limites"),
        ("serie3 (1).docx", "Série 3 : limites et continuité"),
        ("TP02_Integrales.pptx", "TP 2 – Integrales"),
        ("scan_0001.pdf", "Scan 0001"),
    ],
)
def test_sample_files_get_readable_names(tmp_path, file_name, expected):
    path = tmp_path / file_name
    make_samples.SAMPLES[file_name](path)
    assert display_name.guess_display_name(path) == expected


@pytest.mark.parametrize(
    "part, expected",
    [
        ("a05", "A05"),
        ("echeances", "Echéances"),
        ("tp01", "TP 1"),
        ("tp05-1", "TP 5-1"),  # a "-" between digits stays
        ("client-server", "Client server"),
        ("generalites", "Généralités"),
        ("c03-introduction", "Cours 3 – introduction"),
    ],
)
def test_clean_address_part(part, expected):
    assert display_name.clean_address_part(part) == expected


def site_page(title: str, heading: str = "") -> str:
    """A page of a course site: every <title> ends with the site's name."""
    h1 = f"<h1>{heading}</h1>" if heading else ""
    return f"<html><head><title>{title} - Cours ISC</title></head><body>{h1}<p>Texte.</p></body></html>"


def test_downloaded_pages_get_names_that_differ(tmp_path):
    # Built like the real course site: most pages are "index.html", each in its own folder,
    # and some pages share the same main heading.
    pages = {
        "index.html": site_page("Accueil", "Accueil"),
        "a01/index.html": site_page("Informations générales", "Informations générales"),
        "a02/index.html": site_page("Informations générales", "Informations générales"),
        "a01/arpanet/index.html": site_page("ARPANET", "ARPANET"),
        "a01/tp01/index.html": site_page("Travail pratique", "Travail pratique"),
        "a02/tp02/index.html": site_page("Travail pratique", "Travail pratique"),
        "a03/code-style/index.html": site_page("Code style", "Code style"),
        "a05/code-style/index.html": site_page("Code style", "Code style"),
        "echeances.html": site_page("Échéances du semestre"),  # no main heading
    }
    site = tmp_path / "Technologie Internet" / "Site web"
    for rel_path, html in pages.items():
        path = site / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")

    conn = db.connect(":memory:")
    display_name.refresh_auto_names(conn, tmp_path, scanner.scan(conn, tmp_path).moved)
    names = {row["rel_path"].split("Site web/", 1)[1]: row["display_name"] for row in db.list_files(conn)}
    assert names == {
        "index.html": "Accueil",                          # its own main heading
        "a01/index.html": "A01",                          # heading shared by 2 pages -> its address
        "a02/index.html": "A02",
        "a01/arpanet/index.html": "ARPANET",
        "a01/tp01/index.html": "TP 1",
        "a02/tp02/index.html": "TP 2",
        "a03/code-style/index.html": "A03 › Code style",  # address end shared too -> more of it
        "a05/code-style/index.html": "A05 › Code style",
        "echeances.html": "Echéances",                    # no heading -> address, accents put back
    }


def test_start_page_without_heading_uses_its_title_without_the_site_name(tmp_path):
    site = tmp_path / "Web" / "Site web"
    (site / "a01").mkdir(parents=True)
    (site / "index.html").write_text(site_page("Accueil"), encoding="utf-8")
    (site / "a01" / "index.html").write_text(site_page("Semaine 1", "Semaine 1"), encoding="utf-8")
    names = display_name.site_page_names(tmp_path, ["Web/Site web/index.html", "Web/Site web/a01/index.html"])
    assert names == {"Web/Site web/index.html": "Accueil", "Web/Site web/a01/index.html": "Semaine 1"}


def test_names_are_saved_and_your_name_wins(tmp_path, monkeypatch):
    (tmp_path / "Analyse").mkdir()
    make_samples.make_pdf(tmp_path / "Analyse" / "C1.pdf")
    conn = db.connect(":memory:")
    result = scanner.scan(conn, tmp_path)
    assert display_name.refresh_auto_names(conn, tmp_path, result.moved) == 1
    row = db.list_files(conn)[0]
    assert row["display_name"] == "Cours 1 – Introduction aux limites"

    # Nothing changed: the name is not guessed a second time.
    assert display_name.refresh_auto_names(conn, tmp_path, []) == 0

    # Better guessing rules (a new GUESS_VERSION): every name is guessed again.
    monkeypatch.setattr(display_name, "GUESS_VERSION", display_name.GUESS_VERSION + 1)
    assert display_name.refresh_auto_names(conn, tmp_path, []) == 1

    # Your own name wins, and the real file keeps its name.
    db.set_manual_name(conn, row["id"], "Limites (cours de M. Dupont)")
    assert db.list_files(conn)[0]["display_name"] == "Limites (cours de M. Dupont)"
    assert (tmp_path / "Analyse" / "C1.pdf").exists()

    # An empty name means: the automatic name again.
    db.set_manual_name(conn, row["id"], "   ")
    assert db.list_files(conn)[0]["display_name"] == "Cours 1 – Introduction aux limites"


def test_renamed_file_gets_a_new_guess_but_keeps_your_name(tmp_path):
    (tmp_path / "Analyse").mkdir()
    (tmp_path / "Analyse" / "C1.pdf").write_bytes(b"not really a pdf")
    conn = db.connect(":memory:")
    display_name.refresh_auto_names(conn, tmp_path, scanner.scan(conn, tmp_path).moved)
    assert db.list_files(conn)[0]["display_name"] == "Cours 1"

    (tmp_path / "Analyse" / "C1.pdf").rename(tmp_path / "Analyse" / "TP3.pdf")
    display_name.refresh_auto_names(conn, tmp_path, scanner.scan(conn, tmp_path).moved)
    assert db.list_files(conn)[0]["display_name"] == "TP 3"

    db.set_manual_name(conn, db.list_files(conn)[0]["id"], "Mon TP")
    (tmp_path / "Analyse" / "TP3.pdf").rename(tmp_path / "Analyse" / "TP3 final.pdf")
    display_name.refresh_auto_names(conn, tmp_path, scanner.scan(conn, tmp_path).moved)
    assert db.list_files(conn)[0]["display_name"] == "Mon TP"


@pytest.mark.parametrize(
    "stem, expected",
    [
        ("semaine-4-a0d7a061", "semaine-4"),                  # K22: the site's old ending
        ("semaine-4_Rb0UahkZSv", "semaine-4"),                # and its new one
        ("01-introduction-handout_zjR5UmL0oM", "01-introduction-handout"),
        ("TP1_Exercice2", "TP1_Exercice2"),                   # a word and its number
        ("Cours_JavaScript", "Cours_JavaScript"),
        ("rapport_deadbeef", "rapport_deadbeef"),             # no digit
        ("lab_20261120", "lab_20261120"),                     # a date
        ("notes_TCPIP", "notes_TCPIP"),
    ],
)
def test_a_websites_random_ending_is_left_out(stem, expected):
    assert display_name.without_random_ending(stem) == expected


def test_a_folder_of_random_endings_loses_those_without_a_digit_too(tmp_path):
    folder = "Web/Site web/files"
    shapes = display_name.random_shapes([f"{folder}/semaine-4_Rb0UahkZSv.pdf", f"{folder}/semaine-2_4C4G7GIvDT.pdf",
                                         f"{folder}/09-routage-handout-979edb93.pdf", f"{folder}/semaine-4-a0d7a061.pdf"])
    assert shapes == {folder: {("_", 10, "mixed"), ("-", 8, "hex")}}
    assert display_name.without_random_ending("semaine-1_erOJDzZTNw", shapes[folder]) == "semaine-1"
    assert display_name.without_random_ending("13-http-handout-93010937", shapes[folder]) == "13-http-handout"
    assert display_name.without_random_ending("13-http-handout-93010937") == "13-http-handout-93010937"
    assert display_name.without_random_ending("Cours_JavaScript", shapes[folder]) == "Cours_JavaScript"
    path = tmp_path / "semaine-4_Rb0UahkZSv.pdf"
    make_samples.make_pdf(path)
    name = display_name.guess_display_name(path, "Web", shapes[folder])
    assert name.startswith("Semaine 4") and "Rb0" not in name
