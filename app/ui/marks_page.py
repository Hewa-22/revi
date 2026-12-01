"""
The Marks page (Stage 15): the average of all subjects (each counted by its weight, e.g. its ECTS
credits), then each subject's marks card. A card's name opens the subject's page; since N1 (stage 7) a
subject's marks are only here: `show_subject()` brings its card into view.
"""
from functools import partial

import shiboken6
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from app import i18n, marks
from app.i18n import t
from app.ui.marks_card import MarksCard
from app.ui.theme import theme
from app.ui.two_panes import empty_state, label, muted
from app.ui.widgets import Card, clear_layout, fill_page, hold_scroll, page_layout, scroll_body


class MarksPage(QWidget):
    """Every subject's marks, and their average."""

    subject_requested = Signal(str)   # a card's name: the subject's page

    def __init__(self, control, parent=None):
        super().__init__(parent)
        self.control = control
        self._shown = None
        self.cards: dict[int, MarksCard] = {}   # subject id -> its card
        page, layout, self.eyebrow, _heading, _actions = page_layout(t("nav_marks"), t("page_help_marks"))
        self.body, self.scroll = scroll_body(layout, theme.size("space-lg"))
        fill_page(self, page)

    def refresh(self) -> None:
        states = self.control.states()
        # Only built again when something it shows changed: a field you are typing in stays.
        shown = (theme.current().mode, i18n.LANGUAGE, self.control.today(), repr(states))
        if shown == self._shown:
            return
        self._shown = shown
        waiting = sum(len(state.waiting) for state in states)
        self.eyebrow.set_full_text(t("marks_eyebrow", count=waiting) if waiting else t("marks_eyebrow_none"))
        hold_scroll(self.body)   # K11: after a click the page stays where you were
        clear_layout(self.body)
        if not states:
            self.body.addWidget(empty_state("chart-line", t("nav_marks"), t("marks_no_subjects")))
            return
        self.body.addWidget(self._summary(states))
        self.cards = {}
        for state in states:
            card = MarksCard(state, self.control, with_title=True)
            card.subject_requested.connect(self.subject_requested)
            self.body.addWidget(card)
            self.cards[state.subject_id] = card

    def show_subject(self, subject_id: int) -> None:
        """N1: one subject's card comes into view (a mark's pop-up opened the page), once the page has its size."""
        card = self.cards.get(subject_id)
        if card is not None:
            QTimer.singleShot(0, partial(self._scroll_to, card))

    def _scroll_to(self, card: MarksCard) -> None:
        if shiboken6.isValid(card) and shiboken6.isValid(self):
            self.scroll.ensureWidgetVisible(card, 0, 0)

    def _summary(self, states: list) -> Card:
        """The average of all subjects."""
        average, count = marks.overall(states)
        box = Card()
        box.setObjectName("overall")
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-lg"))
        number = label(marks.grade_text(marks.round_grade(average, 0)) if average is not None else "—", "hero",
                       wrap=False)
        number.setObjectName("overall_average")
        row.addWidget(number)
        texts = QVBoxLayout()
        texts.setSpacing(theme.size("space-xs"))
        texts.addWidget(label(t("marks_overall_title"), "strong"))
        texts.addWidget(muted(t("marks_overall_count", count=count) if count else t("marks_overall_none"), "small"))
        row.addLayout(texts, stretch=1)
        box.layout().addLayout(row)
        return box
