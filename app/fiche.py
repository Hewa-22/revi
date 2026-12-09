"""
The "Fiche de cours": one clean PDF per subject, made on this PC with NO AI, from what the
analysis found. It is saved as "Fiche de cours - <Subject>.pdf" in the subject folder.

What is in it:
  - a "What changed" box at the top (compared with the last fiche)
  - sections (time, difficulty), deadlines and exams, grading rules, activities
  - your notes (M5) under their document and their section
  - O12: the formulas of its lectures (their study packs, made by the AI before: no call here)
  - the sources (file names and page addresses) and the date of the update

It is rebuilt only when the subject's data changed. The app remembers it in generated_files,
so the scanner skips it: it is never sent to the AI.
"""
import html
import json
import logging
import os
import sqlite3
import unicodedata
from datetime import date, datetime
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QMarginsF
from PySide6.QtGui import QFont, QPageLayout, QPageSize, QPdfWriter, QTextDocument

from app import dates_store, db, i18n, scanner, study, study_store
from app.analysis import FRENCH_TERMS
from app.i18n import t
from app.ui.theme import theme

logger = logging.getLogger(__name__)

FICHE_NAME = "Fiche de cours - {subject}.pdf"

# The form of the saved contents (the "snapshot"). Raised when it changes: an older fiche is then
# rebuilt once, keeping its "What changed" box.
SNAPSHOT_VERSION = 2


def fiche_rel_path(subject: str) -> str:
    """'Analyse/Fiche de cours - Analyse.pdf' (inside the Etudes folder)."""
    return f"{subject}/{FICHE_NAME.format(subject=subject)}"


# ----- 1. What the fiche shows -----

def _analyzed_files(conn: sqlite3.Connection, subject_id: int) -> dict[int, tuple[str, str]]:
    """The subject's analyzed files that still exist, by path: file id -> (name, place). A web page is known by its
    address; a file by its path inside the subject folder."""
    files = conn.execute(
        f"""
        SELECT files.id, files.rel_path, {db.FILE_NAME} AS display_name,
               {db.FILE_URL} AS url
        FROM files JOIN subjects ON subjects.id = files.subject_id
        WHERE files.subject_id = ? AND files.event != 'missing' AND files.analysis = 'done'
        ORDER BY files.rel_path COLLATE NOCASE
        """,
        (subject_id,),
    ).fetchall()
    result = {}
    for row in files:
        path = PurePosixPath(row["rel_path"])
        result[row["id"]] = (study_store.name_of(row), row["url"] or "/".join(path.parts[1:]))
    return result


def fiche_data(conn: sqlite3.Connection, subject_id: int) -> dict:
    """Everything the AI found for one subject, as simple lists (they are saved as JSON to
    compare with the next version). Only analyzed files that still exist count.
    Each item names its source by its PLACE (path or web address), not by its display name:
    renaming a file in the app does not change the fiche's contents."""
    files = _analyzed_files(conn, subject_id)
    places = {file_id: place for file_id, (_name, place) in files.items()}
    sources = [[name, place] for name, place in files.values()]

    marks = ",".join("?" for _ in places)
    ids = list(places)
    # P16: only the rows of dates and activities the pages show (not a copy of one you deleted or corrected).
    shown_dates, shown_activities = dates_store.shown_rows(conn, subject_id)

    def rows(query: str) -> list:
        return conn.execute(query.format(marks=marks), ids).fetchall() if ids else []

    return {
        "sources": sources,
        "sections": [
            [places[r["file_id"]], r["title_fr"], r["title_translated"] or "", r["start_page"], r["end_page"],
             r["est_minutes"], r["difficulty"]]
            for r in rows("SELECT * FROM sections WHERE file_id IN ({marks}) AND status = 'ok' ORDER BY file_id, position")
        ],
        # Without the dates you deleted or corrected; with yours (status "yours", Stage 8b).
        "deadlines": sorted([
            [r["due_date"], r["due_time"] or "", r["title_fr"], r["title_translated"] or "", r["kind"], r["status"],
             places[r["file_id"]]]
            for r in rows("SELECT * FROM deadlines WHERE file_id IN ({marks}) AND hidden = 0 ORDER BY id")
            if r["id"] in shown_dates or r["status"] == "source_removed"
        ] + [
            [r["due_date"], r["due_time"] or "", r["title"], r["title_translated"] or "", r["kind"], "yours",
             places.get(r["file_id"], "")]
            for r in conn.execute("SELECT * FROM own_deadlines WHERE subject_id = ? ORDER BY id", (subject_id,))
        ], key=lambda row: (row[0], row[1])),
        "grading": [
            [r["component"], r["weight_percent"], r["minimum_grade"], r["note"] or ""]
            for r in rows("SELECT * FROM grading_rules WHERE file_id IN ({marks}) ORDER BY file_id, id")
        ],
        "activities": sorted([
            [r["title_fr"], r["title_translated"] or "", r["kind"], r["due_date"] or "", r["week"], bool(r["required"])]
            for r in rows("SELECT * FROM activities WHERE file_id IN ({marks}) AND hidden = 0 ORDER BY id")
            if r["id"] in shown_activities
        ] + [
            [r["title"], r["title_translated"] or "", r["kind"], r["due_date"] or "", r["week"], bool(r["required"])]
            for r in conn.execute("SELECT * FROM own_activities WHERE subject_id = ? ORDER BY id", (subject_id,))
        ], key=_activity_order),
    }


def fiche_notes(conn: sqlite3.Connection, subject_id: int) -> list[list]:
    """M5: your notes on the subject's analyzed files: [place, the section's position (0: the whole document), its
    French title, the note, left]. P36: `left` is a note on a part that left its document (a new version renamed or
    removed it), shown with the part's old title. Kept apart from the course's data: a note rebuilds the fiche, not
    its "What changed"."""
    places = {file_id: place for file_id, (_name, place) in _analyzed_files(conn, subject_id).items()}
    if not places:
        return []
    marks = ",".join("?" for _ in places)
    rows = conn.execute(
        "SELECT notes.file_id, notes.text, notes.section_id, COALESCE(sections.position, 0) AS position,"
        " COALESCE(sections.title_fr, '') AS title, sections.status FROM notes"
        f" LEFT JOIN sections ON sections.id = notes.section_id WHERE notes.file_id IN ({marks})", list(places))
    return sorted([places[row["file_id"]], row["position"], row["title"], row["text"].strip(),
                   bool(row["section_id"]) and row["status"] != "ok"] for row in rows)


def fiche_formulas(conn: sqlite3.Connection, subject_id: int, provider: str = "claude") -> list[list]:
    """O12: the formulas of the subject's lectures, lecture by lecture in the course's order (from their study packs:
    those of `provider`, as the pages show them): [place, name, formula, symbols, when]. Kept apart from the course's
    data, like your notes: a new sheet rebuilds the fiche, not its "What changed"."""
    files = _analyzed_files(conn, subject_id)
    rows = conn.execute("SELECT id, sha256, rel_path FROM files WHERE subject_id = ? AND document_type = 'cours'",
                        (subject_id,)).fetchall()
    found, seen = [], set()
    for row in sorted(rows, key=lambda row: study_store.natural_key(row["rel_path"])):
        if row["sha256"] in seen:
            continue   # the same lecture twice (two copies of one file): its formulas once (the batch of stage 5)
        seen.add(row["sha256"])
        pack = study_store.pack_for(conn, row["sha256"], provider) if row["id"] in files else None
        for formula in pack.formulas if pack is not None else []:
            symbols = "; ".join(f"{symbol.symbol}: {symbol.meaning_fr}" + (f" ({symbol.unit})" if symbol.unit else "")
                                for symbol in formula.symbols)
            found.append([files[row["id"]][1], formula.name_fr, formula.formula, symbols, formula.when_fr])
    return found


def _activity_order(row: list) -> tuple:
    """The order the database used before (dated first, by date, then week: none, numbers, words),
    so a fiche is not rebuilt only because the order moved."""
    due, week = row[3], row[4]
    return not due, due, week is not None, isinstance(week, str), week if isinstance(week, int) else 0, str(week or "")


def changes_between(old: dict | None, new: dict) -> list[str]:
    """The lines of the "What changed" box: what is new or gone since the last fiche."""
    if old is None:
        return [t("fiche_first")]
    lines = []

    # Sources, compared by their place: a file only renamed in the app is not "new".
    old_names = {where: name for name, where in old["sources"]}
    new_names = {where: name for name, where in new["sources"]}
    lines += [t("change_new_file", name=new_names[where]) for where in sorted(set(new_names) - set(old_names))]
    lines += [t("change_removed_file", name=old_names[where]) for where in sorted(set(old_names) - set(new_names))]

    def deadline_key(row: list) -> tuple:
        return row[0], row[1], row[2]  # date, time, French title

    old_deadlines = {deadline_key(row): row for row in old["deadlines"]}
    new_deadlines = {deadline_key(row): row for row in new["deadlines"]}
    for key in sorted(set(new_deadlines) - set(old_deadlines)):
        lines.append(t("change_new_deadline", title=key[2], date=swiss_date(key[0])))
    for key in sorted(set(old_deadlines) - set(new_deadlines)):
        lines.append(t("change_removed_deadline", title=key[2], date=swiss_date(key[0])))
    for key in sorted(set(old_deadlines) & set(new_deadlines)):
        if new_deadlines[key][5] == "source_removed" and old_deadlines[key][5] != "source_removed":
            lines.append(t("change_source_removed", title=key[2], date=swiss_date(key[0])))

    # Sections: counted per file, for the files that are in both versions (a new or removed
    # file is already listed above).
    for where in sorted(set(old_names) & set(new_names)):
        before = {row[1] for row in old["sections"] if row[0] == where}
        after = {row[1] for row in new["sections"] if row[0] == where}
        if before != after:
            lines.append(t("change_sections", name=new_names[where], added=len(after - before),
                           removed=len(before - after)))

    if old["grading"] != new["grading"]:
        lines.append(t("change_grading"))

    old_activities = {(row[0], row[3], row[4]) for row in old["activities"]}
    new_activities = {(row[0], row[3], row[4]) for row in new["activities"]}
    lines += [t("change_new_activity", title=title) for title, _d, _w in sorted(new_activities - old_activities, key=str)]
    lines += [t("change_removed_activity", title=title) for title, _d, _w in sorted(old_activities - new_activities, key=str)]
    if not lines:
        # Only small details changed (a time estimate, a translation...).
        lines.append(t("change_details"))
    return lines


# ----- 2. Making and saving the PDF -----

def update_fiche(conn: sqlite3.Connection, etudes: Path, subject: sqlite3.Row, show_translation: bool = True,
                 provider: str = "claude") -> Path | None:
    """Build the subject's fiche if its data changed (or the PDF is gone). Returns the PDF's
    path when it was (re)built, else None. A subject with no analyzed file gets no fiche yet."""
    data = fiche_data(conn, subject["id"])
    if not data["sources"]:
        return None
    notes = fiche_notes(conn, subject["id"])
    formulas = fiche_formulas(conn, subject["id"], provider)
    # How the fiche is written (interface language, translation shown or not): changing it
    # rebuilds the fiche, but it is not a change of the course.
    look = [i18n.LANGUAGE, show_translation]
    previous = conn.execute("SELECT snapshot, changes FROM fiches WHERE subject_id = ?", (subject["id"],)).fetchone()
    saved = json.loads(previous["snapshot"]) if previous else {}
    # An older form of the snapshot (from Stage 6) cannot be compared: it counts as "unknown".
    old = saved.get("data") if saved.get("version") == SNAPSHOT_VERSION else None
    rel_path = fiche_rel_path(subject["name"])
    path = etudes / rel_path
    same_data = old is not None and json.dumps(old, sort_keys=True) == json.dumps(data, sort_keys=True)
    if (same_data and saved.get("look") == look and saved.get("notes", []) == notes
            and saved.get("formulas", []) == formulas and path.exists()):
        return None  # nothing new: the fiche stays as it is
    if previous is not None and (same_data or old is None):
        # Only the look, your notes, the formulas (or the snapshot's form) changed: the "What changed" box stays.
        changes = json.loads(previous["changes"])
    else:
        changes = changes_between(old, data)

    stamp = datetime.now()
    color = subject["color"] if subject["color"] is not None else 0
    page = fiche_html(subject["name"], color, data, changes, stamp, show_translation, notes, formulas)
    if not write_pdf(path, page, t("fiche_title", subject=subject["name"])):
        return None  # tried again at the next update
    with conn:
        conn.execute(
            "INSERT INTO fiches (subject_id, built_at, snapshot, changes) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (subject_id) DO UPDATE SET built_at = excluded.built_at, snapshot = excluded.snapshot,"
            " changes = excluded.changes",
            (subject["id"], stamp.isoformat(timespec="seconds"),
             json.dumps({"version": SNAPSHOT_VERSION, "look": look, "data": data, "notes": notes,
                         "formulas": formulas}, ensure_ascii=False),
             json.dumps(changes, ensure_ascii=False)),
        )
        conn.execute(
            "INSERT INTO generated_files (subject_id, rel_path, kind, sha256, created_at) VALUES (?, ?, 'fiche', ?, ?)"
            " ON CONFLICT (rel_path) DO UPDATE SET sha256 = excluded.sha256, created_at = excluded.created_at",
            (subject["id"], rel_path, scanner.file_hash(path), stamp.isoformat(timespec="seconds")),
        )
    logger.info("Fiche de cours built: %s", rel_path)
    return path


def update_all(conn: sqlite3.Connection, etudes: Path, show_translation: bool = True,
               provider: str = "claude") -> list[Path]:
    """Update the fiche of every subject whose data changed. Returns the rebuilt PDFs."""
    built = []
    subjects = conn.execute("SELECT id, name, color FROM subjects WHERE active = 1 ORDER BY name").fetchall()
    for subject in subjects:
        try:
            path = update_fiche(conn, etudes, subject, show_translation, provider=provider)
        except Exception:
            # One fiche must not stop the others.
            logger.exception("Fiche de cours failed for %s", subject["name"])
            continue
        if path is not None:
            built.append(path)
    return built


def renamed(conn: sqlite3.Connection, etudes: Path, subject_id: int, old: str, new: str) -> None:
    """P31: the subject's folder was renamed (scanner.rename_subject). Its fiche, which moved with the folder, takes the
    new name, and is built again with it at the next update (its "What changed" box stays). The caller commits."""
    moved, target = f"{new}/{FICHE_NAME.format(subject=old)}", fiche_rel_path(new)
    if (etudes / moved).is_file() and not (etudes / target).exists():
        try:
            (etudes / moved).rename(etudes / target)
        except OSError as error:   # open in a PDF reader: a new fiche is made beside it
            logger.info("The fiche of subject %s keeps its old name: %s", subject_id, error)
        else:
            conn.execute("UPDATE generated_files SET rel_path = ? WHERE subject_id = ? AND rel_path = ?",
                         (target, subject_id, moved))
    row = conn.execute("SELECT snapshot FROM fiches WHERE subject_id = ?", (subject_id,)).fetchone()
    if row is not None:
        snapshot = json.loads(row["snapshot"])
        snapshot["look"] = None   # as if only its look changed
        conn.execute("UPDATE fiches SET snapshot = ? WHERE subject_id = ?",
                     (json.dumps(snapshot, ensure_ascii=False), subject_id))


def existing_fiche(conn: sqlite3.Connection, etudes: Path, subject_name: str) -> Path | None:
    """The subject's fiche, if the app made one and it is still there."""
    rel_path = fiche_rel_path(subject_name)
    known = conn.execute("SELECT 1 FROM generated_files WHERE rel_path = ?", (rel_path,)).fetchone()
    path = etudes / rel_path
    return path if known and path.exists() else None


def write_pdf(path: Path, page: str, title: str) -> bool:
    """Turn the HTML page into an A4 PDF with Qt (QTextDocument + QPdfWriter). Written as ".part"
    first, then renamed. Returns False if the PDF could not be replaced (open in a PDF reader?)."""
    temporary = path.with_name(path.name + ".part")
    writer = QPdfWriter(str(temporary))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(16, 14, 16, 14), QPageLayout.Unit.Millimeter)
    writer.setTitle(title)
    writer.setCreator("Revi")
    document = QTextDocument()
    current = theme.current()
    font = QFont(current.font().family(), current.size("font-size"))
    # French (Inter) and Arabic (Noto Sans Arabic) can be on the same page: each letter takes
    # the first font of the list that has it. Never a random replacement font.
    font.setFamilies([current.value("font-ui"), current.value("font-arabic"), current.value("font-fallback")])
    document.setDefaultFont(font)
    document.setHtml(page)
    document.print_(writer)
    del writer  # closes the file
    try:
        os.replace(temporary, path)
    except OSError as error:
        logger.warning("Could not replace %s (%s): the fiche is built again at the next update", path.name, error)
        temporary.unlink(missing_ok=True)
        return False
    return True


# ----- 3. The page -----

def fiche_html(subject: str, color: int, data: dict, changes: list[str], stamp: datetime,
               show_translation: bool, notes: list | None = None, formulas: list | None = None) -> str:
    """The fiche as a simple HTML page (the part of HTML that Qt understands).
    The colours come from the theme (light mode: it is printed on white paper)."""
    current = theme.current()
    accent = current.print_value(f"subject{color % 10}")
    text = current.print_value("text")
    muted = current.print_value("text-muted")
    box = current.print_value("surface-sunken")
    line = current.print_value("border")
    # Arabic interface: labels right-to-left; the French course content stays left-to-right.
    direction = "rtl" if i18n.is_rtl() else "ltr"

    def e(value) -> str:
        return html.escape(str(value))

    def french(title_fr: str, translated: str) -> str:
        """A French title, with its translation under it."""
        result = f'<span dir="ltr"><b>{e(title_fr)}</b></span>'
        if show_translation and translated:
            result += f'<br><span style="color:{muted}">{e(translated)}</span>'
        return result

    names = {where: name for name, where in data["sources"]}
    # M5: your notes, each under what it is about; P36: the notes of parts that left their document, after its parts.
    notes = notes or []
    document_notes = {where: text for where, position, _title, text, left in notes if not position and not left}
    section_notes = {(where, title): text for where, position, title, text, left in notes if position and not left}
    left_notes: dict[str, list[tuple[str, str]]] = {}
    for where, _position, title, text, left in notes:
        if left:
            left_notes.setdefault(where, []).append((title, text))
    any_left = bool(left_notes)

    def my_note(text: str, heading: str = "") -> str:
        lines = "<br>".join(e(line) for line in text.splitlines())
        return (f'<table width="100%" cellpadding="6" style="background-color:{box}"><tr><td>'
                f'<span style="color:{muted}; font-size:8.5pt">{e(heading or t("fiche_note"))}</span><br>'
                f'<span dir="{_direction(text)}">{lines}</span></td></tr></table>')

    def left_of(where: str) -> str:
        """P36: the notes of the parts that left this document, each with the part's old title."""
        return "".join(my_note(text, t("fiche_note_left", title=title) if title else t("fiche_note_left_untitled"))
                       for title, text in left_notes.pop(where, []))

    def heading(label: str) -> str:
        return f'<h2 style="color:{accent}; margin-top:18px">{e(label)}</h2>'

    def details(parts: list[str]) -> str:
        return f'<br><span style="color:{muted}; font-size:8.5pt">{e(" · ".join(parts))}</span>' if parts else ""

    parts = [
        f'<html><body dir="{direction}" style="color:{text}">',
        f'<h1 style="color:{accent}">{e(t("fiche_title", subject=subject))}</h1>',
        f'<p style="color:{muted}">{e(t("fiche_updated", date=stamp.strftime("%d.%m.%Y %H:%M"), count=len(data["sources"])))}</p>',
        # The "What changed" box
        f'<table width="100%" cellpadding="10" style="background-color:{box}; border:1px solid {line}">'
        f'<tr><td><b>{e(t("fiche_changes"))}</b><ul style="margin-top:4px">'
        + "".join(f"<li>{e(change)}</li>" for change in changes)
        + "</ul></td></tr></table>",
    ]

    parts.append(heading(t("results_deadlines", count=len(data["deadlines"]))))
    if data["deadlines"]:
        parts.append('<table width="100%" cellpadding="4" style="border-collapse:collapse">')
        for due, time, title_fr, translated, kind, status, where in data["deadlines"]:
            when = swiss_date(due) + (f" {time}" if time else "")
            info = [part for part in (FRENCH_TERMS.get(kind, kind), t("deadline_" + status), names.get(where, where))
                    if part]  # one you added has no source
            parts.append(
                f'<tr><td width="22%" valign="top"><b>{e(when)}</b></td>'
                f'<td valign="top">{french(title_fr, translated)}{details(info)}</td></tr>'
            )
        parts.append("</table>")
    else:
        parts.append(f'<p style="color:{muted}">{e(t("results_none"))}</p>')

    parts.append(heading(t("results_sections", count=len(data["sections"]))))
    current_file = None
    for where, title_fr, translated, start, end, minutes, difficulty in data["sections"]:
        if where != current_file:
            if current_file is not None:
                parts.append(left_of(current_file))
            current_file = where
            parts.append(f'<h3 dir="ltr" style="margin-top:10px">{e(names.get(where, where))}</h3>')
            if where in document_notes:
                parts.append(my_note(document_notes.pop(where)))
        info = []
        if start and end and end != start:
            info.append(t("results_pages", start=start, end=end))
        elif start:
            info.append(t("results_page", page=start))
        if minutes:
            info.append(t("results_minutes", minutes=minutes))
        if difficulty:
            info.append(t("results_difficulty", level=difficulty))
        parts.append(f"<p>{french(title_fr, translated)}{details(info)}</p>")
        if (where, title_fr) in section_notes:
            parts.append(my_note(section_notes.pop((where, title_fr))))
    if current_file is not None:
        parts.append(left_of(current_file))
    for where, text in document_notes.items():   # a note on a document without sections
        parts.append(f'<h3 dir="ltr" style="margin-top:10px">{e(names.get(where, where))}</h3>')
        parts.append(my_note(text) + left_of(where))
    for where in list(left_notes):   # only notes of parts that left a document without sections now
        parts.append(f'<h3 dir="ltr" style="margin-top:10px">{e(names.get(where, where))}</h3>')
        parts.append(left_of(where))
    if not data["sections"] and not document_notes and not any_left:
        parts.append(f'<p style="color:{muted}">{e(t("results_none"))}</p>')

    if formulas:   # O12: one sheet to revise from, lecture by lecture
        parts.append(heading(t("fiche_formulas", count=len(formulas))))
        current_file = None
        for where, name, formula, symbols, when in formulas:
            if where != current_file:
                current_file = where
                parts.append(f'<h3 dir="ltr" style="margin-top:10px">{e(names.get(where, where))}</h3>')
            small = f'<br><span style="color:{muted}; font-size:8.5pt">'
            parts.append(f'<p dir="ltr"><b>{e(name)}</b><br><span style="font-size:11pt">{study.formula_html(formula)}'
                         '</span>' + (f"{small}{study.formula_html(symbols)}</span>" if symbols else "")
                         + (f"{small}{e(t('formula_when', text=when))}</span>" if when else "") + "</p>")

    parts.append(heading(t("results_grading", count=len(data["grading"]))))
    for component, weight, minimum, note in data["grading"]:
        info = []
        if weight is not None:
            info.append(t("results_weight", weight=f"{weight:g}"))
        if minimum is not None:
            info.append(t("results_minimum", grade=f"{minimum:.1f}"))
        if note:
            info.append(note)
        parts.append(f'<p><span dir="ltr"><b>{e(component)}</b></span>{details(info)}</p>')
    if not data["grading"]:
        parts.append(f'<p style="color:{muted}">{e(t("results_none"))}</p>')

    parts.append(heading(t("results_activities", count=len(data["activities"]))))
    for title_fr, translated, kind, due, week, required in data["activities"]:
        info = [FRENCH_TERMS.get(kind, kind)]
        if due:
            info.append(swiss_date(due))
        elif week:
            info.append(t("results_week", week=week))
        if required:
            info.append(t("results_required"))
        parts.append(f"<p>{french(title_fr, translated)}{details(info)}</p>")
    if not data["activities"]:
        parts.append(f'<p style="color:{muted}">{e(t("results_none"))}</p>')

    parts.append(heading(t("fiche_sources", count=len(data["sources"]))))
    parts.append("<ul>" + "".join(
        f'<li><span dir="ltr">{e(name)}<br><span style="color:{muted}; font-size:8.5pt">{e(where)}</span></span></li>'
        for name, where in data["sources"]
    ) + "</ul>")
    parts.append("</body></html>")
    return "\n".join(parts)


def _direction(text: str) -> str:
    """The direction of a text you wrote: the one of its first letter (Arabic or not)."""
    for character in text:
        kind = unicodedata.bidirectional(character)
        if kind in ("R", "AL"):
            return "rtl"
        if kind == "L":
            return "ltr"
    return "ltr"


def swiss_date(iso_date: str) -> str:
    """'2027-01-26' -> '26.01.2027'."""
    try:
        return date.fromisoformat(iso_date).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return str(iso_date)
