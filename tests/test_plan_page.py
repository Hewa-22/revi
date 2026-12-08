"""Checks for stage 6, part N4 with O20: the dates on a month (Monday first, today marked, the holidays and vacations
shaded, each date a tag in its subject's colour: red when late, green when ticked, dashed while to check, "+N" for a
full day; a click on a day), the "List | Month" switch kept in config.json, and Today and Week alike (‹ › for the day or
the week, the dates card keeps every date not done yet, "Day off" for the day shown, the week's dates, blocks and
reviews). A pretend moment: Monday 16 November 2026, 18:00."""
import json
from datetime import date, timedelta
from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QFrame, QLabel, QPushButton

from app import dates_store, db, i18n, planner
from app.i18n import t
from app.ui import dates_control
from app.ui.date_rows import local_date, long_date
from app.ui.deadlines_page import DeadlinesPage
from app.ui.main_window import PAGE_DEADLINES, MainWindow
from app.ui.month_view import DateTag, MonthView, add_months, grid_days, month_start
from app.ui.today_page import TodayPage
from tests.test_planner import MONDAY, add_date, add_document, add_subject
from tests.test_today_page import EVENING, MADE, Practice, Progress, settle, texts, tiles, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def month_data(conn) -> dict:
    """A late hand-in, a ticked QCM, a date to check, four hand-ins on one day, a date of December."""
    subject = add_subject(conn, "Analyse")
    other = add_subject(conn, "Physique")
    conn.execute("UPDATE subjects SET color = 3 WHERE id = ?", (other,))
    file_id = add_document(conn, subject, "C1.pdf", "cours", [40])
    other_file = add_document(conn, other, "P1.pdf", "cours", [40])
    add_date(conn, file_id, "rendu", MONDAY - timedelta(days=2), "Rendu en retard")
    add_date(conn, file_id, "test", MONDAY - timedelta(days=5), "QCM fait", done=True)
    for number in range(1, 5):
        add_date(conn, other_file if number % 2 else file_id, "rendu", MONDAY + timedelta(days=3), f"Rendu TP {number}")
    add_date(conn, file_id, "examen", date(2026, 12, 3), "Examen écrit")
    conn.execute("UPDATE deadlines SET status = 'to_check' WHERE title_fr = 'Examen écrit'")
    return {"subject": subject, "other": other}


def tags_on(view: MonthView, day: date) -> list[DateTag]:
    cell = view.cell(day)
    return [tag for tag in cell.findChildren(DateTag) if tag.item is not None and tag.isVisibleTo(cell)]


def make_deadlines(conn, views: dict | None = None) -> tuple[DeadlinesPage, list]:
    kept = []
    page = DeadlinesPage(conn, dates_control.DatesControl(conn, Path(".")), True, views if views is not None else {})
    MADE.append(page)
    page.keep = lambda path, value: kept.append((path, value))
    page.today = lambda: MONDAY
    page.refresh()
    return page, kept


# ----- the month -----

def test_the_grid_has_whole_weeks_from_monday(qapp, monkeypatch):
    days = grid_days(date(2026, 11, 1))           # 1 November 2026 is a Sunday
    assert days[0] == date(2026, 10, 26) and days[-1] == date(2026, 12, 6) and len(days) == 42
    assert all(day.weekday() == number % 7 for number, day in enumerate(days))
    assert len(grid_days(date(2027, 2, 1))) == 28  # February 2027: Monday 1 to Sunday 28
    assert add_months(date(2026, 12, 1), 1) == date(2027, 1, 1) and add_months(date(2026, 1, 1), -1) == date(2025, 12, 1)
    # Monday first in every language (the user's answer); Qt mirrors the grid in Arabic by itself.
    for language in ("en", "fr", "ar"):
        monkeypatch.setattr(i18n, "LANGUAGE", language)
        view = MonthView()
        MADE.append(view)
        view.set_dates([], MONDAY, month=MONDAY)
        assert view.grid.itemAtPosition(0, 0).widget().text() == local_date(date(2026, 11, 23), "ddd").rstrip(".")
        assert view.grid.itemAtPosition(1, 0).widget().day == date(2026, 10, 26)


def test_the_deadlines_month_shows_each_date_on_its_day(qapp):
    conn = db.connect(":memory:")
    month_data(conn)
    page, kept = make_deadlines(conn)
    assert page.view == "list" and not page.month_part.isVisibleTo(page)
    visible(page, QPushButton, "deadlines_view:month")[0].click()
    assert kept == [(("dates_view", "deadlines"), "month")] and page.views["deadlines"] == "month"
    page.refresh(MONDAY)
    view = page.month
    assert view.title.text() == local_date(MONDAY, "MMMM yyyy")
    today = view.cell(MONDAY)
    assert today.property("today") == "true" and today.property("chosen") == "true"
    late, = tags_on(view, MONDAY - timedelta(days=2))
    assert late.state == "late" and late.item.title == "Rendu en retard"
    ticked, = tags_on(view, MONDAY - timedelta(days=5))
    assert ticked.state == "done"
    # A full day: three tags, then "+1" (the ones still to do first).
    full = view.cell(MONDAY + timedelta(days=3))
    titles = [tag.item.title for tag in tags_on(view, MONDAY + timedelta(days=3))]
    assert titles == ["Rendu TP 2", "Rendu TP 4", "Rendu TP 1"]   # by subject, then title
    (more,) = [label for label in full.findChildren(QLabel, "month_more") if label.isVisibleTo(full)]
    assert more.text() == t("month_more", count=1)
    # Its title under the mouse: all of it.
    assert "Rendu TP 2" in tags_on(view, MONDAY + timedelta(days=3))[0].toolTip()
    # A click on the day: its dates under the month, as the list's rows.
    view.cell(MONDAY + timedelta(days=3)).clicked.emit(MONDAY + timedelta(days=3))
    page.refresh(MONDAY)
    rows = [card for card in visible(page, QFrame) if card.objectName().startswith("date:")]
    assert len(rows) == 4
    assert visible(page, QLabel, "month_day_title")[0].text().startswith(long_date(MONDAY + timedelta(days=3)))
    # The next month: the date to check is dashed; no day chosen there.
    view.go(1)
    page.refresh(MONDAY)
    (exam,) = tags_on(view, date(2026, 12, 3))
    assert exam.item.to_check and page.chosen_day is None
    assert t("month_choose_day") in texts(page)
    # The arrows also go back to past months, and "Today" comes back.
    view.go(-3)
    assert view.month == date(2026, 9, 1) and view.back.isVisibleTo(view)
    view.go(0)
    assert view.month == month_start(MONDAY)


def test_the_subject_cards_still_choose_on_the_month(qapp):
    conn = db.connect(":memory:")
    ids = month_data(conn)
    page, _ = make_deadlines(conn, {"deadlines": "month"})
    assert page.month_part.isVisibleTo(page)
    assert len(tags_on(page.month, MONDAY + timedelta(days=3))) == 3
    page.cards.choose(ids["other"])
    page.refresh(MONDAY)
    assert [tag.item.title for tag in tags_on(page.month, MONDAY + timedelta(days=3))] == ["Rendu TP 1", "Rendu TP 3"]
    assert tags_on(page.month, MONDAY - timedelta(days=2)) == []


def test_holidays_and_vacations_are_shaded_with_their_name(qapp):
    conn = db.connect(":memory:")
    month_data(conn)
    planner.add_vacation(conn, date(2026, 12, 21), date(2027, 1, 3), "rest", "Noël")
    page, _ = make_deadlines(conn, {"deadlines": "month"})
    page.month.go(1)   # December
    page.refresh(MONDAY)
    holiday = page.month.cell(date(2026, 12, 8))     # Immaculée Conception (config's extra holidays)
    assert holiday.property("shade") == "true" and t("day_holiday") in holiday.toolTip()
    vacation = page.month.cell(date(2026, 12, 22))
    assert vacation.property("shade") == "true" and "Noël" in vacation.toolTip()
    assert page.month.cell(date(2026, 12, 9)).property("shade") == "false"


def test_the_choice_is_kept_in_config_json(qapp, tmp_path):
    conn = db.connect(":memory:")
    month_data(conn)
    path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config_path=path)
    MADE.append(window)
    window.show_page(PAGE_DEADLINES)
    visible(window.deadlines_page, QPushButton, "deadlines_view:month")[0].click()
    assert json.loads(path.read_text(encoding="utf-8"))["dates_view"] == {"today": "list", "deadlines": "month"}
    window.close()


# ----- Today's card -----

def make_today(conn, views: dict | None = None) -> tuple[TodayPage, list]:
    page = TodayPage(conn, Progress(), Practice(), views=views if views is not None else {})
    MADE.append(page)
    page.clock = lambda: EVENING
    messages = []
    page.done.connect(messages.append)
    page.refresh()
    return page, messages


def test_todays_month_shows_two_dates_a_day_and_a_click_opens_the_deadlines_page(qapp, tmp_path):
    conn = db.connect(":memory:")
    month_data(conn)
    page, _ = make_today(conn)
    visible(page, QPushButton, "today_view:month")[0].click()
    assert page.dates_views["today"] == "month"
    (view,) = visible(page, MonthView, "today_month")
    full = view.cell(MONDAY + timedelta(days=3))
    assert len(tags_on(view, MONDAY + timedelta(days=3))) == 2
    (more,) = [label for label in full.findChildren(QLabel, "month_more") if label.isVisibleTo(full)]
    assert more.text() == t("month_more", count=2)
    asked = []
    page.day_requested.connect(asked.append)
    full.clicked.emit(full.day)
    assert asked == [MONDAY + timedelta(days=3)]
    # The main window: Deadlines & Exams on that day, in Month, every subject.
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.deadlines_page.cards.current = 2
    window.show_dates_day(MONDAY + timedelta(days=3))
    deadlines = window.deadlines_page
    assert window.pages.currentWidget() is deadlines and deadlines.view == "month"
    assert deadlines.cards.current == 0 and deadlines.chosen_day == MONDAY + timedelta(days=3)
    window.close()


# ----- O20: Today and Week alike -----

def test_the_days_arrows_change_the_blocks_and_keep_every_date(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [50] * 12)
    add_date(conn, file_id, "rendu", MONDAY + timedelta(days=4), "Rendu 1")
    page, _ = make_today(conn)
    assert tiles(page) == ["19:15", "20:15"]
    before = [line.objectName() for line in visible(page, QFrame) if line.objectName().startswith("today_date:")]
    assert not visible(page, QPushButton, "day_before")[0].isEnabled()
    visible(page, QPushButton, "day_after")[0].click()
    settle(page)
    tuesday = MONDAY + timedelta(days=1)
    assert visible(page, QLabel, "day_title")[0].text() == long_date(tuesday)
    assert tiles(page) == [f"{tuesday.isoformat()}:19:15", f"{tuesday.isoformat()}:20:15"]
    # The dates card keeps every date not done yet (the user's answer).
    after = [line.objectName() for line in visible(page, QFrame) if line.objectName().startswith("today_date:")]
    assert after == before
    assert t("reviews_day_title", date=local_date(tuesday, "ddd d MMM")) in texts(page)
    visible(page, QPushButton, "back_today")[0].click()
    settle(page)
    assert tiles(page) == ["19:15", "20:15"]


def test_day_off_is_for_the_day_shown(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [50] * 12)
    page, messages = make_today(conn)
    page.go(2)
    wednesday = MONDAY + timedelta(days=2)
    assert not page.day_off_button.isChecked() and page.day_off_button.toolTip() == t("day_off_tip_then")
    page.day_off_button.click()
    settle(page)
    assert [row[0] for row in conn.execute("SELECT day FROM days_off")] == [wednesday.isoformat()]
    assert page.day_off_button.isChecked() and tiles(page) == []
    assert t("blocks_day_off_then") in texts(page)
    assert messages == [t("toast_day_off_then", date=local_date(wednesday, "ddd d MMM"))]
    page.go(0)
    assert not page.day_off_button.isChecked() and tiles(page) == ["19:15", "20:15"]
    # In the week: today's.
    page.show_view(1)
    page.day_off_button.click()
    assert {row[0] for row in conn.execute("SELECT day FROM days_off")} == {MONDAY.isoformat(), wednesday.isoformat()}
    assert messages[-1] == t("toast_day_off")


class WeekPractice(Practice):
    """Today's reviews, and the questions due on the next days."""

    def due_days(self, first: date, last: date) -> dict:
        found = {MONDAY + timedelta(days=2): 4, MONDAY + timedelta(days=9): 7}
        return {day: count for day, count in found.items() if first <= day <= last}


def test_the_week_shows_the_same_cards_for_seven_days(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [50] * 30)
    add_date(conn, file_id, "rendu", MONDAY - timedelta(days=2), "Rendu en retard")   # last week, not done
    add_date(conn, file_id, "rendu", MONDAY + timedelta(days=3), "Rendu de la semaine")
    add_date(conn, file_id, "rendu", MONDAY + timedelta(days=10), "Rendu suivant")
    page = TodayPage(conn, Progress(), WeekPractice(reviews=5), views={})
    MADE.append(page)
    page.clock = lambda: EVENING
    page.show_view(1)
    # The week's dates, the late ones first; a later week only its own.
    titles = [line.objectName() for line in visible(page, QFrame) if line.objectName().startswith("today_date:")]
    assert len(titles) == 2 and "rendu" in titles[0]
    shown = texts(visible(page, QFrame, "dates")[0])
    assert t("week_dates_title") in shown and "Rendu en retard" in shown and "Rendu suivant" not in shown
    # The seven days' blocks by day, from today; the reviews of the week.
    assert visible(page, QFrame, f"day:{MONDAY.isoformat()}") and not visible(page, QFrame, "day:2026-11-15")
    assert t("reviews_about", count=9) in texts(visible(page, QFrame, "reviews")[0])
    assert visible(page, QPushButton, "start_reviews")
    page.go(1)
    settle(page)
    shown = texts(visible(page, QFrame, "dates")[0])
    assert "Rendu suivant" in shown and "Rendu en retard" not in shown
    reviews = visible(page, QFrame, "reviews")[0]
    assert t("reviews_about", count=7) in texts(reviews) and not visible(reviews, QPushButton, "start_reviews")
    assert visible(page, QFrame, "vacations")


def test_the_due_days_of_the_practice_questions(qapp):
    from app import practice_store
    from tests.test_exam_mode import add_questions

    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [40])
    add_questions(conn, lecture, 5)
    conn.execute("UPDATE cards SET due_date = '2026-11-18'")
    conn.execute("UPDATE cards SET due_date = '2026-11-20' WHERE id = (SELECT MIN(id) FROM cards)")
    found = practice_store.due_days(conn, "fake", MONDAY, MONDAY + timedelta(days=6), limit=3)
    assert found == {date(2026, 11, 18): 3, date(2026, 11, 20): 1}


def test_a_week_tile_and_the_checkbox_still_work(qapp, monkeypatch):
    monkeypatch.setattr(dates_store, "_now", lambda: EVENING.isoformat(timespec="seconds"))
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [50] * 4)
    add_date(conn, file_id, "rendu", MONDAY + timedelta(days=1), "Rendu 1")
    page, _ = make_today(conn)
    page.show_view(1)
    ticked = []
    page.date_done.connect(lambda item, done: ticked.append((item.title, done)))
    visible(page, QCheckBox, "date_done")[0].click()
    assert ticked == [("Rendu 1", True)]
