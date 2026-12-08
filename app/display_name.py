"""
Display names: a clean, readable name shown in the app instead of the file name.
The real file is NEVER renamed. You can always change the display name by hand.

Which name is shown (the first one that exists):
  1. the name you typed yourself
  2. (from Stage 4) the clean title the AI finds during its normal analysis (no extra call)
  3. the free guess made here, on your PC
  4. the cleaned file name

How the free guess works for normal files:
  - K22: leave out the random ending a website adds to its file names ("semaine-4_Rb0UahkZSv" -> "semaine-4")
  - clean the file name: "ELEC_C01 (1)" in the subject Electronique -> "Cours 1"
  - find the title inside the document: the big text on the first page of a PDF,
    the PDF's title property, the first slide's title, the first heading...
  - combine both: "Cours 1" + "Introduction aux limites" -> "Cours 1 – Introduction aux limites"

Downloaded web pages (in "<subject>/Site web/") are named together, one site at a time,
because many of them are saved as "index.html" and each page needs a name of its own:
  1. the page's main heading (h1), if no other page of the site has the same one
  2. else its web address: "a05" -> "A05", "echeances" -> "Echéances", "tp01" -> "TP 1"
     (more of the address if needed: "A03 › Code style")
  3. else its <title>, without the site's name that every title repeats
"""
import logging
import os
import re
import sqlite3
import unicodedata
from collections import Counter
from pathlib import Path, PurePosixPath

import pymupdf

from app import extract
from app.web.crawler import SITE_FOLDER

logger = logging.getLogger(__name__)

# Change this number when the guessing rules improve: all names are then guessed again.
# 5: K22, without a website's random endings.
GUESS_VERSION = 5

# Short words used in file names, and their meaning. Only used when a number follows:
# "C1", "TP-02", "serie3", "Chap2", "W3".
ABBREVIATIONS = {
    "c": "Cours", "cours": "Cours",
    "tp": "TP", "td": "TD",
    "lab": "Labo", "labo": "Labo",
    "ex": "Exercices", "exo": "Exercices", "exercice": "Exercices", "exercices": "Exercices",
    "serie": "Série", "série": "Série",
    "sol": "Corrigé", "solution": "Corrigé", "solutions": "Corrigé",
    "corr": "Corrigé", "corrige": "Corrigé", "corrigé": "Corrigé",
    "ch": "Chapitre", "chap": "Chapitre", "chapitre": "Chapitre",
    "w": "Semaine", "week": "Semaine", "sem": "Semaine", "semaine": "Semaine",
    "exam": "Examen", "examen": "Examen",
}

# Web addresses are written without accents ("echeances"): we put the accents back
# for common French course words.
FRENCH_ACCENTS = {
    "algebre": "algèbre", "annee": "année", "annees": "années", "bareme": "barème",
    "competence": "compétence", "competences": "compétences",
    "controle": "contrôle", "controles": "contrôles", "corrige": "corrigé", "corriges": "corrigés",
    "critere": "critère", "criteres": "critères", "delai": "délai", "delais": "délais",
    "depot": "dépôt", "depots": "dépôts", "deroulement": "déroulement",
    "derivee": "dérivée", "derivees": "dérivées", "dirige": "dirigé", "diriges": "dirigés",
    "donnees": "données", "echeance": "échéance", "echeances": "échéances",
    "electronique": "électronique", "enonce": "énoncé", "enonces": "énoncés",
    "equation": "équation", "equations": "équations", "etape": "étape", "etapes": "étapes",
    "etude": "étude", "etudes": "études", "evaluation": "évaluation", "evaluations": "évaluations",
    "evenement": "événement", "evenements": "événements",
    "general": "général", "generale": "générale", "generales": "générales", "generalites": "généralités",
    "geometrie": "géométrie", "integrale": "intégrale", "integrales": "intégrales",
    "materiel": "matériel", "matiere": "matière", "matieres": "matières", "mecanique": "mécanique",
    "methode": "méthode", "methodes": "méthodes", "modalite": "modalité", "modalites": "modalités",
    "periode": "période", "periodes": "périodes",
    "premiere": "première", "deuxieme": "deuxième", "troisieme": "troisième",
    "presentation": "présentation", "presentations": "présentations",
    "probabilite": "probabilité", "probabilites": "probabilités", "recapitulatif": "récapitulatif",
    "reference": "référence", "references": "références", "reponse": "réponse", "reponses": "réponses",
    "reseau": "réseau", "reseaux": "réseaux", "resume": "résumé", "resumes": "résumés",
    "seance": "séance", "seances": "séances", "securite": "sécurité", "serie": "série", "series": "séries",
    "systeme": "système", "systemes": "systèmes", "theorie": "théorie",
}

# Page names that say nothing: "a05/index.html" is named after its folder "a05".
GENERIC_PAGE_NAMES = {"index", "default", "home", "accueil", "main"}

# Titles that say nothing (often put in automatically by Word or PowerPoint).
JUNK_TITLES = {
    "untitled", "sans titre", "document", "titre", "title",
    "présentation powerpoint", "powerpoint presentation", "diapositive 1", "slide 1",
}

# The school's name is often the biggest text on a first page, but it is not the title.
SCHOOL_WORDS = ("heia", "hes-so", "hes so", "haute école", "haute ecole", "hochschule")

# Words in file names that mean nothing: "scan_0001", "IMG_2041", "document (3)"...
EMPTY_WORDS = {"scan", "image", "document", "fichier", "file", "untitled", "download", "nouveau", "copie", "copy"}

MAX_LENGTH = 90

# "C1", "TP-02", "Serie 3"... (the longest words are tried first: "cours" before "c").
_ABBREVIATION_WORDS = "|".join(sorted(map(re.escape, ABBREVIATIONS), key=len, reverse=True))
_NUMBERED = re.compile(rf"\b({_ABBREVIATION_WORDS})[\s\-]*0*(\d+)\b", re.IGNORECASE)

# The full words above: "Cours", "TP", "Série"... followed by a number.
_LABELS = "|".join(map(re.escape, sorted(set(ABBREVIATIONS.values()))))
_LABEL_NUMBER = re.compile(rf"({_LABELS}) (\d+)")
_STARTS_WITH_LABEL = re.compile(rf"(?:{_LABELS}) \d+\b")

# Copies made by Windows or the browser: "cours (1)", "cours - Copie", "cours - Copy (2)".
_COPY_SUFFIX = re.compile(r"\s*(?:-\s*(?:copie|copy)\s*)?(?:\(\d+\))?\s*$", re.IGNORECASE)

# K22: the random ending a website adds to its file names ("semaine-4-a0d7a061", "semaine-4_Rb0UahkZSv"). Clearly
# random: letters and digits mixed (not a word followed by its number, like "Exercice2"), all hexadecimal or in both
# cases. A folder with several of these (the same separator, length and kind) loses the others of that shape too:
# "semaine-1_erOJDzZTNw" has no digit, "13-http-handout-93010937" no letter. A word ("JavaScript", "Partie2") never.
_ENDING = re.compile(r"^(?P<base>.+?)(?P<sep>[-_])(?P<token>[A-Za-z0-9]{8,16})$")
_WORD_LIKE = re.compile(r"[A-Za-z][a-z]*(?:[A-Z][a-z]{2,})*\d{0,4}|[A-Z]{2,}\d{0,4}")


def clean_file_name(stem: str, subject: str = "") -> str:
    """Make a file name readable: 'C01_Introduction_aux_limites (1)' -> 'Cours 1 – Introduction aux limites'."""
    name = re.sub(r"^(?:copie de|copy of)\s+", "", stem.strip(), flags=re.IGNORECASE)
    name = _COPY_SUFFIX.sub("", name)
    # "_", "." and "+" are often used instead of spaces.
    name = re.sub(r"[_.+]+", " ", name)
    # "C01" -> "Cours 1", "TP-02" -> "TP 2"
    name = _NUMBERED.sub(lambda match: f"{ABBREVIATIONS[match.group(1).lower()]} {int(match.group(2))}", name)
    name = " ".join(name.split())

    # "ELEC Cours 1" in the subject "Electronique": "ELEC" only repeats the subject's name.
    # (Only removed when "Cours 1", "TP 3"... follows, so "Analyse de Fourier" stays as it is.)
    first_word, _space, rest = name.partition(" ")
    if (
        subject
        and len(first_word) >= 2
        and _plain(subject).startswith(_plain(first_word))
        and _STARTS_WITH_LABEL.match(rest)
    ):
        name = rest

    # "Cours 1 Introduction" -> "Cours 1 – Introduction"
    name = re.sub(rf"^({_LABELS}) (\d+)\s*[-–:]?\s+(?=\S)", r"\1 \2 – ", name)
    name = name.strip(" -–")
    if not name:
        return stem
    return name[0].upper() + name[1:]


def _clearly_random(token: str) -> bool:
    if _WORD_LIKE.fullmatch(token) or not (any(c.isdigit() for c in token) and any(c.isalpha() for c in token)):
        return False
    if _hexadecimal(token):
        return True   # a fingerprint: "a0d7a061"
    return any(c.isupper() for c in token) and any(c.islower() for c in token)   # "Rb0UahkZSv"


def _hexadecimal(token: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]+", token))


def random_shapes(rel_paths) -> dict[str, set[tuple[str, int, str]]]:
    """K22: for each folder, the shapes (separator, length, "hex" or "mixed") of the random endings that at least
    two of its file names have."""
    counts: dict[str, Counter] = {}
    for rel_path in rel_paths:
        path = PurePosixPath(rel_path)
        found = _ENDING.match(path.stem)
        if found and _clearly_random(found["token"]):
            token = found["token"]
            shape = (found["sep"], len(token), "hex" if _hexadecimal(token) else "mixed")
            counts.setdefault(str(path.parent), Counter())[shape] += 1
    return {folder: {shape for shape, count in shapes.items() if count >= 2} for folder, shapes in counts.items()}


def without_random_ending(stem: str, shapes=frozenset()) -> str:
    """K22: 'semaine-4_Rb0UahkZSv' -> 'semaine-4'. `shapes`: the folder's (random_shapes()). Else as it is."""
    found = _ENDING.match(stem)
    if found is None:
        return stem
    token, sep = found["token"], found["sep"]
    if _clearly_random(token) or (_hexadecimal(token) and (sep, len(token), "hex") in shapes):
        return found["base"]
    mixed = any(c.isupper() for c in token) and any(c.islower() for c in token)
    if (sep, len(token), "mixed") in shapes and mixed and not _WORD_LIKE.fullmatch(token):
        return found["base"]
    return stem


def clean_address_part(part: str) -> str:
    """Make one part of a web address readable:
    'a05' -> 'A05', 'tp01' -> 'TP 1', 'tp05-1' -> 'TP 5-1', 'echeances' -> 'Echéances',
    'client-server' -> 'Client server'."""
    # A "-" is a space, except between two digits ("tp05-1" = TP 5, part 1).
    pieces = re.split(r"[_.+\s]+|(?<!\d)-+|-+(?!\d)", part)
    words = [FRENCH_ACCENTS.get(word.lower(), word) for word in pieces if word]
    return _plain_capital(clean_file_name(" ".join(words)))


def clean_title(text: str) -> str:
    """Clean a title found inside a document, or return "" if it is not a useful title."""
    text = " ".join((text or "").split())
    text = re.sub(r"^microsoft (?:word|powerpoint|excel) - ", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\.(?:docx?|pptx?|pdf|html?)$", "", text, flags=re.IGNORECASE)
    # "Planning | HEIA-FR" -> "Planning" (the site's name comes after "|").
    text = re.split(r"\s+\|\s+", text)[0].strip(" -–—:|·")
    lowered = text.lower()
    if not 3 <= len(text) <= 120:
        return ""
    if lowered in JUNK_TITLES or any(word in lowered for word in SCHOOL_WORDS):
        return ""
    if not re.search(r"[^\W\d_]{3}", text):  # needs a real word (3 letters in a row)
        return ""
    return text


def combine(from_name: str, title: str) -> str:
    """Choose between (or join) the cleaned file name and the title found inside the document."""
    if not title or _plain(title) == _plain(from_name):
        return from_name
    if _LABEL_NUMBER.fullmatch(from_name):
        # The name says WHAT it is ("Cours 1"), the title says the TOPIC.
        if _title_says_label(from_name, title):
            return title  # the title already says it: "Cours n°1 : Base"
        return f"{from_name} – {title}"
    if _says_nothing(from_name):
        return title  # "IMG 2041", "Scan 0001": the file name says nothing
    return from_name  # the file already has a real name: keep it


def document_title(path: Path) -> str:
    """The title written inside the document, or "" if there is no good one."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _pdf_title(path)
    if suffix in (".png", ".jpg", ".jpeg"):
        return ""
    # Word, PowerPoint, web pages: the first heading (or first slide title), then the title property.
    result = extract.extract(path)
    for candidate in result.headings[:1] + [result.title]:
        title = clean_title(candidate)
        if title:
            return title
    return ""


def guess_display_name(path: Path, subject: str = "", shapes=frozenset()) -> str:
    """Guess a readable name for one file, for free, on this PC. `shapes`: its folder's random endings (K22)."""
    from_name = clean_file_name(without_random_ending(path.stem, shapes), subject)
    try:
        title = document_title(path)
    except Exception as error:
        # A damaged file must not stop the others.
        logger.info("No title found in %s: %s", path.name, error)
        title = ""
    return _shorten(combine(from_name, title))


def is_site_page(rel_path: str) -> bool:
    """True for a web page downloaded from a course website ("<subject>/Site web/.../x.html")."""
    path = PurePosixPath(rel_path)
    return len(path.parts) >= 3 and path.parts[1] == SITE_FOLDER and path.suffix.lower() in (".html", ".htm")


def site_page_names(etudes: Path, rel_paths: list[str], shapes: dict | None = None) -> dict[str, str]:
    """Names for all downloaded pages of ONE site, so that each name differs from the others.
    See the rules at the top of this file. `shapes`: each folder's random endings (K22; else found among these
    pages). Returns {path: name}."""
    shapes = random_shapes(rel_paths) if shapes is None else shapes
    headings, raw_titles = {}, {}
    for rel_path in rel_paths:
        try:
            text = extract.extract(etudes / rel_path)
        except extract.ExtractError:
            headings[rel_path], raw_titles[rel_path] = "", ""
            continue
        headings[rel_path] = clean_title(text.main_heading)
        raw_titles[rel_path] = " ".join(text.title.split())

    # How many pages have each main heading: a heading used by several pages is not their own name.
    heading_count = Counter(_plain(heading) for heading in headings.values() if heading)
    address_names = _address_names({rel_path: _address_parts(rel_path, shapes) for rel_path in rel_paths})
    site_suffix = _site_name_suffix(list(raw_titles.values()))

    names = {}
    for rel_path in rel_paths:
        heading = headings[rel_path]
        if heading and heading_count[_plain(heading)] == 1:
            name = heading                          # 1. its own main heading
        elif address_names.get(rel_path):
            name = address_names[rel_path]          # 2. its web address
        else:
            title = raw_titles[rel_path]            # 3. its <title>
            short_title = title[: -len(site_suffix)] if site_suffix and title.endswith(site_suffix) else title
            name = (
                clean_title(short_title)
                or clean_title(title)
                or heading
                or clean_file_name(without_random_ending(PurePosixPath(rel_path).stem,
                                                         shapes.get(str(PurePosixPath(rel_path).parent), set())))
            )
        names[rel_path] = _shorten(name)
    return names


def refresh_auto_names(conn: sqlite3.Connection, etudes: Path, moved: list[tuple[str, str]] = ()) -> int:
    """Guess names for new, changed and renamed files. Returns how many names were guessed.
    Your own names (manual_name) are never touched."""
    renamed = {new_path for _old_path, new_path in moved}
    rows = conn.execute(
        "SELECT id, rel_path, sha256, auto_name_hash FROM files WHERE event != 'missing'"
    ).fetchall()

    def up_to_date(row) -> bool:
        # The guess is remembered with the file's fingerprint and the rules' version.
        return row["auto_name_hash"] == _guess_key(row) and row["rel_path"] not in renamed

    shapes = random_shapes(row["rel_path"] for row in rows)   # K22

    # Downloaded web pages are named together, one site (subject) at a time: when one page
    # changes, the names of the others may change too, so all of them are guessed again.
    site_pages: dict[str, list] = {}
    for row in rows:
        if is_site_page(row["rel_path"]):
            site_pages.setdefault(row["rel_path"].split("/", 1)[0], []).append(row)

    count = 0
    with conn:
        for pages in site_pages.values():
            if all(up_to_date(row) for row in pages):
                continue
            names = site_page_names(etudes, [row["rel_path"] for row in pages], shapes)
            for row in pages:
                _save_auto_name(conn, row, names[row["rel_path"]])
                count += 1
        for row in rows:
            if is_site_page(row["rel_path"]) or up_to_date(row):
                continue
            subject = row["rel_path"].split("/", 1)[0]
            folder = str(PurePosixPath(row["rel_path"]).parent)
            _save_auto_name(conn, row, guess_display_name(etudes / row["rel_path"], subject, shapes.get(folder, set())))
            count += 1
    if count:
        logger.info("Display names guessed: %d", count)
    return count


def _guess_key(row) -> str:
    return f"{GUESS_VERSION}:{row['sha256']}"


def _save_auto_name(conn: sqlite3.Connection, row, name: str) -> None:
    conn.execute("UPDATE files SET auto_name = ?, auto_name_hash = ? WHERE id = ?", (name, _guess_key(row), row["id"]))


def _address_parts(rel_path: str, shapes: dict | None = None) -> list[str]:
    """The readable parts of a downloaded page's web address, read from where it is saved:
    'Analyse/Site web/a01/tp01/index.html' -> ['A01', 'TP 1']. K22: without a random ending."""
    parts = list(PurePosixPath(rel_path).parts[2:])  # after "<subject>/Site web/"
    if not parts or parts[0] == "_longs":
        return []  # the start page, or a shortened very long address
    stem = without_random_ending(PurePosixPath(parts[-1]).stem,
                                 (shapes or {}).get(str(PurePosixPath(rel_path).parent), set()))
    if stem.lower() in GENERIC_PAGE_NAMES:
        parts = parts[:-1]  # "a05/index.html" -> "a05"
    else:
        parts[-1] = stem    # "echeances.html" -> "echeances"
    return [clean_address_part(part) for part in parts]


def _address_names(all_parts: dict[str, list[str]]) -> dict[str, str]:
    """For each page, the shortest end of its address that no other page has:
    'TP 1' if it is enough, else 'A03 › Code style'."""
    plain_parts = {rel_path: [_plain(part) for part in parts] for rel_path, parts in all_parts.items()}
    names = {}
    for rel_path, parts in all_parts.items():
        if not parts:
            continue
        for length in range(1, len(parts) + 1):
            end = plain_parts[rel_path][-length:]
            if not any(other != rel_path and plain_parts[other][-length:] == end for other in all_parts):
                names[rel_path] = " › ".join(parts[-length:])
                break
        else:
            names[rel_path] = " › ".join(parts)
    return names


def _site_name_suffix(titles: list[str]) -> str:
    """The end that every page title repeats, like ' - Année Passerelle Ingénierie ISC' (or "")."""
    titles = [title for title in titles if title]
    if len(titles) < 2:
        return ""
    common = os.path.commonprefix([title[::-1] for title in titles])[::-1]
    # Cut only at a separator (" - ", " | "...), never in the middle of a word.
    match = re.search(r"\s[-–—|:·]\s.*$", common)
    return match.group(0) if match else ""


def _pdf_title(path: Path) -> str:
    """PDF: the big text on the first page, else the PDF's title property."""
    with pymupdf.open(path) as document:
        if document.needs_pass or document.page_count == 0:
            return ""
        return _biggest_text(document) or clean_title((document.metadata or {}).get("title") or "")


def _text_lines(page) -> list[tuple[float, float, str]]:
    """Every line of text on a page: (letter size, position from the top, text)."""
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [span for span in line["spans"] if span["text"].strip()]
            if spans:
                text = " ".join(span["text"].strip() for span in spans)
                size = round(max(span["size"] for span in spans), 1)
                lines.append((size, line["bbox"][1], text))
    return lines


def _normal_size(document) -> float:
    """The size of normal text: the size used by the most letters on the first 5 pages."""
    letters_per_size: dict[float, int] = {}
    for number in range(min(5, document.page_count)):
        for size, _top, text in _text_lines(document[number]):
            letters_per_size[size] = letters_per_size.get(size, 0) + len(text)
    return max(letters_per_size, key=letters_per_size.get) if letters_per_size else 0


def _biggest_text(document) -> str:
    """The title on the first page: text clearly bigger than normal text (1.2 times),
    or, on a title page with only a few lines, the big text on it."""
    lines = _text_lines(document[0])
    if not lines:
        return ""
    normal = _normal_size(document)
    smallest = min(size for size, _top, _text in lines)
    title_page = len(lines) <= 8  # a title page has only a few lines

    for size in sorted({size for size, _top, _text in lines}, reverse=True):
        big_enough = size >= normal * 1.2 or (title_page and size >= smallest * 1.5)
        if not big_enough:
            break
        # Lines of this size, from top to bottom (a title can take 2 lines).
        same_size = sorted((top, text) for line_size, top, text in lines if line_size == size)
        title = clean_title(" ".join(text for _top, text in same_size))
        if title:
            return title
    return ""


def _title_says_label(label_and_number: str, title: str) -> bool:
    """True if the title already says "Cours 1" (also written "Cours n°1" or "COURS N° 01")."""
    match = _LABEL_NUMBER.fullmatch(label_and_number)
    label, number = match.group(1), int(match.group(2))
    pattern = rf"\b{re.escape(label)}\W*(?:n[°o]\.?\s*)?0*{number}\b"
    return re.search(pattern, title, re.IGNORECASE) is not None


def _says_nothing(name: str) -> bool:
    """True for names like "IMG 2041", "Scan 0001" or "2024 09 12": no real word in them."""
    words = [word.lower() for word in re.findall(r"[^\W\d_]{4,}", name)]
    return not [word for word in words if word not in EMPTY_WORDS]


def _plain(text: str) -> str:
    """Only letters and digits, lower case, without accents: "Électronique" -> "electronique"."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(character for character in decomposed if character.isalnum())


def _plain_capital(name: str) -> str:
    """No accent on the first capital letter: "Échéances" -> "Echéances" (like "Electronique")."""
    if not name:
        return name
    return unicodedata.normalize("NFD", name[0])[0] + name[1:]


def _shorten(name: str) -> str:
    """Cut very long names at a word, with "…"."""
    if len(name) <= MAX_LENGTH:
        return name
    return name[:MAX_LENGTH].rsplit(" ", 1)[0] + "…"
