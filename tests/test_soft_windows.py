"""Checks for part G5 of the second fix round (PLAN.md point 19): the questions are one window of the
app's own look (the safe answer stays the default, Esc gives it), and every window asks Windows 11 for
round corners at its first show; 42b (2026-12-09): a question is only its rounded card. The window's exec() is
replaced: no event loop runs inside a test."""
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout

from app.ui import widgets
from app.ui.settings_page import ask_yes
from app.ui.widgets import integrate_title_bar, question


def answer_with(monkeypatch, name: str, seen: list | None = None) -> None:
    """The question window answers by itself: a click on button `name`, or Esc ("")."""
    def fake_exec(dialog) -> int:
        if seen is not None:
            buttons = {button.objectName(): button for button in dialog.findChildren(QPushButton)}
            seen.append((dialog.findChild(QLabel, "question_text").text(),
                         [key for key, button in buttons.items() if button.isDefault()]))
        if name:
            dialog.findChild(QPushButton, name).click()
        else:
            dialog.reject()
        return 0

    monkeypatch.setattr(QDialog, "exec", fake_exec)


def test_a_question_in_the_apps_look(qapp, monkeypatch):
    answer_with(monkeypatch, "answer:yes")
    assert ask_yes(None, "Delete?", "Delete this subject?", "Delete") is True
    answer_with(monkeypatch, "")                                  # Esc or ×: the safe answer
    assert ask_yes(None, "Delete?", "Delete this subject?", "Delete") is False
    seen = []
    answer_with(monkeypatch, "", seen)
    answer = question(None, "Daily AI limit", "Only 3 calls are left.", "",
                      [("spread", "Spread", True), ("continue", "Continue", False), ("cancel", "Cancel", False)],
                      safe="spread", escape="cancel")
    assert seen == [("Only 3 calls are left.", ["answer:spread"])] and answer == "cancel"


def test_every_window_asks_for_round_corners(qapp, monkeypatch):
    asked = []
    monkeypatch.setattr(widgets, "round_corners", asked.append)
    window = QDialog()
    QVBoxLayout(window)
    integrate_title_bar(window)
    window.show()
    window.hide()
    window.show()                                                 # only at the first show
    assert asked == [window]
    window.close()


def test_tooltips_have_no_hard_shadow(qapp):
    # J2 (the fifth round): a tooltip in the app's look; its window gets no hard drop shadow (Windows rounds it).
    from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
    from PySide6.QtWidgets import QApplication, QToolTip

    from app.ui.widgets import SoftToolTips

    # Run with other tests in one process: their open list would keep a tooltip from showing, and their tooltip's
    # window would be used again (made before this filter). Both go first.
    for _ in range(5):
        if QApplication.activePopupWidget() is not None:
            QApplication.activePopupWidget().close()
    for old in [widget for widget in QApplication.topLevelWidgets() if widget.metaObject().className() == "QTipLabel"]:
        old.hide()
        old.deleteLater()
        QCoreApplication.sendPostedEvents(old, QEvent.Type.DeferredDelete)   # this one only
    soft = SoftToolTips()
    qapp.installEventFilter(soft)
    try:
        QToolTip.showText(QPoint(10, 10), "60 file(s) · 60 analyzed · 0 waiting")
        # Checked at once: other tests' windows still have events waiting, and a close or a focus change among
        # them hides a tooltip as soon as Qt handles them.
        (tip,) = [widget for widget in QApplication.topLevelWidgets()
                  if widget.metaObject().className() == "QTipLabel" and widget.isVisible()]
        assert tip.windowFlags() & Qt.WindowType.NoDropShadowWindowHint
    finally:
        QToolTip.hideText()
        qapp.removeEventFilter(soft)


def test_a_one_line_tooltip_is_one_line_tall(qapp):
    """R6 (the user's picture of 2026-11-27: "70 file(s) · 70 analyzed · 0 waiting" in a box far taller than its line):
    Qt's tooltip kept a margin of its own beside theme.qss's padding. Only the padding stays."""
    from PySide6.QtCore import QCoreApplication, QEvent, QPoint
    from PySide6.QtWidgets import QApplication, QToolTip

    from app.ui.theme import theme
    from app.ui.widgets import SoftToolTips

    for _ in range(5):
        if QApplication.activePopupWidget() is not None:
            QApplication.activePopupWidget().close()
    for old in [widget for widget in QApplication.topLevelWidgets() if widget.metaObject().className() == "QTipLabel"]:
        old.hide()
        old.deleteLater()
        QCoreApplication.sendPostedEvents(old, QEvent.Type.DeferredDelete)
    theme.Theme("light").apply(qapp)   # the padding of theme.qss's QToolTip
    soft = SoftToolTips()
    qapp.installEventFilter(soft)
    try:
        QToolTip.showText(QPoint(10, 10), "70 file(s) · 70 analyzed · 0 waiting")
        (tip,) = [widget for widget in QApplication.topLevelWidgets()
                  if widget.metaObject().className() == "QTipLabel" and widget.isVisible()]
        margins = tip.contentsMargins()
        assert tip.margin() == 0 and margins.top() > 0
        assert tip.height() == tip.fontMetrics().height() + margins.top() + margins.bottom()
    finally:
        QToolTip.hideText()
        qapp.removeEventFilter(soft)


def test_a_question_is_only_its_rounded_card(qapp, monkeypatch):
    """42b (the user's wish of 2026-12-09): no frame, no title bar and nothing drawn around the card; a press on the
    card moves the window, as its title bar did; its buttons answer as before."""
    from PySide6.QtCore import QMargins, QPoint, Qt
    from PySide6.QtGui import QWindow
    from PySide6.QtTest import QTest

    from app.ui.theme import theme

    moved, seen = [], {}
    monkeypatch.setattr(QWindow, "startSystemMove", lambda window: moved.append(window) or True)

    def fake_exec(dialog) -> int:
        layout = dialog.layout()
        card = layout.itemAt(0).widget()
        dialog.show()   # off screen: it takes its size as it shows
        seen.update(frameless=bool(dialog.windowFlags() & Qt.WindowType.FramelessWindowHint),
                    strip=bool(dialog.windowFlags() & Qt.WindowType.ExpandedClientAreaHint),
                    only_card=layout.count() == 1 and card.objectName() == "question_card",
                    fits=dialog.height() == max(dialog.heightForWidth(dialog.width()),
                                                dialog.minimumSizeHint().height()),
                    margins=layout.contentsMargins(), corner=dialog.grab().toImage().pixelColor(0, 0).alpha())
        QTest.mouseClick(card, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(4, 4))
        seen["moved"] = moved == [dialog.windowHandle()]
        QTest.mouseClick(dialog.findChild(QPushButton, "answer:delete"), Qt.MouseButton.LeftButton)
        return 0

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    theme.Theme("light").apply(qapp)
    try:
        answer = question(None, "Delete this date?", "“Rendu TP9” will be deleted.", "",
                          [("delete", "Delete", True), ("cancel", "Cancel", False)], icon="trash")
    finally:
        qapp.setStyleSheet("")
    margin = theme.size("space-lg")   # only the room of the card's shadow
    assert answer == "delete" and len(moved) == 1
    assert seen.pop("corner") < 255   # see-through: the window's own background is not drawn
    assert seen == {"frameless": True, "strip": False, "only_card": True, "fits": True,
                    "margins": QMargins(margin, margin, margin, margin), "moved": True}
