"""Checks for the layouts of cards (N1, stage 7): CardGrid (equal columns, one when narrow) and TrackBoard (a wide
track and a narrow one beside it, one column when narrow); neither asks for more width than its widest card."""
import pytest
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QWidget

from app.ui.boards import FULL, MAIN, SIDE, CardGrid, TrackBoard

MADE = []


class Box(QWidget):
    """A card of a fixed least width and height."""

    def __init__(self, width: int, height: int):
        super().__init__()
        self.least = QSize(width, height)

    def sizeHint(self) -> QSize:
        return self.least

    def minimumSizeHint(self) -> QSize:
        return self.least


@pytest.fixture(autouse=True)
def delete_holders():
    yield
    while MADE:
        MADE.pop().deleteLater()


def make(kind, *pairs, **options):
    """A widget with the layout `kind` holding these (box, value) pairs."""
    widget = QWidget()
    MADE.append(widget)
    layout = kind(widget, **options)
    for box, value in pairs:
        layout.add(box, value)
    return widget, layout


def place(widget, width: int, rtl: bool = False) -> int:
    """Lay the cards out at this width now; returns the height they need."""
    widget.setLayoutDirection(Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight)
    layout = widget.layout()
    height = layout.heightForWidth(width)
    layout.setGeometry(QRect(0, 0, width, height))
    return height


def test_a_grid_puts_two_cards_in_a_row_or_one_when_narrow(qapp):
    boxes = [Box(120, 50), Box(120, 80), Box(120, 30)]
    widget, grid = make(CardGrid, *[(box, None) for box in boxes], columns=2, spacing=10, least=100)
    assert grid.minimumSize().width() == 120   # its widest card, never the two side by side
    assert place(widget, 300) == 80 + 10 + 30
    assert [box.geometry().topLeft().toTuple() for box in boxes] == [(0, 0), (155, 0), (0, 90)]
    assert boxes[0].height() == boxes[1].height() == 80   # a row's cards are as tall as its tallest
    assert place(widget, 249) == 50 + 80 + 30 + 2 * 10   # two columns of 120 do not fit: one
    assert boxes[0].width() == 249
    # In Arabic the first card is on the right.
    place(widget, 300, rtl=True)
    assert boxes[0].geometry().x() == 155 and boxes[1].geometry().x() == 0
    # A card across both columns has a row of its own.
    first, both, last = Box(50, 10), Box(50, 20), Box(50, 30)
    widget, _wide = make(CardGrid, (first, None), (both, 2), (last, None), columns=2, spacing=10)
    assert place(widget, 300) == 10 + 20 + 30 + 2 * 10 and both.width() == 300


def test_a_board_has_a_wide_and_a_narrow_track_or_one_column(qapp):
    week, dates, notes = Box(200, 300), Box(100, 120), Box(100, 50)
    widget, board = make(TrackBoard, (week, MAIN), (dates, SIDE), (notes, SIDE), spacing=12)
    assert board.minimumSize().width() == 200
    assert place(widget, 612) == 300   # the main track is taller than the side's two cards
    assert week.geometry().getRect() == (0, 0, 400, 300) and dates.geometry().getRect() == (412, 0, 200, 120)
    assert notes.geometry().y() == 132
    # A third of 300 is less than the side's widest card: one column, in their order.
    assert place(widget, 300) == 300 + 120 + 50 + 2 * 12 and dates.geometry().y() == 312 and dates.width() == 300
    # In Arabic the main track is on the right.
    place(widget, 612, rtl=True)
    assert week.geometry().x() == 212 and dates.geometry().x() == 0
    # A track with no card: the other takes the whole width.
    dates.hide()
    notes.hide()
    place(widget, 612)
    assert week.width() == 612


def test_arranging_again_keeps_each_cards_item(qapp):
    # The batch of checks of stage 7: a card taken out and put back got a new item, and Qt follows a widget's changes
    # in its first item only: the subject page's opened week stayed 0 px tall. arrange() keeps the items.
    week, dates, notes = Box(200, 300), Box(100, 120), Box(100, 50)
    widget, board = make(TrackBoard, (week, MAIN), (dates, SIDE), spacing=12)
    items = {id(board.itemAt(number).widget()): board.itemAt(number) for number in range(board.count())}
    board.arrange([(dates, FULL), (notes, SIDE), (week, MAIN)])
    assert [board.itemAt(number).widget() for number in range(board.count())] == [dates, notes, week]
    assert board.values == [FULL, SIDE, MAIN]
    assert board.itemAt(0) is items[id(dates)] and board.itemAt(2) is items[id(week)]
    board.arrange([(week, MAIN)])   # the others leave the layout
    assert board.count() == 1 and board.itemAt(0) is items[id(week)]


def test_a_board_card_across_both_tracks_starts_a_new_band(qapp):
    dates, blocks, wide, subjects, reviews = Box(100, 40), Box(50, 90), Box(50, 20), Box(100, 30), Box(50, 30)
    widget, board = make(TrackBoard, (dates, MAIN), (blocks, SIDE), (wide, FULL), (subjects, MAIN), (reviews, SIDE),
                         spacing=10)
    place(widget, 610)
    # Each card as tall as it needs (the user's choice of 2026-11-26): the dates are not stretched to the blocks.
    assert dates.height() == 40 and blocks.height() == 90
    assert wide.geometry().getRect() == (0, 100, 610, 20)   # the band ends under its taller column
    assert subjects.geometry().y() == reviews.geometry().y() == 130
    board.set_value(wide, SIDE)
    place(widget, 610)
    # Two independent columns: the subjects right under the dates, the wide card under the blocks.
    assert subjects.geometry().y() == 50 and wide.width() == 200 and wide.geometry().y() == 100
