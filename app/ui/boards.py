"""
Layouts of cards (N1, stage 7), which never ask for more width than their widest card: a narrow window gets one
column, never a page that scrolls sideways (O24).
  CardGrid    cards in equal columns (a week's documents, two in a row), one column when the room is too narrow
  TrackBoard  a page's cards in a wide track and a narrow one beside it (a subject's week and its Dates), a card
              across both (place "full"), and one column when the room is too narrow
"""
import shiboken6
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QLayout

MAIN, SIDE, FULL = "main", "side", "full"   # the places of a TrackBoard's cards


def _height(item, width: int) -> int:
    """An item's height at this width (a card whose texts wrap is taller when narrower)."""
    return item.heightForWidth(width) if item.hasHeightForWidth() else item.sizeHint().height()


class _Cards(QLayout):
    """What the two layouts share: their items, each with a value (a span, a place), and their least width."""

    default = None

    def __init__(self, parent=None, spacing: int = 8, least: int = 0):
        super().__init__(parent)
        self.items: list = []
        self.values: list = []
        self.least = least   # the narrowest a column may get, whatever its cards say
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item) -> None:
        self.items.append(item)
        self.values.append(self.default)

    def add(self, widget, value=None) -> None:
        self.addWidget(widget)
        if value is not None:
            self.values[-1] = value

    def set_value(self, widget, value) -> None:
        for number, item in enumerate(self.items):
            if item.widget() is widget:
                self.values[number] = value
                self.invalidate()

    def arrange(self, cards: list[tuple]) -> None:
        """Hold these (widget, value) pairs in this order; the other widgets leave the layout (they stay where they
        are, the page hides or deletes them). A widget held already keeps its item: Qt follows a widget's changes in
        its first item only, so a card taken out and put back kept an old height (the opened week was 0 px tall)."""
        wanted = {id(widget): number for number, (widget, _value) in enumerate(cards)}
        for index in reversed(range(len(self.items))):
            if id(self.items[index].widget()) not in wanted:
                shiboken6.delete(self.takeAt(index))
        held = {id(item.widget()) for item in self.items}
        for widget, _value in cards:
            if id(widget) not in held:
                self.addWidget(widget)
        values = {id(widget): value for widget, value in cards}
        self.items.sort(key=lambda item: wanted[id(item.widget())])
        self.values = [values[id(item.widget())] for item in self.items]
        self.invalidate()

    def count(self) -> int:
        return len(self.items)

    def itemAt(self, index: int):
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index: int):
        if 0 <= index < len(self.items):
            self.values.pop(index)
            return self.items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, move=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        # As narrow as its widest card: the others go under it.
        size = QSize(self.least, 0)
        for item in self._shown():
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _shown(self) -> list:
        return [item for item in self.items if not item.isEmpty()]

    def _widest(self, items) -> int:
        return max([self.least] + [item.minimumSize().width() for item in items])

    def _place(self, item, rect: QRect, area: QRect, rtl: bool) -> None:
        """Put an item at `rect` (measured from the area's start), mirrored in Arabic."""
        if rtl:
            rect = QRect(area.right() + 1 - (rect.x() - area.x()) - rect.width(), rect.y(), rect.width(),
                         rect.height())
        item.setGeometry(rect)

    def _area(self, rect: QRect) -> tuple[QRect, bool]:
        margins = self.contentsMargins()
        parent = self.parentWidget()
        rtl = parent is not None and parent.layoutDirection() == Qt.LayoutDirection.RightToLeft
        return rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom()), rtl

    def _arrange(self, rect: QRect, move: bool) -> int:
        raise NotImplementedError


class CardGrid(_Cards):
    """Cards in `columns` equal columns, row after row; the cards of a row are as tall as its tallest. A card's
    value is its span (1 by default; more: across several columns). When a column would be narrower than the widest
    card (or `least`), every card takes the whole width."""

    default = 1

    def __init__(self, parent=None, columns: int = 2, spacing: int = 8, least: int = 0):
        super().__init__(parent, spacing, least)
        self.columns = columns

    def columns_for(self, width: int) -> int:
        """All the columns when each card fits its share (a card across several columns shares its width with
        them), else one."""
        gap = self.spacing()
        spans = [(item, max(1, min(span or 1, self.columns))) for item, span in zip(self.items, self.values)
                 if not item.isEmpty()]
        column = max([self.least] + [(item.minimumSize().width() - (span - 1) * gap) / span for item, span in spans])
        return self.columns if self.columns * column + (self.columns - 1) * gap <= width else 1

    def _arrange(self, rect: QRect, move: bool) -> int:
        area, rtl = self._area(rect)
        items = [(item, value) for item, value in zip(self.items, self.values) if not item.isEmpty()]
        columns = self.columns_for(area.width())
        gap = self.spacing()
        column = (area.width() - (columns - 1) * gap) / columns
        rows, row, used = [], [], 0
        for item, span in items:
            span = max(1, min(span or 1, columns))
            if used + span > columns and row:
                rows.append(row)
                row, used = [], 0
            row.append((item, used, span))
            used += span
        if row:
            rows.append(row)
        y = area.y()
        for row in rows:
            sizes = [(item, round(start * (column + gap)), round(span * column + (span - 1) * gap))
                     for item, start, span in row]
            height = max(_height(item, width) for item, _x, width in sizes)
            if move:
                for item, x, width in sizes:
                    self._place(item, QRect(area.x() + x, y, width, height), area, rtl)
            y += height + gap
        bottom = y - gap if rows else y
        return bottom - rect.y() + self.contentsMargins().bottom()


class TrackBoard(_Cards):
    """A page's cards in two tracks: "main" (two thirds of the width) and "side" (one third), each a column of cards
    in their order, each card as tall as it needs (the two columns are independent: the user's choice of 2026-11-26,
    Today's short dates card had taken the long week's height); a "full" card goes across both and starts a new
    band. A band with cards in one track only gives them the whole width. When a track would be narrower than its
    widest card (or `least`), every card takes the whole width, one under the other, in their order."""

    default = MAIN

    def two_tracks(self, width: int) -> bool:
        shown = [(item, place) for item, place in zip(self.items, self.values) if not item.isEmpty()]
        main = [item for item, place in shown if place == MAIN]
        side = [item for item, place in shown if place == SIDE]
        if not main or not side:
            return True   # one track: nothing to share
        third = (width - self.spacing()) / 3
        return third >= self._widest(side) and 2 * third >= self._widest(main)

    def _arrange(self, rect: QRect, move: bool) -> int:
        area, rtl = self._area(rect)
        gap = self.spacing()
        shown = [(item, place) for item, place in zip(self.items, self.values) if not item.isEmpty()]
        y = area.y()
        if not self.two_tracks(area.width()):
            for item, _place in shown:
                height = _height(item, area.width())
                if move:
                    self._place(item, QRect(area.x(), y, area.width(), height), area, rtl)
                y += height + gap
            return (y - gap if shown else y) - rect.y() + self.contentsMargins().bottom()
        bands, band = [], []
        for item, place in shown:
            if place == FULL:
                if band:
                    bands.append(band)
                bands.append([(item, FULL)])
                band = []
            else:
                band.append((item, place))
        if band:
            bands.append(band)
        third = (area.width() - gap) / 3
        for band in bands:
            if band[0][1] == FULL:
                item = band[0][0]
                height = _height(item, area.width())
                if move:
                    self._place(item, QRect(area.x(), y, area.width(), height), area, rtl)
                y += height + gap
                continue
            main = [item for item, place in band if place == MAIN]
            side = [item for item, place in band if place == SIDE]
            if main and side:
                tracks = ((main, area.x(), round(2 * third)), (side, area.x() + round(2 * third) + gap,
                                                                area.width() - round(2 * third) - gap))
            else:
                tracks = ((main or side, area.x(), area.width()),)
            bottom = y
            for items, x, width in tracks:
                top = y
                for item in items:
                    height = _height(item, width)
                    if move:
                        self._place(item, QRect(x, top, width, height), area, rtl)
                    top += height + gap
                bottom = max(bottom, top)
            y = bottom
        return (y - gap if shown else y) - rect.y() + self.contentsMargins().bottom()
