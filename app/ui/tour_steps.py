"""
V6 (Revi): the steps of each page's tour (the user's answer of 2026-12-01: 14 tours of 2 to 4 steps; PLAN.md point
31). A step finds its part from the main window each time it is shown: most parts are built again with their page,
so no widget is kept. A step whose part is not there now is left out (app/ui/tour.py). A new page gets its tour here,
its texts tour_<page>_<step>_title and _text in the three languages, and its place in `test_tours.py`.
"""
from PySide6.QtCore import QRegularExpression
from PySide6.QtWidgets import QWidget

from app.ui.tour import Step, shown


def first(parent: QWidget | None, name: str = "", prefix: str = "") -> QWidget | None:
    """The first widget seen on its page with this name, or a name that starts with `prefix`: a page built again keeps
    its old widgets, hidden, until Qt deletes them."""
    if parent is None:
        return None
    pattern = QRegularExpression("^" + QRegularExpression.escape(prefix)) if prefix else name
    return next((widget for widget in parent.findChildren(QWidget, pattern) if shown(widget) is not None), None)


def _subjects_page(window) -> QWidget:
    return window.subject_grid.parentWidget()


def _marks_card(window) -> QWidget | None:
    return first(window.marks_page, prefix="marks:")


def _marks_buttons(window) -> list:
    card = _marks_card(window)
    return [first(card, name) for name in ("add_grade", "edit_parts", "use_proposal", "set_up_parts")]


def _inbox_row(window) -> QWidget | None:
    return first(window.inbox_page, prefix="message:")


def _inbox_buttons(window) -> list:
    row = _inbox_row(window)
    return [first(row, prefix="inbox:"), first(row, prefix="delete:")] if row is not None else []


def _lecture_item(window, start: str) -> QWidget | None:
    items = window.lecture_page.list.items
    return next((items[key] for key in items if key.startswith(start)), None)


def _deadlines_dates(window) -> QWidget:
    page = window.deadlines_page
    return page.list_part if shown(page.list_part) is not None else page.month_part


TOURS: dict[str, tuple[Step, ...]] = {
    "today": (
        Step("blocks", lambda window: window.today_page.layout_editor.cards.get("blocks")),
        Step("dates", lambda window: window.today_page.layout_editor.cards.get("dates")),
        Step("continue", lambda window: first(window.today_page, "continue_line")),
        Step("views", lambda window: [window.today_page.view_buttons.button(0).parentWidget(),
                                      window.today_page.edit_button]),
    ),
    "subjects": (
        Step("cards", lambda window: first(_subjects_page(window), prefix="subject:")),
        Step("add", lambda window: window.add_subject_button),
        Step("sites", lambda window: [window.update_button, window.cyberlearn_button]),
    ),
    "practice": (
        Step("today", lambda window: first(window.practice_page, "today")),
        Step("subjects", lambda window: first(window.practice_page, "subject_cards")),
    ),
    "deadlines": (
        Step("dates", _deadlines_dates),
        Step("subjects", lambda window: window.deadlines_page.cards),
        Step("views", lambda window: window.deadlines_page.view_switch),
        Step("add", lambda window: [window.deadlines_page.add_button, window.deadlines_page.export_button]),
    ),
    "activities": (
        Step("list", lambda window: window.activities_page.scroll),
        Step("add", lambda window: window.activities_page.add_button),
    ),
    "marks": (
        Step("card", _marks_card),
        Step("grade", _marks_buttons),
    ),
    "files": (
        Step("table", lambda window: window.table if shown(window.table) is not None else window.empty_label),
        Step("buttons", lambda window: [window.show_text_button, window.edit_name_button]),
    ),
    "ai": (
        Step("queue", lambda window: window.ai_page.queue_card),
        Step("files", lambda window: first(window.ai_page, "ai_files")),
        Step("products", lambda window: first(window.ai_page, "ai_products")),
        Step("start", lambda window: first(window.ai_page, "ai_bar")),
    ),
    "inbox": (
        Step("waiting", lambda window: [first(window.inbox_page, prefix="inbox_group:"), _inbox_row(window)]),
        Step("buttons", _inbox_buttons),
    ),
    "settings": (
        Step("sections", lambda window: first(window.settings_page, "settings:general")),
        Step("ais", lambda window: first(window.settings_page, "settings:ai_connection")),
        Step("help", lambda window: first(window.settings_page, prefix="help:")),
    ),
    "subject": (
        Step("header", lambda window: window.subject_page.header),
        Step("weeks", lambda window: list(window.subject_page.week_cards.values())),
        Step("week", lambda window: window.subject_page.group_area),
        Step("dates", lambda window: window.subject_page.dates_card if shown(window.subject_page.dates_card)
             is not None else window.subject_page.edit_button),
    ),
    "lecture": (
        Step("parts", lambda window: window.lecture_page.list),
        Step("explain", lambda window: first(window.lecture_page, "ai_menu") or _lecture_item(window, "section:")),
        Step("pack", lambda window: window.lecture_page.list.items.get("overview")),
        Step("notes", lambda window: window.lecture_page.list.items.get("notes")),
    ),
    "exam": (
        Step("days", lambda window: window.exam_page.hero),
        Step("left", lambda window: first(window.exam_page, "left") or first(window.exam_page, "covers")),
        Step("old", lambda window: first(window.exam_page, "old")),
    ),
    "mock": (
        Step("exercise", lambda window: first(window.mock_page, prefix="exercise:")),
        Step("tools", lambda window: [window.mock_page.timer_button, first(window.mock_page, "mock_pdf")]),
    ),
}
