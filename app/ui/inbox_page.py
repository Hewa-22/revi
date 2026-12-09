"""
The Inbox (Stage 10): every pop-up the app made, shown as a card or not. K13: first what still waits
for you (a message that asks you to do something and is not answered), then the rest by day: Today,
Yesterday, Earlier, the newest first. An unread one is bold; its buttons are those of its card
("Answered" once you answered it; K12: greyed). K14: a click on a message opens its page, like a
click on its card. A read message stays until you delete it (or 7 or 14 days, "inbox_keep_days").
"""
import sqlite3
from datetime import date, datetime
from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from app import dates_store, i18n, popups
from app.i18n import t
from app.ui.date_rows import local_date
from app.ui.plan_widgets import dot_label
from app.ui.popup_card import IconSquare, MarkField
from app.ui.theme import theme
from app.ui.two_panes import chip, empty_state, label, muted
from app.ui.widgets import Card, clear_layout, fill_page, hold_scroll, page_layout, scroll_body, small_button


class InboxPage(QWidget):
    """The messages of the pop-ups."""

    def __init__(self, conn: sqlite3.Connection, control, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.control = control      # PopupControl: the buttons do what the card's buttons do
        self.clock = datetime.now
        self._shown = None
        page, layout, self.eyebrow, _heading, actions = page_layout(t("nav_inbox"), t("page_help_inbox"))
        self.delete_read_button = small_button(t("inbox_delete_read"), "x")
        self.delete_read_button.setObjectName("delete_read")
        self.delete_read_button.clicked.connect(self._delete_read)
        actions.addWidget(self.delete_read_button)
        self.body, _scroll = scroll_body(layout, theme.size("space-sm"))
        fill_page(self, page)

    def refresh(self) -> None:
        today = self.clock().date()
        messages = popups.inbox(self.conn)
        unread = sum(1 for message in messages if message.read_at is None)
        # O15: a mark's question follows its subject's parts (its field, or the parts to set first). C2e: the dates are
        # read once for all of them, and each view is made once (the rows take them).
        marks = [message for message in messages if message.kind == "mark" and not message.done_at]
        dates = dates_store.deadline_items(self.conn) if marks else []
        views = {message.id: self.control.view(message, dates) for message in marks}
        shown = (theme.current().mode, i18n.LANGUAGE, today, tuple(
            (message.id, message.read_at is None, bool(message.done_at)) for message in messages), tuple(
            (key, tuple(view.buttons), str(view.field)) for key, view in views.items()))
        if shown == self._shown:
            return
        self._shown = shown
        self.eyebrow.set_full_text(t("inbox_unread", count=unread))
        self.delete_read_button.setVisible(len(messages) > unread)   # O8: hidden, not greyed, with nothing read
        hold_scroll(self.body)   # K11: after a click the page stays where you were
        clear_layout(self.body)
        if not messages:
            self.body.addWidget(empty_state("inbox", t("nav_inbox"), t("inbox_empty")))
        for number, (key, group) in enumerate(popups.inbox_groups(messages, today)):
            if number:
                self.body.addSpacing(theme.size("space-md"))
            title = label(t("inbox_group_" + key, count=len(group)), "strong")
            title.setObjectName(f"inbox_group:{key}")
            self.body.addWidget(title)
            for message in group:
                self.body.addWidget(self._row(message, today, views.get(message.id)))

    def _row(self, message: popups.Message, today: date, view: popups.View | None = None) -> Card:
        view = view or self.control.view(message)
        box = Card(shadow=False, clickable=True)   # K14: a click opens its page (its buttons keep their clicks)
        box.setObjectName(f"message:{message.id}")
        box.setToolTip(t("inbox_open_tip"))
        box.clicked.connect(partial(self._open, message.id))
        box.setProperty("solved", "true" if message.done_at else "false")   # K12: done: greyed
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-md"))
        row.addWidget(IconSquare(view.icon, message.urgent), alignment=Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(theme.size("space-xs"))
        texts.addWidget(label(view.title, "strong" if message.read_at is None else ""))
        if view.line:
            line = QHBoxLayout()
            line.setSpacing(theme.size("space-sm"))
            if view.color is not None:
                line.addWidget(dot_label(view.color))
            line.addWidget(label(view.line, "small"), stretch=1)
            texts.addLayout(line)
        if view.detail:
            texts.addWidget(muted(view.detail, "small"))
        if view.field is not None and not message.done_at:
            field = MarkField(view.field, small=True)
            field.setObjectName(f"inbox_mark:{message.id}")
            field.saved.connect(partial(self._save_grade, message.id, field))
            texts.addWidget(field)
        made = datetime.fromisoformat(message.made_at)
        texts.addWidget(muted(i18n.facts(local_date(made.date(), "ddd d MMM"), made.strftime("%H:%M")), "small"))
        row.addLayout(texts, stretch=1)
        side = QVBoxLayout()
        side.setSpacing(theme.size("space-xs"))
        buttons = QHBoxLayout()
        buttons.setSpacing(theme.size("space-xs"))
        buttons.addStretch()
        if message.done_at:
            buttons.addWidget(chip(t("inbox_done"), "done"))
        else:
            for action, text in view.buttons:
                button = small_button(text)
                button.setObjectName(f"inbox:{message.id}:{action}")
                button.clicked.connect(partial(self._answer, message.id, action))
                buttons.addWidget(button)
        delete = small_button("", "x")
        delete.setObjectName(f"delete:{message.id}")
        delete.setToolTip(t("inbox_delete"))
        delete.clicked.connect(partial(self._delete, message.id))
        buttons.addWidget(delete)
        side.addLayout(buttons)
        side.addStretch()
        row.addLayout(side)
        box.layout().addLayout(row)
        return box

    # ----- your actions -----

    def _answer(self, message_id: int, action: str) -> None:
        popups.mark_read(self.conn, message_id, self.clock())
        self.control.answer(message_id, action)
        self.refresh()

    def _save_grade(self, message_id: int, field: MarkField, text: str, part_id) -> None:
        """O15: a mark typed on an Inbox row (the small message says what it changes)."""
        popups.mark_read(self.conn, message_id, self.clock())
        if self.control.save_grade(message_id, text, part_id) is None:
            field.show_problem()
            return
        self.refresh()

    def _open(self, message_id: int) -> None:
        """K14: the page the message is about; it counts as read (its buttons stay: you may still answer)."""
        message = popups.get(self.conn, message_id)
        if message is None:
            return
        popups.mark_read(self.conn, message_id, self.clock())
        self.control.changed.emit()
        self.control.open_page(message)

    def _delete(self, message_id: int) -> None:
        popups.delete(self.conn, message_id)
        self.control.changed.emit()
        self.refresh()

    def _delete_read(self) -> None:
        popups.delete_read(self.conn)
        self.control.changed.emit()
        self.refresh()
