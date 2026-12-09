"""
The pop-ups at work (Stage 10): every minute (and after each search for files) the rules of
app/popups.py say what pops up now; this shows the cards at the bottom-right of the screen and
runs their buttons. Its checks start only when main.py starts them: a test or a picture never gets
a card by itself.
"""
import dataclasses
import sqlite3
from datetime import datetime
from functools import partial

from PySide6.QtCore import QObject, QRect, QSize, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from app import dates_store, i18n, marks, planner, popups, progress_store, study_store
from app.i18n import t
from app.ui.marks_card import average_caption, needed_text
from app.ui.marks_dialogs import rule_text
from app.ui.popup_card import PopupCard
from app.ui.theme import theme
from app.ui.widgets import asked_on_card

CHECK_MS = 60 * 1000
FLY_SIZE = QSize(96, 32)   # G2: how small the card gets when it reaches the app's window


def play_sound() -> None:
    """Windows' own notification sound (urgent cards only)."""
    try:
        import winsound
        winsound.PlaySound("SystemNotification", winsound.SND_ALIAS | winsound.SND_ASYNC)
    except (ImportError, RuntimeError):
        pass


class PopupControl(QObject):
    """Checks what pops up, shows the cards and runs their buttons."""

    changed = Signal()                        # messages were made or answered: the Inbox follows
    plan_changed = Signal()                   # "Day off" from a card: the Today page follows
    dates_requested = Signal()                # the Deadlines & Exams page
    exam_requested = Signal(object)           # exam mode for this date (a dates_store.Item)
    continue_requested = Signal(int, int, int)
    section_requested = Signal(int, int)      # a hard part: its section
    week_requested = Signal()                 # the week view
    block_requested = Signal(object)          # today's first block: the Today page starts it
    login_requested = Signal()                # "Log in" (17b): the Cyberlearn login window
    update_requested = Signal(int)            # "Download" on an announced day (17d): this subject's courses
    page_requested = Signal(str)              # G2, a click on a card: "today", "files" or "settings"
    subject_requested = Signal(int)           # G2, a click on a card: this subject's page
    restart_requested = Signal()              # K20: "Restart now" on "The screen changed"
    claude_login_requested = Signal()         # L1: "Log in to Claude" on "Claude stopped"
    claude_change_requested = Signal()        # O26: "Change account…" on "Claude stopped" (its limit)
    tool_login_requested = Signal(str)        # R4: "Log in to ChatGPT…" on "ChatGPT stopped" (the AI's name)
    tool_change_requested = Signal(str)       # R4: "Change account…" on "ChatGPT stopped" (its limit)
    marks_requested = Signal(int)             # O15: a click on a mark's card: this subject's marks
    message = Signal(str)                     # O15: what a saved mark changes (the small message)

    def __init__(self, conn: sqlite3.Connection, dates_control, analysis, planner_config: dict,
                 popup_settings: dict | None = None, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.dates_control = dates_control
        self.analysis = analysis
        self.config = planner_config
        self.settings = popups.make_settings({"popups": popup_settings or {}})
        self.clock = datetime.now
        self.sound = play_sound
        self.login = None   # LoginControl (17b): the main window gives it; the Cyberlearn reminder
        self.marks = None   # MarksControl (O15): the main window gives it; the marks' questions
        self.cards: dict[int, PopupCard] = {}
        self.timer: QTimer | None = None

    @property
    def provider(self) -> str:
        return self.analysis.provider.name if self.analysis is not None else ""

    def start(self) -> None:
        """Check now and then every minute (main.py; never in the tests). From now on the analysis
        question comes as a pop-up, not as a window that opens by itself."""
        if self.analysis is not None:
            self.analysis.by_popup = True
        popups.show_again(self.conn)   # P38: the urgent cards still on the screen when the app or the PC stopped
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)
        self.timer.start(CHECK_MS)
        self.check()

    def check(self) -> None:
        now = self.clock()
        today = now.date()
        popups.clean(self.conn, self.settings.inbox_keep_days, today)
        waiting, counted = 0, False
        if self.analysis is not None and not self.analysis.asking:
            waiting, counted = len(self.analysis.waiting_rows()), True
        login_days = None if self.login is None or self.login.logged_in() else self.login.reminder_days()
        stop = self.analysis.pause_info() if self.analysis is not None else None
        self._close_old_stops(stop)
        self.close_solved(waiting if counted else None, stop)   # K12
        found = popups.candidates(self.conn, now, waiting, self.config, self.provider,
                                  popups.known_keys(self.conn, today), login_days, stop,
                                  (self.settings.recap_day, self.settings.recap_time))
        current = popups.save(self.conn, found, now)
        made = {message.id for message in current}
        current += [message for message in popups.postponed(self.conn, now) if message.id not in made]   # P38
        day = planner.Calendar.from_db(self.conn, planner.make_settings(self.config)).day(today)
        minute = now.hour * 60 + now.minute
        free = day.rule is not None and day.rule.free[0] <= minute < day.rule.free[1]
        chosen = popups.choose(self.conn, current, now, self.settings, free, day.kind == "off")
        popups.mark_shown(self.conn, [message.id for message in chosen], now)
        for message in chosen:
            self.show_card(message)
        if found:
            self.changed.emit()

    def check_now(self) -> None:
        """H5: the AI just stopped: its card comes at once, not at the next minute (only once the checks run:
        main.py; never in the tests)."""
        if self.timer is not None:
            self.check()

    def close_solved(self, waiting: int | None = None, stop: dict | None | bool = False) -> None:
        """K12: the messages about something done elsewhere are done; their cards leave. Also right after you tick a
        date (the main window calls it). `stop`: the AI's stop now (or None); False: not known here."""
        if stop is False:
            stop = self.analysis.pause_info() if self.analysis is not None else None
        logged_in = None if self.login is None else self.login.logged_in()
        closed = popups.close_solved(self.conn, self.clock(), waiting, stop, logged_in)
        for message_id in closed:
            if message_id in self.cards:
                self.remove_card(message_id)
        if closed:
            self.changed.emit()

    def _close_old_stops(self, stop: dict | None) -> None:
        """H5: the card of a stop that is over (the AI went on, or "Try again now" on the AI page) leaves."""
        current = f"ai_stop:{stop['since']}" if stop else None
        for message_id in list(self.cards):
            message = popups.get(self.conn, message_id)
            if message is not None and message.kind == "ai_stop" and message.key != current:
                popups.answer(self.conn, message_id, "close", self.clock())
                self.remove_card(message_id)

    def show_screen_card(self, logged_in: bool) -> None:
        """K20: Qt's scale still differs from Windows': the card asks to start the app again."""
        now = self.clock()
        (message,) = popups.save(self.conn, [popups.Candidate(f"screen:{now.isoformat(timespec='seconds')}", "screen",
                                                              None, {"login": logged_in})], now)
        popups.mark_shown(self.conn, [message.id], now)
        self.show_card(message)
        self.changed.emit()

    def screen_solved(self) -> None:
        """K20: the scale is right again: its card leaves."""
        closed = popups.close_screen(self.conn, self.clock())
        for message_id in closed:
            if message_id in self.cards:
                self.remove_card(message_id)
        if closed:
            self.changed.emit()

    def view(self, message: popups.Message, dates: list | None = None) -> popups.View:
        """What a message says now (its card, its Inbox row). O15: a mark's question reads its subject's parts as they
        are now (set on the Marks page meanwhile, or just now on the card). `dates` (C2e): deadline_items(), when the
        caller read them for several messages."""
        if message.kind == "mark":
            message = dataclasses.replace(message, data={**message.data, **self._mark_facts(message.data, dates)})
        return popups.describe(message, self.clock().date())

    def _mark_facts(self, data: dict, dates: list | None = None) -> dict:
        """O15: whether the subject has parts (else the course's: "Use these"), the part of the date's grade or the
        parts to choose from, and the levels you may type."""
        item = self._item(data, dates)
        state = self.marks.state(data["subject_id"]) if self.marks is not None and item is not None else None
        if state is None:
            return {}
        if not state.parts:
            return {"has_parts": False,
                    "proposal": ", ".join(rule_text((part.name, part.weight, None, "")) for part in state.proposal)}
        part_id, choices = marks.date_part(state, item)
        return {"has_parts": True, "part_id": part_id, "parts": [[part.id, part.name] for part in choices],
                "levels": list(self.marks.settings.levels)}

    def show_card(self, message: popups.Message) -> PopupCard:
        old = self.cards.pop(message.id, None)
        if old is not None:
            old.close()
            old.deleteLater()
        card = PopupCard(message, self.view(message), self.settings.hide_after_minutes,
                         close_tip=self._close_tip(message))
        card.answered.connect(self._card_answered)
        card.expired.connect(self.remove_card)
        card.opened.connect(self.open_card)
        card.grade_given.connect(self._card_grade)
        self.cards[message.id] = card
        card.show()
        self.place()
        if message.urgent and message.kind not in popups.SILENT_KINDS:
            self.sound()
        return card

    def _close_tip(self, message: popups.Message) -> str:
        """K18: what × does on this card."""
        minutes = self.settings.remind_minutes
        if message.kind in popups.REMIND_KINDS and minutes:
            return t("pop_close_remind", delay=t(f"settings_remind_{minutes}"))
        return t("pop_close")

    def place(self) -> None:
        """The cards at the bottom-right of the screen, the newest at the bottom."""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        bottom = area.bottom()
        for card in reversed(list(self.cards.values())):
            card.adjustSize()
            bottom -= card.height()
            card.move(area.right() - card.width(), bottom)
            bottom += theme.size("space-sm")

    def remove_card(self, message_id: int) -> None:
        card = self.cards.pop(message_id, None)
        if card is not None:
            card.close()
            card.deleteLater()
            self.place()

    # ----- the buttons -----

    def open_card(self, message_id: int) -> None:
        """A click on a card itself (G2): it flies toward the app's window, then the app opens its page.
        It counts as read: it does not come back (it stays in the Inbox's history)."""
        card = self.cards.get(message_id)
        if card is None:
            return
        window = self.parent()
        center = (window.geometry() if isinstance(window, QWidget) else card.geometry()).center()
        target = QRect(center.x() - FLY_SIZE.width() // 2, center.y() - FLY_SIZE.height() // 2, FLY_SIZE.width(),
                       FLY_SIZE.height())
        card.fly_to(target, partial(self.answer, message_id, "open"))

    def _card_answered(self, message_id: int, action: str) -> None:
        """A button of a card on the screen. 42a: the question it asks opens over the card."""
        card = self.cards.get(message_id)
        if card is None:
            self.answer(message_id, action)
            return
        with asked_on_card(card.frameGeometry()):
            self.answer(message_id, action)

    def answer(self, message_id: int, action: str) -> None:
        """A button of a card or of a row of the Inbox."""
        message = popups.get(self.conn, message_id)
        if message is None:
            return
        if action == "not_out":   # O15: asked again a week later (four times at most)
            popups.ask_again(self.conn, message_id, self.clock())
            self.remove_card(message_id)
            self.changed.emit()
            return
        if action.startswith("snooze:"):   # 40: the card's clock
            popups.snooze(self.conn, message_id, self.clock(), int(action.split(":", 1)[1]))
            self.remove_card(message_id)
            self.changed.emit()
            return
        done = self._run(message, action)
        if done is None:
            return  # nothing happened (a question was cancelled): the card stays
        if action == "close" and message.kind in popups.REMIND_KINDS:
            popups.remind(self.conn, message_id, self.clock(), self.settings.remind_minutes)   # K18
        else:
            popups.answer(self.conn, message_id, "later" if action == "later" else "close" if not done else "done",
                          self.clock())
        self.remove_card(message_id)
        self.changed.emit()

    def _run(self, message: popups.Message, action: str) -> bool | None:
        """Do what the button says. True: answered (never again); False: only closed or later;
        None: nothing changed (the card stays)."""
        data = message.data
        if action in ("close", "later", "not_yet"):
            return False
        if action == "open":
            self.open_page(message)
            return True
        if action == "handed_in":
            item = self._item(data)
            if item is not None:
                self.dates_control.set_done(item, True)
            return True
        if action == "not_required":
            item = self._item(data)
            if item is None:
                return True
            self.dates_control.delete(item)
            return None if self._item(data) is not None else True
        if action == "not_graded":
            self._not_graded(message)
            return True
        if action in ("use_parts", "set_parts"):   # O15: the subject's parts first; then the card gets its field
            if self.marks is not None and message.subject_id:
                if action == "use_parts":
                    self.marks.use_proposal(message.subject_id)
                else:
                    self.marks.edit_parts(message.subject_id)
            if message.id in self.cards:
                self.show_card(message)
            self.changed.emit()
            return None
        if action == "marks":
            self.page_requested.emit("marks")
            return True
        if action == "dates":
            self.dates_requested.emit()
        elif action == "revision":
            item = self._exam(data)
            if item is not None:
                self.exam_requested.emit(item)
        elif action == "analyze":
            self.page_requested.emit("ai")
        elif action == "start":
            self._start_first_block()
        elif action == "day_off":
            planner.set_day_off(self.conn, self.clock().date(), True)
            self.plan_changed.emit()
        elif action == "continue":
            self._continue(message.subject_id)
        elif action == "open_section":
            self.section_requested.emit(data["file_id"], data["section_id"])
        elif action == "week":
            self.week_requested.emit()
        elif action == "login":
            self.login_requested.emit()
        elif action == "download":
            self.update_requested.emit(message.subject_id)
        elif action == "restart":
            self.restart_requested.emit()
        elif action == "claude_login":
            self.claude_login_requested.emit()
            return None   # the card stays: "Try again now" once you logged in
        elif action == "claude_change":
            self.claude_change_requested.emit()
            return None   # O26: the card stays; it goes on by itself once the other account is logged in
        elif action in ("tool_login", "tool_change"):
            (self.tool_login_requested if action == "tool_login" else self.tool_change_requested).emit(
                str(data.get("ai") or ""))
            return None   # R4: as Claude's: the card stays until the AI goes on
        elif action == "ai_settings":
            self.page_requested.emit("settings_ai")
            return None   # R3: the card stays; it goes on by itself once a model or an effort is changed
        elif action == "my_ais":
            self.page_requested.emit("settings_my_ais")
            return None   # R4b: the card stays; "Try again now" once a key is saved
        elif action == "ai_next" and self.analysis is not None:
            # R4 (L4): the next AI goes on until the first comes back. Only for the stop going on now.
            stop = self.analysis.pause_info()
            if stop is not None and stop["since"] == data.get("since") and stop.get("next"):
                self.analysis.go_on_with(stop["ai"], stop["next"])
        elif action in ("ai_continue", "ai_remind", "ai_try_now") and self.analysis is not None:
            # H5. Only for the stop going on now (an old row of the Inbox does nothing).
            stop = self.analysis.pause_info()
            if stop is not None and stop["since"] == data.get("since"):
                {"ai_continue": self.analysis.continue_after_pause, "ai_remind": self.analysis.remind_next_time,
                 "ai_try_now": self.analysis.try_now}[action]()
            if action == "ai_remind":
                # The usual "files to analyze" reminder comes the next day, not a minute later.
                now = self.clock()
                popups.postpone(self.conn, popups.Candidate(f"analyze:{now.date()}", "analyze", None,
                                                            {"count": len(self.analysis.waiting_rows())}), now)
        return True

    def save_grade(self, message_id: int, text: str, part_id=None) -> str | None:
        """O15: the mark typed on a card or an Inbox row, saved as the grade of its date, in its part (or the part you
        chose). Returns what it changes (the card says it, then goes), or None: not a grade, or no part chosen."""
        message = popups.get(self.conn, message_id)
        item = self._item(message.data) if message is not None else None
        if item is None or self.marks is None:
            return None
        found = marks.parse_grade(text, self.marks.settings)
        state = self.marks.state(item.subject_id)
        if found is None or state is None or not state.parts:
            return None
        own, choices = marks.date_part(state, item)
        part = own or (part_id if part_id in {each.id for each in choices} else None)
        if part is None:
            return None
        # Answered first: the marks' refresh closes the questions whose date got its grade (K12), with their cards.
        popups.answer(self.conn, message_id, "done", self.clock())
        self.marks.grade_date(item.subject_id, part, item, text)
        result = self._mark_result(item.subject_id, marks.grade_text(found[0]) if found[0] is not None else found[1])
        card = self.cards.get(message_id)
        if card is not None:
            card.show_result(result)
            self.place()
        self.message.emit(result)
        self.changed.emit()
        return result

    def _card_grade(self, message_id: int, text: str, part_id) -> None:
        if self.save_grade(message_id, text, part_id) is None and message_id in self.cards:
            self.cards[message_id].show_problem()

    def _mark_result(self, subject_id: int, grade: str) -> str:
        """"Saved: 4.5", and what it changes: "For 4.0: 3.8 at Examen n°2 (12 Jan)", or the subject's grade once
        nothing is still to come."""
        state = self.marks.state(subject_id)
        lines = [t("pop_mark_saved", grade=grade)]
        if state is not None and state.needed is not None:
            lines.append(needed_text(state.needed, False))
        elif state is not None and state.average is not None:
            lines.append(i18n.facts(marks.grade_text(state.average), average_caption(state)))
        return i18n.lines(*lines)

    def _not_graded(self, message: popups.Message) -> None:
        """O15, "Not graded": a date of a part is kept as giving no grade (it no longer waits on the Marks card); a date
        whose part is not known only has its question answered."""
        item = self._item(message.data)
        state = self.marks.state(item.subject_id) if item is not None and self.marks is not None else None
        part = marks.date_part(state, item)[0] if state is not None and state.parts else None
        if part is not None:
            popups.answer(self.conn, message.id, "done", self.clock())
            self.marks.not_graded(item.subject_id, part, item)

    def open_page(self, message: popups.Message) -> None:
        """The page a card is about (G2); K14: a click on an Inbox message too."""
        kind, data = message.kind, message.data
        if kind == "mark" and message.subject_id:   # O15: the subject's marks
            self.marks_requested.emit(message.subject_id)
        elif kind == "marks_old":
            self.page_requested.emit("marks")
        elif kind in ("late", "due", "soon"):
            self.dates_requested.emit()
        elif kind in ("exam", "revision"):
            item = self._exam(data)
            if item is not None:
                self.exam_requested.emit(item)
            else:
                self.dates_requested.emit()
        elif kind == "hard" and data.get("file_id"):
            self.section_requested.emit(data["file_id"], data.get("section_id") or 0)
        elif kind in ("stopped", "quiet", "update", "hard") and message.subject_id:
            self.subject_requested.emit(message.subject_id)
        elif kind == "login":
            self.page_requested.emit("settings")
        elif kind in ("analyze", "ai_stop"):
            self.page_requested.emit("ai")
        else:   # plan, behind, recap
            self.page_requested.emit("today")

    def _item(self, data: dict, dates: list | None = None) -> dates_store.Item | None:
        """The date a message is about, as it is now (it may have been changed or deleted); `dates`: as view()."""
        items = dates_store.deadline_items(self.conn) if dates is None else dates
        return next((item for item in items if item.key == data.get("key")), None)

    def _exam(self, data: dict) -> dates_store.Item | None:
        key = (data.get("subject_id"), data.get("due_date"), data.get("kind"))
        return next((item for item in dates_store.deadline_items(self.conn) if planner.exam_key(item) == key), None)

    def _start_first_block(self) -> None:
        now = self.clock()
        result = planner.make_plan(self.conn, self.config, now.date(), now.time(), days=1, provider=self.provider)
        blocks = [block for block in result.blocks if block.day == now.date()]
        if blocks:
            self.block_requested.emit(blocks[0])

    def _continue(self, subject_id: int | None) -> None:
        subject = self.conn.execute("SELECT name FROM subjects WHERE id = ?", (subject_id,)).fetchone()
        if subject is None:
            return
        point = progress_store.continue_point(self.conn, study_store.documents(self.conn, subject["name"]))
        if point is not None:
            self.continue_requested.emit(point.row["id"], point.section["id"] if point.section is not None else 0,
                                         point.page)
