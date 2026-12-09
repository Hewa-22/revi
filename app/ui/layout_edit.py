"""
N2 (stage 7), "Edit layout": the cards of a page (Today, a subject's page) in the order, the size and the place you
choose, kept in config.json's "layouts" (one list per page). A page gives its cards (a key -> the widget) each time it
builds them; `LayoutEditor` puts them into the page's TrackBoard in the layout. In edit mode each card gets a small
bar over its top corner: before, after, smaller, bigger, and hide (or show). "Back to the original" forgets the page's
layout. The three sizes: one column (the narrow track), two (the wide one), the whole width.
"""
from dataclasses import dataclass
from functools import partial

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QWidget

from app.i18n import t
from app.ui.boards import FULL, MAIN, SIDE
from app.ui.theme import theme
from app.ui.two_panes import label
from app.ui.widgets import icon_button, small_button

SIZES = (SIDE, MAIN, FULL)   # smaller -> bigger


def layout_buttons(on_edit) -> tuple:
    """A page's "Edit layout" (pressed while you edit; its words then say "Done") and "Back to the original" (shown
    only while you edit). `on_edit(editing)`."""
    edit = icon_button(t("edit_layout"), "layout-grid")
    edit.setObjectName("edit_layout")
    edit.setCheckable(True)
    edit.setToolTip(t("edit_layout_tip"))
    edit.toggled.connect(on_edit)
    original = small_button(t("layout_original"), "undo")
    original.setObjectName("layout_original")
    original.hide()
    return edit, original


def show_editing(edit, original, editing: bool) -> None:
    edit.setText(t("layout_done") if editing else t("edit_layout"))
    original.setVisible(editing)


@dataclass
class Slot:
    card: str
    place: str
    hidden: bool = False


def layout_of(saved, original: list[tuple[str, str]], hideable) -> list[Slot]:
    """The layout to use: the saved one, read with care (a card it does not know is left out, a card it lacks comes
    where the original has it, a card that may not hide is shown), else the original."""
    keys = [card for card, _place in original]
    slots: list[Slot] = []
    for entry in saved if isinstance(saved, list) else []:
        try:
            card, place, hidden = entry
        except (TypeError, ValueError):
            continue
        if card in keys and place in SIZES and card not in [slot.card for slot in slots]:
            slots.append(Slot(card, place, bool(hidden) and card in hideable))
    for number, (card, place) in enumerate(original):
        if card not in [slot.card for slot in slots]:
            slots.insert(min(number, len(slots)), Slot(card, place))
    return slots


class EditBar(QFrame):
    """The small bar laid over a card's top corner in edit mode (at its end: on the left in Arabic)."""

    def __init__(self, card: QWidget, buttons: list, hidden: bool):
        super().__init__(card)
        self.setProperty("role", "edit_bar")
        row = QHBoxLayout(self)
        space = theme.size("space-xs")
        row.setContentsMargins(space, space, space, space)
        row.setSpacing(2)
        if hidden:
            row.addWidget(label(t("layout_hidden"), "small", wrap=False))
        for name, icon, words, action, enabled in buttons:
            button = small_button("", icon)
            button.setObjectName(f"layout_{name}")
            button.setToolTip(words)
            button.setEnabled(enabled)
            button.clicked.connect(action)
            row.addWidget(button)
        card.installEventFilter(self)
        self._place()
        self.show()

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutDirectionChange):
            self._place()
        return False

    def _place(self) -> None:
        card = self.parentWidget()
        size = self.sizeHint()
        margin = theme.size("space-sm")
        at_left = card.layoutDirection() == Qt.LayoutDirection.RightToLeft
        self.setGeometry(margin if at_left else card.width() - size.width() - margin, margin, size.width(),
                         size.height())
        self.raise_()


class LayoutEditor(QObject):
    """One page's cards and their layout. `layouts`: config.json's "layouts" (changed in place); `keep(path, value)`
    saves it quietly (the main window gives SettingsPage.keep)."""

    def __init__(self, page: str, board, original: list[tuple[str, str]], hideable, layouts: dict | None = None,
                 parent=None):
        super().__init__(parent)
        self.page = page
        self.board = board
        self.original = original
        self.hideable = set(hideable)
        self.layouts = layouts if layouts is not None else {}
        self.keep = None
        self.editing = False
        self.cards: dict[str, QWidget] = {}
        self.bars: list[EditBar] = []

    @property
    def slots(self) -> list[Slot]:
        return layout_of(self.layouts.get(self.page), self.original, self.hideable)

    def place(self, cards: dict[str, QWidget | None] | None = None) -> None:
        """The page built its cards (or the layout changed): put them on the board in the layout. A card that is not
        there now (Today's exams out of their revision days) is left out; a hidden one shows only in edit mode."""
        if cards is not None:
            self.cards = {key: widget for key, widget in cards.items() if widget is not None}
        self.cards = {key: widget for key, widget in self.cards.items() if shiboken6.isValid(widget)}
        slots = [slot for slot in self.slots if slot.card in self.cards]
        self.board.arrange([(self.cards[slot.card], slot.place) for slot in slots])
        for slot in slots:
            card, shown = self.cards[slot.card], self.editing or not slot.hidden
            # R9: a page that places its cards before its board is inside it: a card made visible with no parent would
            # be a window of its own; it shows with its page instead.
            if shown and card.parentWidget() is None:
                continue
            card.setVisible(shown)
        self._bars()

    def set_editing(self, editing: bool) -> None:
        self.editing = editing
        self.place()

    def _bars(self) -> None:
        for bar in self.bars:
            if shiboken6.isValid(bar):
                bar.hide()
                bar.deleteLater()
        self.bars = []
        if not self.editing:
            return
        present = [slot for slot in self.slots if slot.card in self.cards]
        for slot in present:
            place = SIZES.index(slot.place)
            buttons = [("before", "chevron-up", t("layout_before"), partial(self.move, slot.card, -1),
                        self._neighbour(present, slot, -1) is not None),
                       ("after", "chevron-down", t("layout_after"), partial(self.move, slot.card, 1),
                        self._neighbour(present, slot, 1) is not None),
                       ("smaller", "minus", t("layout_smaller"), partial(self.resize, slot.card, -1), place > 0),
                       ("bigger", "plus", t("layout_bigger"), partial(self.resize, slot.card, 1),
                        place < len(SIZES) - 1)]
            if slot.card in self.hideable:
                buttons.append(("show", "eye", t("layout_show"), partial(self.set_hidden, slot.card, False), True)
                               if slot.hidden else
                               ("hide", "x", t("layout_hide"), partial(self.set_hidden, slot.card, True), True))
            self.bars.append(EditBar(self.cards[slot.card], buttons, slot.hidden))

    @staticmethod
    def _neighbour(present: list[Slot], slot: Slot, step: int) -> Slot | None:
        """The card it swaps with: the next one that way in its own track (or across both); a card across both swaps
        with the next card whatever its track."""
        index = present.index(slot)
        others = present[index + 1:] if step > 0 else list(reversed(present[:index]))
        return next((other for other in others if slot.place == FULL or other.place in (slot.place, FULL)), None)

    def move(self, card: str, step: int) -> None:
        """Before (-1) or after (+1): it swaps its place in the order with the card next to it in its track."""
        slots = self.slots
        present = [slot for slot in slots if slot.card in self.cards]
        me = next(slot for slot in present if slot.card == card)
        other = self._neighbour(present, me, step)
        if other is None:
            return
        first, second = slots.index(me), slots.index(other)
        slots[first], slots[second] = slots[second], slots[first]
        self._save(slots)

    def resize(self, card: str, step: int) -> None:
        """Smaller (-1) or bigger (+1): one column, two, the whole width."""
        slots = self.slots
        slot = next(slot for slot in slots if slot.card == card)
        slot.place = SIZES[max(0, min(len(SIZES) - 1, SIZES.index(slot.place) + step))]
        self._save(slots)

    def set_hidden(self, card: str, hidden: bool) -> None:
        slots = self.slots
        slot = next(slot for slot in slots if slot.card == card)
        slot.hidden = hidden and card in self.hideable
        self._save(slots)

    def reset(self) -> None:
        """"Back to the original"."""
        self._save(None)

    def _save(self, slots: list[Slot] | None) -> None:
        value = [[slot.card, slot.place, slot.hidden] for slot in slots] if slots is not None else []
        self.layouts[self.page] = value
        if self.keep is not None:
            self.keep(("layouts", self.page), value)
        self.place()
