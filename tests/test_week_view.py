"""Checks for Stage 12c, the week view: rest and study vacations, the "behind" warning, adding and deleting a vacation,
and the Today | Week switch with its arrows. O20 (stage 6): the week is the Today page itself, for seven days. A
pretend moment: Monday 16 November 2026, 18:00."""
from datetime import date

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QFrame, QLabel, QPushButton

from app import db, planner
from app.i18n import t
from app.ui.date_rows import local_date
from app.ui.plan_widgets import BlockTile
from app.ui.today_page import TodayPage
from app.ui.widgets import ElidedLabel
from tests.test_planner import add_date, add_document, add_subject
from tests.test_today_page import MADE, EVENING, Practice, Progress, press, texts, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)


def make_view(conn) -> tuple[TodayPage, list]:
    """The Today page in its week view (O20: the same cards for seven days)."""
    page = TodayPage(conn, Progress(), Practice())
    MADE.append(page)
    page.clock = lambda: EVENING
    messages = []
    page.done.connect(messages.append)
    page.show_view(1)
    return page, messages


def blocks_on(view: TodayPage, day: str) -> list:
    return [tile for tile in visible(view, BlockTile) if tile.objectName().startswith(f"block:{day}:")]


def test_a_rest_vacation_empties_its_days_and_a_study_one_plans_them_like_a_weekend(qapp):
    # The "Works when" of 12c (its first half).
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [50] * 60, found=date(2026, 11, 1))
    planner.add_vacation(conn, date(2026, 11, 23), date(2026, 11, 24), "rest", "Pause")
    planner.add_vacation(conn, date(2026, 11, 25), date(2026, 11, 26), "study")
    view, _ = make_view(conn)
    assert len(blocks_on(view, "2026-11-16")) == 2   # this Monday evening
    view.go(1)
    assert blocks_on(view, "2026-11-23") == [] and blocks_on(view, "2026-11-24") == []
    assert len(blocks_on(view, "2026-11-25")) == 5 and len(blocks_on(view, "2026-11-26")) == 5
    assert len(blocks_on(view, "2026-11-27")) == 2   # a normal Friday
    (rest_day,) = visible(view, QFrame, "day:2026-11-23")
    assert any(t("day_rest") in text and "Pause" in text for text in texts(rest_day))


def test_the_behind_warning_shows_with_a_pretend_date(qapp):
    # The "Works when" of 12c (its second half): 10 blocks of work for an exam on Wednesday.
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [50] * 10)
    add_date(conn, lecture, "examen", date(2026, 11, 18), "Examen")
    view, _ = make_view(conn)
    (behind,) = visible(view, QFrame, "behind")
    shown = texts(behind)
    assert t("behind_title") in shown and t("behind_fit_group", count=1) in shown
    (name,) = visible(behind, ElidedLabel, "behind_name")
    assert name.full_text == "Analyse: C1.pdf"
    # O20: the same warning in the day's view.
    view.show_view(0)
    assert visible(view, QFrame, "behind")
    # The same exam in a month: no warning.
    conn.execute("UPDATE deadlines SET due_date = '2026-12-16'")
    view.refresh()
    assert visible(view, QFrame, "behind") == []


def test_add_and_delete_a_vacation(qapp):
    conn = db.connect(":memory:")
    view, messages = make_view(conn)
    assert t("vacations_empty") in texts(visible(view, QFrame, "vacations")[0])

    def answer(dialog) -> bool:
        dialog.name_edit.setText("Noël")
        dialog.first_edit.setDate(QDate(2027, 1, 3))
        dialog.last_edit.setDate(QDate(2026, 12, 21))   # the days in any order
        dialog.study.setChecked(True)
        return True

    view.ask = answer
    visible(view, QPushButton, "add_vacation")[0].click()
    row = conn.execute("SELECT * FROM vacations").fetchone()
    assert (row["first_day"], row["last_day"], row["kind"], row["title"]) == ("2026-12-21", "2027-01-03", "study", "Noël")
    assert messages == [t("toast_vacation", first=local_date(date(2026, 12, 21), "d MMM"),
                          last=local_date(date(2027, 1, 3), "d MMM"))]
    (card,) = visible(view, QFrame, "vacations")
    assert any("Noël" in text for text in texts(card)) and t("vacation_kind_study") in texts(card)
    # O20: the vacations are in the day's view too.
    view.show_view(0)
    assert visible(view, QPushButton, f"delete_vacation:{row['id']}")
    visible(view, QPushButton, f"delete_vacation:{row['id']}")[0].click()
    assert conn.execute("SELECT COUNT(*) FROM vacations").fetchone()[0] == 0
    assert messages[-1] == t("toast_vacation_deleted")
    # "Cancel": nothing is saved.
    view.ask = lambda dialog: False
    visible(view, QPushButton, "add_vacation")[0].click()
    assert conn.execute("SELECT COUNT(*) FROM vacations").fetchone()[0] == 0


def test_the_today_week_switch_and_the_arrows(qapp, monkeypatch):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [50] * 6)
    progress = Progress()
    page = TodayPage(conn, progress, Practice())
    MADE.append(page)
    page.clock = lambda: EVENING
    page.refresh()
    visible(page, QPushButton, "view_week")[0].click()
    assert page.span == 1

    def title() -> str:
        return visible(page, QLabel, "week_title")[0].text()

    first = local_date(date(2026, 11, 16), "d MMM")
    assert title() == t("week_range", first=first, last=local_date(date(2026, 11, 22), "d MMM"))
    assert not visible(page, QPushButton, "week_before")[0].isEnabled()
    visible(page, QPushButton, "week_after")[0].click()
    assert title().startswith(local_date(date(2026, 11, 23), "d MMM"))
    visible(page, QPushButton, "this_week")[0].click()
    assert title().startswith(first)
    # A block of the week shows its details, like on Today (H4); "Start the timer" starts it.
    monkeypatch.setattr("app.ui.today_page.question", lambda *_args, **_kwargs: "start")
    press(blocks_on(page, "2026-11-17")[0])
    assert len(progress.started) == 1
    visible(page, QPushButton, "view_today")[0].click()
    assert page.span == 0
