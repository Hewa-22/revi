"""Checks for R7 (round 2): Today's "You are behind" box that you can use. The late ones (their date is over) in a red
group of their own; a click on a row opens its page; "Done" (a lecture counts as studied before the app, a TP's
hand-in is ticked), with "Undo"; "Hide" (for today, until its date, or "Do not plan it", undone on the document's
page); "Fold" kept in config.json; "Show all". A pretend moment: Monday 16 November 2026, 18:00."""
from datetime import date, datetime, timedelta

from PySide6.QtWidgets import QFrame, QLabel, QPushButton

from app import already_studied, db, i18n, planner
from app.i18n import t
from app.ui.date_rows import local_date
from app.ui.main_window import PAGE_LECTURE, PAGE_TODAY, MainWindow
from app.ui.today_page import TodayPage
from app.ui.week_view import LATE_SHOWN, BehindBox
from app.ui.widgets import ElidedLabel
from tests.test_planner import MONDAY, add_date, add_document, add_subject, plan
from tests.test_today_page import EVENING, MADE, Practice, press, texts, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

WEDNESDAY = MONDAY + timedelta(days=2)


class Progress:
    """"Done" on a lecture: what ProgressControl.studied_before does (F3's mark), without its focus timer."""

    def __init__(self, conn):
        self.conn = conn

    def studied_before(self, file_id: int, studied: bool) -> None:
        already_studied.save(self.conn, {file_id} if studied else set(), [file_id], EVENING)


def make_page(conn, behind: dict | None = None, moment: datetime = EVENING) -> tuple[TodayPage, list]:
    page = TodayPage(conn, Progress(conn), Practice(), behind=behind)
    MADE.append(page)
    page.clock = lambda: moment
    said = []
    page.undoable.connect(lambda text, undo: said.append((text, undo)))
    page.refresh()
    return page, said


def box_of(page: TodayPage) -> BehindBox | None:
    boxes = visible(page, BehindBox)
    return boxes[0] if boxes else None


def row_ids(page: TodayPage) -> list[int]:
    box = box_of(page)
    return [int(frame.objectName().split(":")[1]) for frame in visible(box, QFrame)
            if frame.objectName().startswith("behind:")] if box else []


def work_of(page: TodayPage, file_id: int) -> planner.Work:
    return next(work for work in box_of(page).works if work.row["id"] == file_id)


def hide(page: TodayPage, file_id: int, choice: str) -> None:
    """A choice of a row's "Hide" menu (the menu itself is not shown)."""
    menu = box_of(page).hide_menu(work_of(page, file_id))
    next(action for action in menu.actions() if action.objectName() == choice).trigger()


def lectures(conn) -> tuple[int, int]:
    """Analyse's C1: 10 blocks of work for an exam on Wednesday (it does not fit); Physique's C2: to keep up by 8
    November (late: its date is over)."""
    soon = add_document(conn, add_subject(conn, "Analyse"), "C1.pdf", "cours", [50] * 10)
    add_date(conn, soon, "examen", WEDNESDAY, "Examen")
    old = add_document(conn, add_subject(conn, "Physique"), "C2.pdf", "cours", [50, 50], found=date(2026, 11, 1))
    return soon, old


def test_the_late_ones_come_first_in_a_red_group_and_a_click_opens_a_rows_page(qapp):
    conn = db.connect(":memory:")
    soon, old = lectures(conn)
    page, _ = make_page(conn)
    box = box_of(page)
    assert row_ids(page) == [old, soon]
    (late,) = visible(box, QLabel, "behind_late")
    assert late.property("tone") == "late" and late.text() == t("behind_late_group", count=1)
    assert t("behind_fit_group", count=1) in texts(box)
    assert visible(box, QFrame, f"behind:{old}")[0].property("state") == "late"
    assert visible(box, QFrame, f"behind:{soon}")[0].property("state") == ""
    (facts,) = visible(visible(box, QFrame, f"behind:{soon}")[0], ElidedLabel, "behind_facts")
    assert t("behind_kind_lecture") in facts.full_text
    opened = []
    page.document_requested.connect(opened.append)
    press(visible(box, QFrame, f"behind:{soon}")[0])
    assert opened == [soon]


def test_done_counts_a_lecture_as_studied_before_the_app_and_undo_takes_it_back(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [50] * 10)
    add_date(conn, lecture, "examen", WEDNESDAY, "Examen")
    page, said = make_page(conn)
    button = box_of(page).findChild(QPushButton, f"behind_done:{lecture}")
    assert button.toolTip() == t("behind_done_tip_study")
    button.click()
    assert conn.execute("SELECT studied_before FROM files WHERE id = ?", (lecture,)).fetchone()[0]
    assert box_of(page) is None                      # nothing is behind any more
    ((text, undo),) = said
    assert text == t("toast_behind_studied", name="C1.pdf")
    undo()
    assert conn.execute("SELECT studied_before FROM files WHERE id = ?", (lecture,)).fetchone()[0] is None
    assert row_ids(page) == [lecture]


def test_done_ticks_a_tps_hand_in(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Programming")
    tp = add_document(conn, subject, "TP1.pdf", "tp", [50] * 10)
    add_date(conn, tp, "rendu", WEDNESDAY, "Rendu TP1")
    page, _ = make_page(conn)
    ticked = []
    page.date_done.connect(lambda item, done: ticked.append((item.title, done)))
    button = box_of(page).findChild(QPushButton, f"behind_done:{tp}")
    assert button.toolTip() == t("behind_done_tip_hand_in")
    button.click()
    assert ticked == [("Rendu TP1", True)]


def test_hide_for_today_or_until_its_date(qapp):
    conn = db.connect(":memory:")
    soon, old = lectures(conn)
    page, said = make_page(conn)
    menu = box_of(page).hide_menu(work_of(page, soon))
    assert [action.objectName() for action in menu.actions()] == ["hide_today", "hide_until", "hide_never"]
    assert menu.actions()[1].text() == t("behind_hide_until", date=local_date(WEDNESDAY, "ddd d MMM"))
    # A late row's date is over: no "until its date".
    late_menu = box_of(page).hide_menu(work_of(page, old))
    assert [action.objectName() for action in late_menu.actions()] == ["hide_today", "hide_never"]
    hide(page, soon, "hide_today")
    assert row_ids(page) == [old]
    assert said[-1][0] == t("toast_behind_today", name="C1.pdf")
    tomorrow, said_then = make_page(conn, moment=EVENING + timedelta(days=1))
    assert row_ids(tomorrow) == [old, soon]           # the next day it is back
    hide(tomorrow, soon, "hide_until")
    assert row_ids(tomorrow) == [old]
    assert said_then[-1][0] == t("toast_behind_until", name="C1.pdf", date=local_date(WEDNESDAY, "ddd d MMM"))
    assert planner.hidden_rows(conn, WEDNESDAY) == {soon}
    # "Undo" puts back the choice it replaced ("for today", over on Tuesday): the row is back.
    said_then[-1][1]()
    assert row_ids(tomorrow) == [old, soon]


def test_do_not_plan_it_takes_the_document_out_of_the_plan(qapp):
    conn = db.connect(":memory:")
    soon, old = lectures(conn)
    page, said = make_page(conn)
    hide(page, soon, "hide_never")
    assert planner.not_planned(conn) == {soon}
    assert row_ids(page) == [old]
    assert said[-1][0] == t("toast_behind_never", name="C1.pdf")
    result = plan(conn)
    assert all(work.row["id"] != soon for block in result.blocks for work, _, _ in block.pieces)
    assert all(work.row["id"] != soon for work in planner.all_work(conn, planner.make_settings(), MONDAY))
    said[-1][1]()                                      # "Undo"
    assert planner.not_planned(conn) == set() and row_ids(page) == [old, soon]


def test_a_hidden_row_is_never_behind_until_its_day(qapp):
    conn = db.connect(":memory:")
    soon, _old = lectures(conn)
    planner.hide(conn, soon, MONDAY + timedelta(days=1), EVENING)
    assert [work.row["id"] for work in plan(conn).late if work.row["id"] == soon] == [soon]
    assert soon not in [work.row["id"] for work in plan(conn).behind]   # the weekly card counts these too
    assert soon in [work.row["id"] for work in plan(conn, today=MONDAY + timedelta(days=2), now=None).late]
    assert planner.hidden_rows(conn, MONDAY + timedelta(days=2)) == set()


def test_fold_makes_the_box_one_line_and_is_kept(qapp):
    conn = db.connect(":memory:")
    soon, old = lectures(conn)
    settings = {"folded": False}
    page, _ = make_page(conn, behind=settings)
    kept = []
    page.keep = lambda path, value: kept.append((path, value))
    box_of(page).findChild(QPushButton, "behind_fold").click()
    assert kept == [(("behind", "folded"), True)] and settings == {"folded": True}
    assert row_ids(page) == []
    (summary,) = visible(box_of(page), ElidedLabel, "behind_summary")
    assert summary.full_text == i18n.facts(t("behind_count_late", count=1), t("behind_count_fit", count=1))
    again, _ = make_page(conn, behind=settings)        # after a restart: still folded
    assert row_ids(again) == []
    box_of(again).findChild(QPushButton, "behind_unfold").click()
    assert row_ids(again) == [old, soon] and settings == {"folded": False}


def test_show_all_lists_every_row(qapp):
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    ids = [add_document(conn, subject, f"C{number}.pdf", "cours", [50] * 10) for number in range(1, 8)]
    add_date(conn, ids[0], "examen", WEDNESDAY, "Examen")   # it names no week: it covers every lecture
    page, _ = make_page(conn)
    assert len(row_ids(page)) == LATE_SHOWN
    more = box_of(page).findChild(QPushButton, "behind_all")
    assert more.text() == t("behind_show_all", count=7)
    more.click()
    assert sorted(row_ids(page)) == ids
    less = box_of(page).findChild(QPushButton, "behind_all")
    assert less.text() == t("behind_show_less")
    less.click()
    assert len(row_ids(page)) == LATE_SHOWN


def test_the_main_window_says_it_and_the_documents_page_plans_it_again(qapp, tmp_path):
    conn = db.connect(":memory:")
    soon, old = lectures(conn)
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    window.today_page.clock = lambda: EVENING
    window.show_page(PAGE_TODAY)
    # "Done" through the app's own progress control, and its "Undo".
    box_of(window.today_page).findChild(QPushButton, f"behind_done:{old}").click()
    assert window.toast.label.text() == t("toast_behind_studied", name="C2.pdf")
    assert window.toast.undo_now()
    assert conn.execute("SELECT studied_before FROM files WHERE id = ?", (old,)).fetchone()[0] is None
    # "Do not plan it": the document's page says so, with "Plan it again".
    hide(window.today_page, soon, "hide_never")
    assert window.toast.label.text() == t("toast_behind_never", name="C1.pdf")
    window.lecture_page.show_document(soon)
    window.show_page(PAGE_LECTURE)
    assert window.lecture_page.plan_hint.isVisibleTo(window.lecture_page)
    assert t("not_planned_text") in texts(window.lecture_page.plan_hint)
    window.lecture_page.findChild(QPushButton, "plan_again").click()
    assert planner.not_planned(conn) == set()
    assert not window.lecture_page.plan_hint.isVisibleTo(window.lecture_page)
    assert window.toast.label.text() == t("toast_plan_again", name="C1.pdf")
    window.close()
