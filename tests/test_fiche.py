"""Checks for Stage 6: the Fiche de cours (made locally, no AI) and the automatic updates."""
import hashlib
import time
import unicodedata
from datetime import datetime, timedelta

import pymupdf
import pytest

from app import db, fiche, i18n, scanner
from app.ui.crawl_report import ExternalFilesTable
from app.ui.main_window import MainWindow
from app.web import crawler, sites
from app.web.crawler import CrawlReport, CrawlSettings, ExternalLink, PageResult


def wait_until(qapp, condition, seconds=10):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "took too long"
        qapp.processEvents()
        time.sleep(0.01)


def pdf_text(path) -> str:
    with pymupdf.open(path) as document:
        return "\n".join(page.get_text() for page in document)


@pytest.fixture
def two_subjects(tmp_path):
    """A folder subject (Analyse) and a website subject (Info, one downloaded page)."""
    (tmp_path / "Analyse").mkdir()
    (tmp_path / "Analyse" / "C1.html").write_text("<h1>Limites</h1><p>Examen le 26.01.2027</p>", encoding="utf-8")
    page = tmp_path / "Info" / "Site web" / "tp1.html"
    page.parent.mkdir(parents=True)
    page.write_text("<h1>TP 1 Réseaux</h1><p>Rendu le 04.12.2026</p>", encoding="utf-8")
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Info", "https://s.ch/info/")
    info = sites.subject_by_name(conn, "Info")
    sites.save_report(conn, info["id"], CrawlReport("https://s.ch/info/", results=[
        PageResult("https://s.ch/info/tp1.html", "page", "new", "Site web/tp1.html")]))
    scanner.scan(conn, tmp_path)
    db.assign_colors(conn)
    window = MainWindow(conn, tmp_path, ai_settings={"max_calls_per_day": 15})
    window.scan_requested.connect(lambda: (scanner.scan(conn, tmp_path), window.analysis.after_scan()))
    return conn, tmp_path, window


def analyze(qapp, window):
    """You ticked every waiting file on the AI page and said yes (P13: the app never sends by itself)."""
    window.analysis.queue(window.analysis.waiting_rows())
    wait_until(qapp, lambda: window.analysis.thread is None and not window.analysis.queued_count())


def test_every_analyzed_subject_gets_its_fiche(qapp, two_subjects, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn, etudes, window = two_subjects
    analyze(qapp, window)

    for subject, source in (("Analyse", "C1.html"), ("Info", "https://s.ch/info/tp1.html")):
        path = etudes / subject / f"Fiche de cours - {subject}.pdf"
        assert path.exists(), subject
        text = pdf_text(path)
        assert f"Fiche de cours — {subject}" in text and "First version" in text
        assert source in text  # the sources: file name or page address
    assert "26.01.2027" in pdf_text(etudes / "Analyse" / "Fiche de cours - Analyse.pdf")

    # The fiche is never a course file: not in the list, never offered to the AI.
    scanner.scan(conn, etudes)
    assert not any("Fiche de cours" in row["rel_path"] for row in db.list_files(conn))
    # The subject card shows its "Fiche de cours" button.
    assert fiche.existing_fiche(conn, etudes, "Analyse") is not None


def test_a_changed_page_is_offered_alone_and_the_fiche_shows_what_changed(qapp, two_subjects, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn, etudes, window = two_subjects
    analyze(qapp, window)
    info_fiche = etudes / "Info" / "Fiche de cours - Info.pdf"
    analyse_fiche = etudes / "Analyse" / "Fiche de cours - Analyse.pdf"
    analyse_time = analyse_fiche.stat().st_mtime_ns
    calls_before = len(window.analysis.provider.calls)

    # Nothing changed: no new call, no new fiche.
    window.update_fiches()
    assert analyse_fiche.stat().st_mtime_ns == analyse_time

    # The website page changes: only it is sent again, and only its subject's fiche is rebuilt.
    (etudes / "Info" / "Site web" / "tp1.html").write_text(
        "<h1>TP 1 Réseaux</h1><p>Rendu le 11.12.2026</p>", encoding="utf-8")
    scanner.scan(conn, etudes)
    analyze(qapp, window)
    sent = window.analysis.provider.calls[calls_before:]
    assert len(sent) == 1 and "tp1.html" in sent[0] and "C1.html" not in sent[0]
    text = pdf_text(info_fiche)
    assert "What changed" in text and "11.12.2026" in text
    assert analyse_fiche.stat().st_mtime_ns == analyse_time


def test_arabic_fiche_is_right_to_left_with_arabic_letters(qapp, two_subjects, monkeypatch):
    conn, etudes, window = two_subjects
    analyze(qapp, window)
    monkeypatch.setattr(i18n, "LANGUAGE", "ar")
    subject = conn.execute("SELECT id, name, color FROM subjects WHERE name = 'Analyse'").fetchone()
    conn.execute("DELETE FROM fiches")
    path = fiche.update_fiche(conn, etudes, subject)
    text = unicodedata.normalize("NFKC", pdf_text(path))
    assert any("؀" <= character <= "ۿ" for character in text)  # Arabic letters
    assert "Limites" in text  # the French content stays


def test_a_locked_pdf_is_built_again_later(qapp, two_subjects, monkeypatch):
    conn, etudes, window = two_subjects
    analyze(qapp, window)
    subject = conn.execute("SELECT id, name, color FROM subjects WHERE name = 'Analyse'").fetchone()
    conn.execute("DELETE FROM fiches")

    def locked(*_args):
        raise PermissionError("the PDF is open in a reader")

    monkeypatch.setattr(fiche.os, "replace", locked)
    assert fiche.update_fiche(conn, etudes, subject) is None
    assert conn.execute("SELECT COUNT(*) FROM fiches").fetchone()[0] == 0  # not remembered: tried again
    monkeypatch.undo()
    assert fiche.update_fiche(conn, etudes, subject) is not None


def test_check_interval_setting():
    assert CrawlSettings.from_config({}).check_every_hours == 24
    assert CrawlSettings.from_config({"check_every": "6h"}).check_every_hours == 6
    assert CrawlSettings.from_config({"check_every": "manual"}).check_every_hours is None
    assert CrawlSettings.from_config({"check_every": "often"}).check_every_hours == 24


def test_websites_are_due_for_a_check():
    conn = db.connect(":memory:")
    now = datetime(2026, 11, 8, 12, 0)
    sites.set_start_url(conn, "Info", "https://s.ch/info/")
    sites.set_start_url(conn, "Physique", "https://s.ch/physique/")
    conn.execute("UPDATE subjects SET last_site_check = ? WHERE name = 'Physique'",
                 ((now - timedelta(hours=2)).isoformat(),))
    assert [row["name"] for row in sites.due_for_check(conn, 24, now)] == ["Info"]  # never checked
    assert [row["name"] for row in sites.due_for_check(conn, 1, now)] == ["Info", "Physique"]
    assert sites.due_for_check(conn, None, now) == []  # "manual"


def test_files_on_other_sites_are_only_asked_whether_they_changed(other_site):
    other_site.add("/annexe.pdf", b"%PDF-1.4 version 1", "application/pdf")
    settings = CrawlSettings(delay_seconds=0)
    # The test site's ETag for version 1 (see tests/conftest.py).
    etag = '"' + hashlib.sha256(b"%PDF-1.4 version 1").hexdigest()[:16] + '"'
    # Ask with it: the site answers "not changed" (304), nothing is downloaded.
    assert crawler.external_changed(other_site.url + "/annexe.pdf", etag, "", settings) is False
    other_site.add("/annexe.pdf", b"%PDF-1.4 version 2", "application/pdf")
    assert crawler.external_changed(other_site.url + "/annexe.pdf", etag, "", settings) is True
    assert crawler.check_external_files([(7, other_site.url + "/annexe.pdf", etag, "")], settings) == [7]
    assert crawler.external_changed(other_site.url + "/annexe.pdf", "", "", settings) is None  # cannot tell


def test_new_version_button(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Info", "https://s.ch/info/")
    subject_id = sites.subject_by_name(conn, "Info")["id"]
    sites.save_report(conn, subject_id, CrawlReport("https://s.ch/info/", external=[ExternalLink("https://o.ch/a.pdf", "https://s.ch/info/")]))
    external_id = sites.list_external(conn)[0]["id"]
    sites.mark_external_downloaded(conn, external_id, "Site web/Autres sites/o.ch/a.pdf", '"v1"', "")
    assert sites.count_waiting_external(conn) == 0
    sites.save_report(conn, subject_id, CrawlReport("https://s.ch/info/", external_updates=[external_id]))
    assert sites.count_waiting_external(conn) == 1
    table = ExternalFilesTable(conn, tmp_path, CrawlSettings())
    assert table.cellWidget(0, 4).text() == "Download new version"


def test_a_fiche_moved_with_its_renamed_folder_is_never_a_course_file(qapp, two_subjects):
    # Review fix: after renaming a subject folder, its old fiche was offered to the AI.
    conn, etudes, window = two_subjects
    analyze(qapp, window)
    (etudes / "Analyse").rename(etudes / "Analyse I")
    scanner.scan(conn, etudes)
    paths = [row["rel_path"] for row in db.list_files(conn) if row["event"] != "missing"]
    assert "Analyse I/C1.html" in paths
    assert not any("Fiche de cours" in path for path in paths)


def test_renaming_a_file_or_switching_language_keeps_what_changed(qapp, two_subjects, monkeypatch):
    # Review fix: a renamed file looked like "new source + source removed"; a language switch
    # did not rebuild the fiche.
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn, etudes, window = two_subjects
    analyze(qapp, window)
    subject = conn.execute("SELECT id, name, color FROM subjects WHERE name = 'Analyse'").fetchone()
    file_id = db.list_files(conn)[0]["id"]

    db.set_manual_name(conn, file_id, "Mon cours de limites")
    assert fiche.update_fiche(conn, etudes, subject) is not None  # the new name is shown
    changes = conn.execute("SELECT changes FROM fiches WHERE subject_id = ?", (subject["id"],)).fetchone()[0]
    assert "New source" not in changes and "no longer" not in changes

    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    path = fiche.update_fiche(conn, etudes, subject)
    assert path is not None and "Ce qui a changé" in pdf_text(path)  # rebuilt in French
    assert fiche.update_fiche(conn, etudes, subject) is None          # and then left alone


def test_a_stage_6_fiche_is_rebuilt_once_and_keeps_its_box(qapp, two_subjects, monkeypatch):
    # The snapshot of Stage 6 had another form: it is replaced without inventing changes.
    monkeypatch.setattr(i18n, "LANGUAGE", "en")
    conn, etudes, window = two_subjects
    analyze(qapp, window)
    subject = conn.execute("SELECT id, name, color FROM subjects WHERE name = 'Analyse'").fetchone()
    conn.execute("UPDATE fiches SET snapshot = ?, changes = ? WHERE subject_id = ?",
                 ('{"sources": []}', '["New date: Examen — 26.01.2027"]', subject["id"]))
    assert fiche.update_fiche(conn, etudes, subject) is not None
    changes = conn.execute("SELECT changes FROM fiches WHERE subject_id = ?", (subject["id"],)).fetchone()[0]
    assert changes == '["New date: Examen — 26.01.2027"]'
