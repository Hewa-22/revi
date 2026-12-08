"""
K15 and K16 (the sixth round): the subjects as small cards above a page's list, each in its colour with
what matters on it ("3 to do · 1 late · next Fri 27 Nov, 23:59"); a click chooses one. They replace the
subject menu of the Deadlines and Activities pages (with an "All" card first), and the long list of the
Practice page.
"""
from functools import partial

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from app import i18n
from app.ui.plan_widgets import dot_label
from app.ui.theme import theme
from app.ui.two_panes import FlowLayout, label, muted
from app.ui.widgets import Card, clear_layout

CARD_WIDTH = 230   # every card the same width: a tidy grid


class SubjectCards(QWidget):
    """The cards; `chosen` tells which one you clicked (its subject id; 0: "All")."""

    chosen = Signal(int)

    def __init__(self, parent=None, allow_none: bool = False):
        """`allow_none` (the Practice page, K16): no card chosen (0) is allowed, and a click on the chosen card
        unchooses it."""
        super().__init__(parent)
        self.flow = FlowLayout(self, theme.size("space-sm"))
        self.allow_none = allow_none
        self.current = 0
        self._shown = None

    def fill(self, cards: list[tuple[int, str, int | None, str]]) -> None:
        """(subject id, or 0 for "All"; its name; its colour, None for "All"; its line of facts). Built again only
        when what it shows changed; a chosen subject that is gone gives "All" (or the first card)."""
        ids = [card[0] for card in cards]
        if self.current not in ids and not (self.allow_none and self.current == 0):
            self.current = 0 if 0 in ids or self.allow_none or not ids else ids[0]
        shown = (theme.current().mode, i18n.LANGUAGE, self.current, tuple(cards))
        if shown == self._shown:
            return
        self._shown = shown
        clear_layout(self.flow)
        for subject_id, name, color, facts in cards:
            box = Card(shadow=False, clickable=True)
            box.setObjectName(f"subject_card:{subject_id}")
            box.setProperty("compact", "true")
            box.setProperty("chosen", "true" if subject_id == self.current else "false")
            box.setFixedWidth(CARD_WIDTH)
            space = theme.size("space-sm")
            box.layout().setContentsMargins(space + 2, space, space + 2, space)
            box.layout().setSpacing(2)
            top = QHBoxLayout()
            top.setSpacing(theme.size("space-xs"))
            if color is not None:
                top.addWidget(dot_label(color))
            top.addWidget(label(name, "strong", wrap=False), stretch=1)
            box.layout().addLayout(top)
            line = muted(facts, "small")
            line.setObjectName("subject_card_facts")
            box.layout().addWidget(line)
            box.clicked.connect(partial(self.choose, subject_id))
            self.flow.addWidget(box)
        self._even()

    def _even(self) -> None:
        """The same height for all: the line of facts keeps room for two lines (once styled: its real font)."""
        for number in range(self.flow.count()):
            line = self.flow.itemAt(number).widget().findChild(QLabel, "subject_card_facts")
            if line is not None:
                line.setMinimumHeight(2 * line.fontMetrics().lineSpacing())

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange):
            self._even()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._even()   # the theme's fonts are known now

    def choose(self, subject_id: int) -> None:
        """Your click (or a test's): this card is chosen; the page shows its list. With `allow_none`, a click on
        the chosen card unchooses it."""
        self.current = 0 if self.allow_none and subject_id == self.current else subject_id
        self._shown = None
        self.chosen.emit(subject_id)


def cards_row(layout) -> SubjectCards:
    """C3d: the Deadlines and Activities pages' cards ("All" first), above their list with the page's side margins,
    added to the page's `layout`."""
    cards = SubjectCards()
    cards.setObjectName("subject_cards")
    row = QVBoxLayout()
    margin = theme.size("space-xxl")
    row.setContentsMargins(margin, 0, margin, theme.size("space-xs"))
    row.addWidget(cards)
    layout.addLayout(row)
    return cards
