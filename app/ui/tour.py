"""
V6 (Revi, PLAN.md point 31): a short guided tour of a page's basics, the first time the page opens. A spotlight: the
window darkens but the part explained, with a small card beside it (the step's number, its title and text, "Back",
"Next", "Skip tour"), and the light moves from part to part. A step whose part is not there now (no subject yet) is
left out. Each tour is shown once (config.json's "tours"); "Take the tour again" in the page's "?" shows it again.
The steps of each page are in app/ui/tour_steps.py.

A tour never starts by itself in a test or a hidden check (the offscreen platform, a window that is not on the
screen), over another window (the welcome, a question), or while the window is hidden or minimized.
"""
import logging
from dataclasses import dataclass
from typing import Callable

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from app.i18n import t
from app.ui import motion
from app.ui.theme import theme
from app.ui.widgets import primary_button, push_button

logger = logging.getLogger(__name__)

# After a page opened, its tour waits this long: the page is built and has faded in.
DELAY_MS = 700
# While a tour shows, its part is looked for again this often: a page built again (Today every 5 minutes) has new
# widgets, and a part that moved takes the light with it.
FOLLOW_MS = 400


@dataclass(frozen=True)
class Step:
    """One step of a tour: its texts are tour_<page>_<key>_title and tour_<page>_<key>_text; `find(window)` gives the
    part to light now: a widget, or several lit together (a row of buttons with no box of its own); none seen on its
    page: the step is left out. `general`: no part, the card alone in the middle."""

    key: str
    find: Callable[[QWidget], "QWidget | list | None"] | None = None
    general: bool = False


def on_screen_platform() -> bool:
    """False in the tests (Qt's offscreen platform): a tour never starts by itself there."""
    return QGuiApplication.platformName() not in ("offscreen", "minimal")


def shown(widget: QWidget | None) -> QWidget | None:
    """The widget if it is still there and seen on its page (not hidden, not left behind by a page built again)."""
    if widget is None or not shiboken6.isValid(widget) or not widget.isVisible():
        return None
    return widget if widget.width() > 0 and widget.height() > 0 else None


class TourControl(QObject):
    """When a page's tour starts, and which tours were seen. The main window tells it each page that opens
    (`page_shown`); the page's "?" calls `replay`."""

    ended = Signal(str, bool)   # the page, and whether the tour was seen to its end (or skipped)

    def __init__(self, window: QWidget, settings: dict, tours: dict[str, tuple[Step, ...]], current: Callable):
        """`settings`: config.json's "tours" group (its "seen" list is changed in place); `current()`: the key of the
        page shown now."""
        super().__init__(window)
        self.window = window
        self.settings = settings
        self.tours = tours
        self.current = current
        self.keep = None   # saves the seen list quietly (the main window gives SettingsPage.keep)
        self.overlay: TourOverlay | None = None
        self.pending = ""  # the page whose tour waits for its moment
        # Replaced by the tests that start a tour by itself (else never in the offscreen platform).
        self.by_itself = on_screen_platform
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(DELAY_MS)
        self.timer.timeout.connect(self._try)
        window.installEventFilter(self)

    def seen(self) -> list[str]:
        seen = self.settings.get("seen")
        return seen if isinstance(seen, list) else []

    def page_shown(self, key: str) -> None:
        """A page opened: a tour of another page ends (not seen: it comes again), and this page's may come."""
        if self.overlay is not None and self.overlay.key != key:
            self.overlay.finish(seen=False)
        self.pending = key if key in self.tours and key not in self.seen() else ""
        if self.pending:
            self.timer.start()

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if watched is self.window and kind in (QEvent.Type.Show, QEvent.Type.WindowActivate) and self.pending:
            self.timer.start()   # back from the tray, or a question answered: the tour that waited
        elif watched is self.window and kind == QEvent.Type.Hide and self.overlay is not None:
            self.overlay.finish(seen=False)
        return False

    def may_start(self) -> bool:
        window = self.window
        return bool(self.pending and self.overlay is None and self.by_itself() and self.current() == self.pending
                    and window.isVisible() and not window.isMinimized() and window.isActiveWindow()
                    and not window.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
                    and QApplication.activeModalWidget() is None and QApplication.activePopupWidget() is None)

    def _try(self) -> None:
        if self.may_start():
            self.start(self.pending)

    def replay(self, key: str) -> bool:
        """"Take the tour again" (the page's "?")."""
        if self.overlay is not None:
            self.overlay.finish(seen=False)
        return self.start(key)

    def start(self, key: str) -> bool:
        """Show this page's tour now. False when none of its parts is there now (an empty Inbox, Practice during a
        session): it is not seen, and comes the next time the page opens."""
        self.pending = ""
        steps = [step for step in self.tours.get(key, ()) if step.general or _found(step, self.window)]
        if not steps:
            return False
        self.overlay = TourOverlay(self.window, key, steps)
        self.overlay.ended.connect(self._ended)
        logger.info("The tour of the page %s starts (%d steps)", key, len(steps))
        return True

    def _ended(self, key: str, seen: bool) -> None:
        self.overlay = None
        if seen:
            self._seen(key)
        self.ended.emit(key, seen)

    def _seen(self, key: str) -> None:
        seen = self.seen()
        if key in seen:
            return
        seen.append(key)
        self.settings["seen"] = seen
        if self.keep is not None:
            self.keep(("tours", "seen"), seen)


def _found(step: Step, window: QWidget) -> list[QWidget]:
    """The step's widgets seen on their page now (none: the step is left out)."""
    if step.find is None:
        return []
    try:
        found = step.find(window)
    except Exception:
        logger.exception("A tour step's part could not be found (%s)", step.key)
        return []
    widgets = found if isinstance(found, (list, tuple)) else [found]
    return [widget for widget in widgets if shown(widget) is not None]


class TourCard(QFrame):
    """The small card beside the light: the step's number, its title and text, and the buttons."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setProperty("role", "tour_card")
        self.setObjectName("tour_card")
        layout = QVBoxLayout(self)
        padding = theme.size("space-lg")
        layout.setContentsMargins(padding, padding, padding, padding)
        layout.setSpacing(theme.size("space-sm"))
        self.count = QLabel()
        self.count.setObjectName("tour_count")
        self.count.setProperty("role", "muted")
        self.title = QLabel()
        self.title.setObjectName("tour_title")
        self.title.setProperty("role", "strong")
        self.title.setWordWrap(True)
        self.text = QLabel()
        self.text.setObjectName("tour_text")
        self.text.setWordWrap(True)
        self.skip = push_button(t("tour_skip"), "small")
        self.skip.setObjectName("tour_skip")
        self.back = push_button(t("tour_back"))
        self.back.setObjectName("tour_back")
        self.next = primary_button(t("tour_next"))
        self.next.setObjectName("tour_next")
        for button in (self.skip, self.back, self.next):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)   # the keys go to the overlay (Enter, Esc, arrows)
        buttons = QHBoxLayout()
        buttons.setSpacing(theme.size("space-sm"))
        buttons.addWidget(self.skip)
        buttons.addStretch()
        buttons.addWidget(self.back)
        buttons.addWidget(self.next)
        layout.addWidget(self.count)
        layout.addWidget(self.title)
        layout.addWidget(self.text)
        layout.addSpacing(theme.size("space-xs"))
        layout.addLayout(buttons)

    def fill(self, title: str, text: str, number: int, count: int) -> None:
        self.count.setText(t("tour_count", step=number, count=count))
        self.title.setText(title)
        self.text.setText(text)
        self.back.setVisible(number > 1)
        self.next.setText(t("tour_done") if number == count else t("tour_next"))
        self.fit()

    def fit(self) -> None:
        """At its width, as tall as its wrapping texts need (adjustSize() does not count their lines: R5)."""
        width = theme.size("tour-card-width")
        layout = self.layout()
        for widget in (self.title, self.text):
            widget.updateGeometry()
        layout.invalidate()
        layout.activate()
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else self.sizeHint().height()
        self.resize(width, max(height, self.minimumSizeHint().height()))


class TourOverlay(QWidget):
    """Laid over the window under its title strip (the window can still be moved and closed): the dark shade with
    the light around the part of the step, and the card. It takes the clicks and the keys while it shows."""

    ended = Signal(str, bool)

    def __init__(self, window: QWidget, key: str, steps: list[Step]):
        super().__init__(window)
        self.setObjectName("tour_overlay")
        self.key = key
        self.steps = steps
        self.index = -1
        self.targets: list[QWidget] = []
        self.light = QRectF()        # the light now (it moves)
        self.goal = QRectF()         # where it goes
        self.moving = None
        self.done = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.card = TourCard(self)
        self.card.next.clicked.connect(self.go_next)
        self.card.back.clicked.connect(self.go_back)
        self.card.skip.clicked.connect(self.skip)
        self.follow = QTimer(self)
        self.follow.setInterval(FOLLOW_MS)
        self.follow.timeout.connect(self._follow)
        window.installEventFilter(self)
        self._cover()
        self.show()
        self.raise_()
        self.setFocus()
        self.go(0)
        self.follow.start()

    # ----- the steps -----

    def go(self, index: int) -> None:
        """Show the step at this index (its part looked for now); a step whose part left is passed over."""
        direction = 1 if index >= self.index else -1
        while 0 <= index < len(self.steps):
            step = self.steps[index]
            targets = [] if step.general else _found(step, self.window())
            if step.general or targets:
                self.index, self.targets = index, targets
                self._show_step()
                return
            index += direction
        if index >= len(self.steps):
            self.finish(seen=True)

    def go_next(self) -> None:
        if self.index + 1 >= len(self.steps):
            self.finish(seen=True)
        else:
            self.go(self.index + 1)

    def go_back(self) -> None:
        if self.index > 0:
            self.go(self.index - 1)

    def skip(self) -> None:
        self.finish(seen=True)

    def finish(self, seen: bool) -> None:
        if self.done:
            return
        self.done = True
        self.follow.stop()
        motion.stop(self.moving)
        self.window().removeEventFilter(self)
        self.hide()
        self.deleteLater()
        self.ended.emit(self.key, seen)

    def _show_step(self) -> None:
        step = self.steps[self.index]
        self.card.fill(t(f"tour_{self.key}_{step.key}_title"), t(f"tour_{self.key}_{step.key}_text"),
                       self.index + 1, len(self.steps))
        if self.targets:
            _bring_into_view(self.targets[0])
        self._move_light(self._target_rect())

    # ----- where things are -----

    def _cover(self) -> None:
        window = self.window()
        top = theme.size("titlebar-height")
        self.setGeometry(0, top, window.width(), max(0, window.height() - top))

    def _target_rect(self) -> QRectF:
        """The visible rectangle around the step's widgets in the overlay, with a little room (empty: a general
        step, or widgets scrolled out of view)."""
        window, rect = self.window(), QRect()
        for target in self.targets:
            if shown(target) is None:
                continue
            seen = QRect(target.mapTo(window, QPoint(0, 0)), target.size())
            parent = target.parentWidget()
            while parent is not None and parent is not window:
                seen = seen.intersected(QRect(parent.mapTo(window, QPoint(0, 0)), parent.size()))   # a scroll's view
                parent = parent.parentWidget()
            if not seen.isEmpty():
                rect = rect.united(seen)
        if rect.isEmpty():
            return QRectF()
        gap = theme.size("tour-gap")
        rect = rect.translated(-self.pos()).adjusted(-gap, -gap, gap, gap)
        return QRectF(rect.intersected(self.rect()))

    def _move_light(self, goal: QRectF) -> None:
        motion.stop(self.moving)
        self.goal = goal
        start = QRectF(self.light)
        if start.isEmpty() or goal.isEmpty() or start == goal:
            self.light = QRectF(goal)   # the first step, or a step with no part: no movement, the card at once
            self.update()
            self._arrived()
            return
        self.card.hide()

        def step(share: float) -> None:
            self.light = QRectF(start.x() + (goal.x() - start.x()) * share,
                                start.y() + (goal.y() - start.y()) * share,
                                start.width() + (goal.width() - start.width()) * share,
                                start.height() + (goal.height() - start.height()) * share)
            self.update()

        self.moving = motion.animate(self, 0.0, 1.0, step, "motion-tour", done=self._arrived)

    def _arrived(self) -> None:
        self.moving = None
        self._place_card()
        self.card.show()
        self.card.raise_()

    def _place_card(self) -> None:
        """Under the light if there is room, else above it, else beside it, else over its lower part; lined up with
        the light's start (its right side in Arabic); always inside the window."""
        card, light, area = self.card, self.goal, self.rect()
        margin, gap = theme.size("space-lg"), theme.size("space-md")
        width, height = card.width(), card.height()
        inside = area.adjusted(margin, margin, -margin, -margin)
        rtl = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        if light.isEmpty():
            x, y = inside.center().x() - width // 2, inside.center().y() - height // 2
        else:
            x = round(light.right()) - width if rtl else round(light.left())
            below, above = round(light.bottom()) + gap, round(light.top()) - gap - height
            after = round(light.left()) - gap - width if rtl else round(light.right()) + gap
            if below + height <= inside.bottom():
                y = below
            elif above >= inside.top():
                y = above
            elif inside.left() <= after <= inside.right() - width:
                x, y = after, max(inside.top(), round(light.top()))
            else:
                y = round(light.bottom()) - height - gap   # a part as tall as the page: the card over its foot
        x = max(inside.left(), min(x, inside.right() - width))
        y = max(inside.top(), min(y, inside.bottom() - height))
        card.move(x, y)

    def _follow(self) -> None:
        """The part may have moved or been built again: the light follows it."""
        if self.index < 0 or self.done:
            return
        step = self.steps[self.index]
        if step.general:
            return
        if not self.targets or any(shown(target) is None for target in self.targets):
            self.targets = _found(step, self.window())
            if not self.targets:
                self.go_next()
                return
        goal = self._target_rect()
        if goal != self.goal and self.moving is None:
            self.goal = self.light = goal
            self._place_card()
            self.update()

    # ----- Qt -----

    def eventFilter(self, watched, event) -> bool:
        if watched is self.window() and event.type() == QEvent.Type.Resize and not self.done:
            self._cover()
            self.goal = self.light = self._target_rect()
            self._place_card()
            self.update()
        return False

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        shade = QPainterPath()
        shade.addRect(QRectF(self.rect()))
        radius = theme.size("radius-control")
        if not self.light.isEmpty():
            hole = QPainterPath()
            hole.addRoundedRect(self.light, radius, radius)
            shade = shade.subtracted(hole)
        painter.fillPath(shade, theme.color("tour-shade"))
        if not self.light.isEmpty():
            painter.setPen(QPen(theme.color("accent"), theme.size("tour-line")))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.light, radius, radius)
        painter.end()

    def mousePressEvent(self, event) -> None:
        event.accept()   # the page under the shade waits until the tour ends

    def mouseReleaseEvent(self, event) -> None:
        event.accept()

    def wheelEvent(self, event) -> None:
        event.accept()

    def keyPressEvent(self, event) -> None:
        key, rtl = event.key(), self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        forward, backward = (Qt.Key.Key_Left, Qt.Key.Key_Right) if rtl else (Qt.Key.Key_Right, Qt.Key.Key_Left)
        if key == Qt.Key.Key_Escape:
            self.skip()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space, forward):
            self.go_next()
        elif key in (backward, Qt.Key.Key_Backspace):
            self.go_back()
        else:
            event.accept()


def _bring_into_view(widget: QWidget) -> None:
    """A part inside a scrolling page is scrolled into view (its top, when it is taller than the view)."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea) and parent.widget() is not None and parent.widget().isAncestorOf(widget):
            margin = theme.size("space-xl")
            parent.ensureWidgetVisible(widget, margin, margin)
        parent = parent.parentWidget()
