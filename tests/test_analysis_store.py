"""Checks for what the database remembers about the analysis."""
from datetime import date

import pytest

from app import analysis, analysis_store, db, scanner
from app.ai.fake import FakeProvider
from app.ai.provider import Provider
from app.analysis import CallRecord
from app.web import sites
from app.web.crawler import CrawlReport, PageResult
from tools import make_samples


class RealProvider(Provider):
    """Stands for Claude in these tests: a "real" provider whose answers are kept."""

    name = "claude"


@pytest.fixture
def setup(tmp_path):
    (tmp_path / "Analyse").mkdir()
    (tmp_path / "Analyse" / "C1.html").write_text("<h1>Limites</h1><p>Examen le 26.01.2027</p>", encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    return conn, tmp_path


def the_row(conn):
    return analysis_store.file_rows(conn)[0]


def make_answer(title="Cours 1 – Limites", sections=("Limites", "Continuité"), deadlines=(("Examen", "2027-01-26"),)):
    return analysis.check_answer({
        "documents": [{"source": 1, "document_type": "cours", "display_title_fr": title,
                       "display_title_translated": "Lecture 1 – Limits"}],
        "sections": [{"source": 1, "title_fr": name, "title_translated": name.upper(), "est_minutes": 30,
                      "difficulty": 3, "keywords_en": ["limit"], "keywords_fr": ["limite"]} for name in sections],
        "deadlines": [{"source": 1, "title_fr": name, "kind": "examen", "date": day, "source_quote": "q",
                       "confidence": "high"} for name, day in deadlines],
        "grading_rules": [{"source": 1, "component": "Examen écrit", "weight_percent": 60}],
        "activities": [{"source": 1, "title_fr": "TP 1", "kind": "tp", "required": True, "week": 3}],
    })


def test_states_follow_the_fingerprint(setup):
    conn, etudes = setup
    row = the_row(conn)
    assert analysis_store.state_of(row, "claude") == "waiting"

    analysis_store.set_state(conn, [row["id"]], "queued")
    assert analysis_store.state_of(the_row(conn), "claude") == "queued"

    # The file changes: its fingerprint changes, so it waits again.
    (etudes / "Analyse" / "C1.html").write_text("<h1>Limites v2</h1>", encoding="utf-8")
    scanner.scan(conn, etudes)
    assert analysis_store.state_of(the_row(conn), "claude") == "waiting"


def test_the_queues_count_is_state_ofs(setup):
    """C2b: queued_count() counts what state_of() calls "queued", in one query (a changed file and a missing one are
    not queued, a file being sent now is left out)."""
    conn, etudes = setup
    for name in ("C2", "C3", "C4"):
        (etudes / "Analyse" / f"{name}.html").write_text(f"<h1>{name}</h1>", encoding="utf-8")
    scanner.scan(conn, etudes)
    ids = {row["rel_path"]: row["id"] for row in analysis_store.file_rows(conn)}
    analysis_store.set_state(conn, list(ids.values()), "queued")
    (etudes / "Analyse" / "C2.html").write_text("<h1>C2, a new version</h1>", encoding="utf-8")   # changed
    (etudes / "Analyse" / "C3.html").unlink()                                                    # missing
    scanner.scan(conn, etudes)

    def by_state(leave_out=()) -> int:
        return sum(1 for row in analysis_store.file_rows(conn)
                   if analysis_store.state_of(row, "claude") == "queued" and row["id"] not in leave_out)

    assert analysis_store.queued_count(conn) == by_state() == 2
    leave_out = [ids["Analyse/C4.html"]]
    assert analysis_store.queued_count(conn, leave_out) == by_state(leave_out) == 1


def test_scans_and_photos_have_no_text(tmp_path):
    (tmp_path / "Analyse").mkdir()
    make_samples.make_photo(tmp_path / "Analyse" / "photo.png")
    make_samples.make_scanned_pdf(tmp_path / "Analyse" / "scan.pdf")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    rows = analysis_store.file_rows(conn)
    assert analysis_store.measure(conn, tmp_path, rows) == 2
    assert analysis_store.measure(conn, tmp_path, analysis_store.file_rows(conn)) == 0  # once per fingerprint
    assert {analysis_store.state_of(row, "claude") for row in analysis_store.file_rows(conn)} == {"no_text"}


def test_saved_answer_names_the_file_but_never_replaces_your_name(setup):
    conn, _etudes = setup
    row = the_row(conn)
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), make_answer(), RealProvider(), "sonnet")

    listed = db.list_files(conn)[0]
    assert (listed["display_name"], listed["name_translated"], listed["name_source"]) == (
        "Cours 1 – Limites", "Lecture 1 – Limits", "ai")
    assert analysis_store.state_of(the_row(conn), "claude") == "done"

    db.set_manual_name(conn, row["id"], "Mon cours")
    listed = db.list_files(conn)[0]
    assert (listed["display_name"], listed["name_translated"], listed["name_source"]) == ("Mon cours", None, "manual")

    results = analysis_store.file_results(conn, row["id"])
    assert [r["title_fr"] for r in results["sections"]] == ["Limites", "Continuité"]
    assert results["deadlines"][0]["status"] == "to_check"   # new dates must be checked
    assert results["grading_rules"][0]["weight_percent"] == 60
    assert results["activities"][0]["week"] == 3


def test_a_new_version_keeps_matching_sections_and_confirmed_deadlines(setup):
    conn, _etudes = setup
    file = analysis_store.to_analyze(the_row(conn))
    analysis_store.save_answer(conn, file, make_answer(), RealProvider(), "sonnet")
    first = {r["title_fr"]: r["id"] for r in analysis_store.file_results(conn, file.file_id)["sections"]}
    exam_id = analysis_store.file_results(conn, file.file_id)["deadlines"][0]["id"]
    conn.execute("UPDATE deadlines SET status = 'confirmed' WHERE id = ?", (exam_id,))

    second = make_answer(sections=("Limites", "Dérivées"), deadlines=(("Examen", "2027-01-26"), ("Test", "2026-12-01")))
    analysis_store.save_answer(conn, file, second, RealProvider(), "sonnet")
    results = analysis_store.file_results(conn, file.file_id)
    sections = {r["title_fr"]: r["id"] for r in results["sections"]}
    assert sections["Limites"] == first["Limites"]   # same row: your progress stays
    assert "Continuité" not in sections              # marked removed, not shown
    removed = conn.execute("SELECT status FROM sections WHERE id = ?", (first["Continuité"],)).fetchone()
    assert removed["status"] == "removed"
    statuses = {r["title_fr"]: r["status"] for r in results["deadlines"]}
    assert statuses == {"Examen": "confirmed", "Test": "to_check"}


def test_known_content_is_reused_without_a_call(setup):
    conn, etudes = setup
    analysis_store.save_answer(conn, analysis_store.to_analyze(the_row(conn)), make_answer(), RealProvider(), "sonnet")
    # A copy of the same file in another subject.
    (etudes / "Physique").mkdir()
    (etudes / "Physique" / "copie.html").write_bytes((etudes / "Analyse" / "C1.html").read_bytes())
    scanner.scan(conn, etudes)
    copy_row = next(row for row in analysis_store.file_rows(conn) if row["rel_path"] == "Physique/copie.html")
    assert analysis_store.reuse_known_results(conn, [copy_row]) == 1
    assert analysis_store.state_of(analysis_store.file_rows(conn, [copy_row["id"]])[0], "claude") == "done"


def test_pretend_results_are_not_kept_and_do_not_count_for_claude(setup):
    conn, _etudes = setup
    file = analysis_store.to_analyze(the_row(conn))
    analysis_store.save_answer(conn, file, make_answer(), FakeProvider(), "fake")
    assert conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0] == 0
    assert analysis_store.state_of(the_row(conn), "fake") == "done"
    assert analysis_store.state_of(the_row(conn), "claude") == "waiting"


def test_calls_of_the_day(setup):
    conn, _etudes = setup
    for started, provider, outcome in (("2026-11-07T10:00:00", "claude", "ok"),
                                       ("2026-11-07T11:00:00", "claude", "bad_answer"),
                                       ("2026-11-07T12:00:00", "claude", "not_available"),
                                       ("2026-11-07T12:30:00", "fake", "ok"),
                                       ("2026-11-06T23:59:00", "claude", "ok")):
        analysis_store.log_call(conn, CallRecord(started, provider, 1, 100, outcome=outcome))
    assert analysis_store.calls_today(conn, date(2026, 11, 7), "claude") == 2


def test_deadlines_of_a_page_removed_from_the_website(setup):
    conn, _etudes = setup
    sites.set_start_url(conn, "Analyse", "https://s.ch/")
    subject_id = sites.subject_by_name(conn, "Analyse")["id"]
    analysis_store.save_answer(conn, analysis_store.to_analyze(the_row(conn)), make_answer(), RealProvider(), "sonnet")
    sites.save_report(conn, subject_id, CrawlReport("https://s.ch/", results=[
        PageResult("https://s.ch/c1", "page", "removed", "C1.html")]))
    assert analysis_store.file_results(conn, the_row(conn)["id"])["deadlines"][0]["status"] == "source_removed"


def test_ai_use_of_the_week(setup):
    # The sidebar's AI card (Stage 5b). Wednesday 11 November 2026: the week began on Monday the 9th.
    conn, _etudes = setup
    wednesday = date(2026, 11, 11)
    assert analysis_store.week_start(wednesday) == date(2026, 11, 9)
    for started, provider, outcome in (("2026-11-09T08:00:00", "claude", "ok"),
                                       ("2026-11-11T09:00:00", "claude", "bad_answer"),
                                       ("2026-11-11T10:00:00", "claude", "not_available"),
                                       ("2026-11-10T10:00:00", "fake", "ok"),
                                       ("2026-11-08T23:00:00", "claude", "ok")):  # last week
        analysis_store.log_call(conn, CallRecord(started, provider, 1, 100, outcome=outcome))
    assert analysis_store.calls_this_week(conn, wednesday, "claude") == 2

    analysis_store.save_answer(conn, analysis_store.to_analyze(the_row(conn)), make_answer(), RealProvider(), "sonnet")
    with conn:
        conn.execute("UPDATE files SET analysis_at = '2026-11-10T12:00:00'")
    assert analysis_store.files_analyzed_this_week(conn, wednesday, "claude") == 1
    with conn:
        conn.execute("UPDATE files SET analysis_at = '2026-11-06T12:00:00'")  # last week
    assert analysis_store.files_analyzed_this_week(conn, wednesday, "claude") == 0


def test_next_date_of_each_subject(setup):
    conn, _etudes = setup
    row = the_row(conn)
    answer = make_answer(deadlines=(("Examen", "2026-11-20"), ("TP 4", "2026-11-12"), ("Ancien", "2026-11-01")))
    analysis_store.save_answer(conn, analysis_store.to_analyze(row), answer, RealProvider(), "sonnet")
    soonest = analysis_store.next_dates(conn, date(2026, 11, 11))
    assert soonest[row["subject_id"]]["title_fr"] == "TP 4"  # the soonest one still to come
    # A date whose page left the website does not count, nor the dates of a missing file.
    with conn:
        conn.execute("UPDATE deadlines SET status = 'source_removed' WHERE title_fr = 'TP 4'")
    assert analysis_store.next_dates(conn, date(2026, 11, 11))[row["subject_id"]]["title_fr"] == "Examen"
    with conn:
        conn.execute("UPDATE files SET event = 'missing'")
    assert analysis_store.next_dates(conn, date(2026, 11, 11)) == {}
