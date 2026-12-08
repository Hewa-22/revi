"""
The app's small movements (part D1): a ring or a bar that fills up, a page that fades in, a check
mark that pops. In Qt nothing moves by itself: a movement is a NUMBER that changes a little, many
times a second, for a short time (Qt's QVariantAnimation does that), plus a function of yours that
draws the new state at every step. All the movements of the app start in this file:

  animate()     a number goes from a start to an end; your function gets each step
  fill()        the same for a ring or a bar: it starts from the value it showed last
  restart()     a page was opened: its rings and bars fill up from 0 again
  cross_fade()  the old look of a widget fades away over its new look (a page that opens)
  stop()        stop a movement that may still be running

ONE switch turns every movement off: set_enabled(False). The last state is then shown at once.
main.py sets it from "movements" in config.json (the choice inside the app comes with the Settings
window, Stage 14), and the tests run with it off: a test must never wait for a movement.
How long each movement takes is in theme.qss (@motion-...).
"""
import shiboken6
from PySide6.QtCore import QAbstractAnimation, QEasingCurve, Qt, QVariantAnimation
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from app.ui.theme import theme

# The one switch.
_enabled = True
# What each ring and bar showed last, by its name ("ring:Analyse", "lecture:12"...).
_shown: dict[str, float] = {}


def set_enabled(on: bool) -> None:
    """Turn every movement of the app on or off."""
    # "global": change the variable of this file, do not make a new one.
    global _enabled
    _enabled = bool(on)


def enabled() -> bool:
    return _enabled


def animate(owner, start: float, end: float, step, time: str = "motion-fill",
            curve: QEasingCurve.Type = QEasingCurve.Type.OutCubic, done=None) -> QVariantAnimation | None:
    """Move a number from `start` to `end`: `step(value)` is called with every value on the way, and
    `done()` once at the end. `time`: the name of the duration in theme.qss. `curve`: how the speed
    changes (OutCubic: fast first, then gently). `owner`: the widget that moves; the movement
    dies with it. With the movements off, `step(end)` is called at once.
    Returns the running movement (for stop()), or None when nothing has to move."""
    if not _enabled or start == end:
        step(end)
        if done is not None:
            done()
        return None
    animation = QVariantAnimation(owner)
    animation.setStartValue(float(start))
    animation.setEndValue(float(end))
    animation.setDuration(theme.size(time))
    animation.setEasingCurve(curve)
    animation.valueChanged.connect(step)
    if done is not None:
        animation.finished.connect(done)
    step(start)  # the first picture already shows the start
    # Qt deletes the movement by itself when it stops.
    animation.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
    return animation


def stop(animation) -> None:
    """Stop a movement returned by animate(), if it is still there (None and finished ones are fine)."""
    if animation is not None and shiboken6.isValid(animation):
        animation.stop()


def fill(owner, name: str, value: float, step) -> QVariantAnimation | None:
    """A ring or a bar fills up to `value`. It starts from the value the ring or bar with this
    `name` showed last (0 the first time, and after restart()): a bar that is built again while
    you look at it does not jump back to 0."""
    start = _shown.get(name, 0.0)
    _shown[name] = float(value)
    return animate(owner, start, value, step)


def restart() -> None:
    """A page was opened: the rings and bars shown next fill up from 0."""
    _shown.clear()


def cross_fade(widget: QWidget, change) -> None:
    """Run `change()`, which changes what `widget` shows (it opens another page), and fade from
    the old look to the new one: a picture of the old look is laid over the widget, and that
    picture fades away. Without movements, or when the widget is not on the screen, only
    `change()` runs."""
    if not _enabled or not widget.isVisible() or widget.window().isMinimized():
        change()
        return
    picture = widget.grab()  # how it looks now
    change()
    # A fade that was still running is in the picture: it is not needed any more.
    for child in widget.children():
        if isinstance(child, _Fade):
            child.hide()
            child.deleteLater()
    _Fade(widget, picture)


class _Fade(QWidget):
    """A picture of how a widget looked, laid over it, that fades away and then deletes itself.
    Clicks go through it to the page under it."""

    def __init__(self, target: QWidget, picture: QPixmap):
        super().__init__(target)
        self.picture = picture
        self.level = 1.0  # 1 = the old look, 0 = gone
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(target.rect())
        self.raise_()
        self.show()
        self.animation = animate(self, 1.0, 0.0, self._set_level, "motion-fade", QEasingCurve.Type.OutQuad,
                                 self._finished)

    def _set_level(self, level: float) -> None:
        self.level = level
        self.update()

    def _finished(self) -> None:
        self.hide()
        self.deleteLater()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setOpacity(self.level)
        painter.drawPixmap(0, 0, self.picture)
        painter.end()
