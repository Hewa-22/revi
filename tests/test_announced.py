"""Checks for part 17d, announced dates: Moodle's "available from" notes and the AI's announced
material make a required update day. That day a subject with Cyberlearn courses gets an urgent card
("Download") and a mark on the tray icon until you log in; a subject with a public website gets its
website checked by itself. All with pretend days (no internet, no real AI)."""
from datetime import date, datetime, timedelta

from app import analysis, analysis_store, announced, db, popups
from app.ai.fake import fake_answer
from app.i18n import t
from app.ui.login_control import Session
from app.ui.tray import TrayIcon, make_icon
from app.web import moodle, sites
from app.web.crawler import CrawlReport
from tests.test_cyberlearn_files import FAST, pretend_moodle, reader_for
from tests.test_planner import add_document, add_subject
from tests.test_popup_cards import cards, click, make_window
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

AUGUST = datetime(2027, 8, 20, 10, 0)       # when the page was read
FIRST = datetime(2027, 9, 1, 8, 30)         # the announced day


def linked_subject(conn, name: str = "Web") -> int:
    subject = add_subject(conn, name)
    with conn:
        conn.execute("INSERT INTO calendar_courses (course, subject_id, confirmed, seen_at, moodle_id)"
                     " VALUES (?, ?, 1, ?, 7)", (f"{name}-2027", subject, AUGUST.isoformat()))
    return subject


def announce(conn, file_id: int, text: str, now: datetime = AUGUST) -> analysis.Answer:
    """The pretend AI reads the page (in the call the analysis makes anyway) and its answer is saved."""
    answer = analysis.check_answer(fake_answer(f"=== Source 1 | Infos ===\n{text}\n", False))
    with conn:
        analysis_store.apply_answer(conn, file_id, answer)
        conn.execute("UPDATE announced_dates SET first_seen = ? WHERE file_id = ?",
                     (now.isoformat(timespec="seconds"), file_id))
    return answer


def test_moodle_notes_give_the_dates_from_which_something_opens():
    today = date(2026, 11, 18)
    assert announced.from_dates("Non disponible à moins que : Dès le 1 décembre 2026, 08:00", today) == [
        ("2026-12-01", "08:00")]
    assert announced.from_dates("Not available unless: It is on or after 3 December 2026, 2:15 PM", today) == [
        ("2026-12-03", "14:15")]
    assert announced.from_dates("Verfügbar ab 1. Dezember 2026, 08:00", today) == [("2026-12-01", "08:00")]
    assert announced.from_dates("Disponible dès le 1er décembre 2026", today) == [("2026-12-01", "")]
    assert announced.from_dates("Available until 1 December 2026", today) == []        # when it closes
    assert announced.from_dates("Available from 1 November 2026", today) == []         # already open
    assert announced.from_dates("Disponible dès le 31 février 2026", today) == []      # not a date


def test_a_page_announcing_lecture_7_makes_that_day_a_required_update():
    """The part's "Works when": a page announcing "Lecture 7 on 1 September" makes 1 September a
    required update day (pretend days)."""
    conn = db.connect(":memory:")
    subject = linked_subject(conn)
    page = add_document(conn, subject, "Cyberlearn/Généralités/Infos.html", "autre", [])
    answer = announce(conn, page, "Le cours 7 sera publié le 1.9.2027.\nExamen le 15.9.2027.")
    assert [(item.what_fr, item.date) for item in answer.announced] == [("Le cours 7 sera publié le 1.9.2027.",
                                                                          "2027-09-01")]
    assert [item.date for item in answer.deadlines] == ["2027-09-15"]    # an exam stays a date
    assert announced.due(conn, FIRST - timedelta(days=1)) == []
    due = announced.due(conn, FIRST)
    assert [(item.subject_id, item.channel, item.day) for item in due] == [(subject, "cyberlearn", "2027-09-01")]
    # That day: an urgent card, instead of the login reminder.
    found = popups.candidates(conn, FIRST, login_days=2)
    kinds = {candidate.kind: candidate for candidate in found}
    assert "update" in kinds and "login" not in kinds and "update" in popups.URGENT_KINDS
    view = popups.describe(popups.save(conn, [kinds["update"]], FIRST)[0], FIRST.date())
    assert view.title == t("pop_update_title") and view.buttons[0] == ("download", t("pop_update_download"))
    # Downloaded after its moment: done (a download before it is not enough).
    announced.mark_done(conn, subject, "cyberlearn", FIRST - timedelta(days=2))
    assert announced.due(conn, FIRST)
    announced.mark_done(conn, subject, "cyberlearn", FIRST)
    assert announced.due(conn, FIRST) == []
    assert "update" not in {candidate.kind for candidate in popups.candidates(conn, FIRST)}
    # A date found only after its day is no news; analyzed again, the same date keeps its row.
    late = add_document(conn, subject, "Cyberlearn/Généralités/Ancien.html", "autre", [])
    announce(conn, late, "Le cours 1 sera publié le 15.8.2027.", now=AUGUST)
    assert announced.due(conn, datetime(2027, 8, 20, 12)) == []
    announce(conn, page, "Le cours 7 sera publié le 1.9.2027.")
    assert conn.execute("SELECT COUNT(*) FROM announced_dates WHERE file_id = ? AND done_at IS NOT NULL",
                        (page,)).fetchone()[0] == 1


def test_a_website_is_checked_by_itself_on_an_announced_day():
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "Analyse", "https://example.org/analyse/")
    subject = sites.subject_by_name(conn, "Analyse")["id"]
    page = add_document(conn, subject, "Site web/index.html", "autre", [])
    announce(conn, page, "Le cours 2 sera publié le 1.9.2027.")
    report = CrawlReport("https://example.org/analyse/")
    evening = datetime(2027, 8, 31, 20, 0)
    sites.save_report(conn, subject, report, evening)                      # checked the evening before
    assert sites.due_for_check(conn, 24, evening + timedelta(hours=1)) == []
    assert [row["id"] for row in sites.due_for_check(conn, 24, FIRST)] == [subject]
    sites.save_report(conn, subject, report, FIRST)
    assert sites.due_for_check(conn, 24, FIRST + timedelta(minutes=5)) == []
    assert sites.due_for_check(conn, None, FIRST) == []                       # "manual": never by itself


def test_cyberlearn_notes_are_read_with_the_course(tmp_path, course_site, other_site):
    pretend_moodle(course_site, other_site)
    report = moodle.download_course(tmp_path, reader_for(course_site), 7, "TI", {}, set(), today=date(2026, 11, 18))
    assert [(note.key, note.what, note.day) for note in report.announced] == [("7/resource:108", "Cours 2",
                                                                               "2026-12-01")]
    conn = db.connect(":memory:")
    subject = linked_subject(conn)
    read_at = datetime(2026, 11, 18, 20, 0)
    announced.save_cyberlearn(conn, subject, 7, report.announced, read_at)
    assert [item.what for item in announced.due(conn, datetime(2026, 12, 1, 9, 0))] == ["Cours 2"]
    # The note is gone before its day (the teacher opened it early): no update day any more.
    announced.save_cyberlearn(conn, subject, 7, [], read_at + timedelta(days=2))
    assert announced.due(conn, datetime(2026, 12, 1, 9, 0)) == []
    assert FAST.delay_seconds == 0


def test_the_card_downloads_and_the_tray_keeps_a_mark_until_you_log_in(qapp, tmp_path):
    conn = db.connect(":memory:")
    subject = linked_subject(conn)
    page = add_document(conn, subject, "Cyberlearn/Généralités/Infos.html", "autre", [])
    announce(conn, page, "Le cours 7 sera publié le 1.9.2027.")
    window, sounds = make_window(conn, tmp_path, FIRST)
    marks, asked = [], []
    window.update_badge.connect(marks.append)
    window.cyberlearn.download = lambda subject_ids=None: asked.append(subject_ids)
    window.popups.check()
    card = cards(window)["update"]
    assert sounds and marks[-1] is True                     # urgent: it rings; the tray shows the mark
    click(card, "download")
    assert asked == [[subject]]
    window.login.session = Session("cyberlearn.hes-so.ch", [], "Mozilla/5.0", FIRST)
    window._login_changed()
    assert marks[-1] is False                               # logged in: the mark goes
    tray = TrayIcon(qapp)
    MADE.append(tray)
    tray.set_update(True)
    assert t("tooltip_update") in tray.toolTip() and not make_icon(2, update=True).isNull()
    tray.set_update(False)
    assert t("tooltip_update") not in tray.toolTip()
    window.close()
