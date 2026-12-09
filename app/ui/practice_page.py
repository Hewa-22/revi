"""
The Practice page (Stage 9b). It has two views:
  - the overview: the "Today" card (how many questions to review in all subjects, and "Start"), what
    comes in the next days, then the subjects as cards (K16: questions, how much known, reviews due);
    a click on one shows its lectures that have questions (each with "Practise", by hand) and a
    closed group of its lectures without questions (each with "Prepare study pack", which asks first)
  - a session: one question at a time, in a card. A flashcard: think (or type your answer), "Show
    answer", then "I knew it" or "Not yet". Multiple choice: click a choice, and the app checks it
    ("I guessed" counts a lucky right answer as "Not yet"). The questions you missed come back
    once at the end. A "Translation" switch hides the translations, to train like in the exam.
Keys: Enter shows the answer or goes to the next question; after the answer of a flashcard,
1 = "Not yet" and 2 = "I knew it"; 1-4 or A-D choose in a multiple choice.
The rules are in app/practice.py; the answers are saved by PracticeControl.
"""
import random
import sqlite3
from dataclasses import astuple
from datetime import date
from functools import partial

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app import db, i18n, practice, practice_store, study_store
from app.i18n import t
from app.practice import Session
from app.practice_store import LectureNumbers, Numbers, PracticeCard
from app.ui.date_rows import group_toggle, local_date
from app.ui.subject_cards import SubjectCards
from app.ui.subject_page import document_meta
from app.ui.theme import theme
from app.ui.two_panes import chip, label, muted
from app.ui.widgets import (Card, ElidedLabel, VerticalScroll, clear_layout, hand, hold_scroll, icon_button,
                            page_layout, primary_button, progress_bar, push_button, restyle, scroll_body,
                            side_margins, subject_dot)

# The letters of the choices, in the order they are shown.
LETTERS = "ABCDEFGH"


class ChoiceButton(QPushButton):
    """One choice of a multiple-choice question: its letter (A, B...) and its text, on several
    lines when it is long (a plain button cannot do that). After your answer the right choice is
    green, and a wrong one you clicked is red."""

    def __init__(self, letter: str, text: str, parent=None):
        super().__init__(parent)
        self.setProperty("role", "choice")
        hand(self)
        # Its height follows its text.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.letter_label = QLabel(letter)
        self.letter_label.setProperty("role", "choice_letter")
        self.text_label = label(text, "choice_text")
        row = QHBoxLayout(self)
        side, top = theme.size("space-lg"), theme.size("space-md")
        row.setContentsMargins(side, top, side, top)
        row.setSpacing(theme.size("space-md"))
        for part in (self.letter_label, self.text_label):
            # Clicks go through the texts to the button.
            part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.letter_label, alignment=Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.text_label, stretch=1)

    def sizeHint(self) -> QSize:
        return self.layout().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.layout().minimumSize()

    def set_result(self, result: str) -> None:
        """"right" or "wrong": theme.qss reads the "result" property."""
        for part in (self, self.letter_label, self.text_label):
            restyle(part, "result", result)


class PracticePage(QWidget):
    """The Practice page: its overview, and a session."""

    lecture_requested = Signal(int)        # go to a lecture's page: its file id
    section_requested = Signal(int, int)   # "Open its section": (file id, section id)

    def __init__(self, conn: sqlite3.Connection, practice_control, study_control, show_translation: bool,
                 parent=None):
        super().__init__(parent)
        self.conn = conn
        self.control = practice_control
        self.study = study_control
        # Translations exist unless "translation_language" is "none" in config.json; the switch of
        # a session hides them (until the app closes).
        self.has_translation = show_translation
        self.translation_on = show_translation
        # "Lectures without questions": closed, but open while there are no questions at all.
        self.without_open: bool | None = None
        self.prepared_here = False  # a study pack was asked from this page: show its problem here
        self._shown = None          # what the overview shows now: it is only rebuilt when it changes
        # The session, and the state of the question it shows now.
        self.session: Session | None = None
        self.revealed = False        # a flashcard's answer is shown
        self.typed = ""              # what you typed in the answer box
        self.order: list[int] = []   # the choices, in the order shown (mixed each time)
        self.chosen = -1             # the choice you clicked (its place in the question)
        self.review_id = 0           # the saved answer, for "I guessed"
        self.guess_marked = False
        self.rng = random.Random()   # mixes the choices (the tests replace it)
        self.answer_input: QLineEdit | None = None

        self.views = QStackedWidget()
        self.views.addWidget(self._overview())
        self.views.addWidget(self._session_view())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.views)

    # ======================================================================================
    # 1. The overview
    # ======================================================================================

    def _overview(self) -> QWidget:
        page, layout, self.eyebrow, _heading, _actions = page_layout(t("nav_practice"), t("page_help_practice"))
        self.chosen_subject = 0   # K16: the subject card chosen (0: none; the user's answer: nothing until then)

        self.body, _scroll = scroll_body(layout, theme.size("space-sm"), top=False)
        return page

    def subject_id(self) -> int | None:
        """The subject whose card is chosen (K16), or None."""
        return self.chosen_subject or None

    def choose_subject(self, subject_id: int) -> None:
        """K16: a subject card was clicked (again: unchosen): its lectures show under the cards."""
        self.chosen_subject = subject_id
        self.refresh()

    def refresh(self) -> None:
        """Rebuild the overview when what it shows changed (also at midnight: new reviews are due)."""
        if self.session is not None:
            return  # a session is open: the overview is rebuilt when it closes
        self.control.sync()
        today = self.control.today()
        provider = self.control.provider_name
        subject_id = self.subject_id()
        numbers = self.control.numbers()   # K16: "Today" mixes all subjects
        subjects = self._subject_cards()
        if subject_id is not None and subject_id not in [card[0] for card in subjects]:
            self.chosen_subject, subject_id = 0, None   # its subject is gone
        lectures = practice_store.lectures(self.conn, today, provider, subject_id) if subject_id else []
        without = practice_store.lectures_without(self.conn, provider, subject_id) if subject_id else []
        preparing = tuple(sorted(key[1] for key in self.study.running if key[0] == "pack"))
        problem = self.study.problem if self.prepared_here else ""
        is_open = self.without_open if self.without_open is not None else numbers.total == 0
        shown = (theme.current().mode, i18n.LANGUAGE, today, subject_id, astuple(numbers), tuple(subjects),
                 tuple(astuple(lecture) for lecture in lectures),
                 tuple((row["id"], row["sha256"], row["display_name"], row["name_translated"], row["section_count"],
                        row["minutes"]) for row in without),
                 is_open, preparing, problem)
        if shown == self._shown:
            return
        self._shown = shown

        self.eyebrow.set_full_text(i18n.facts(
            t("practice_questions", count=numbers.total),
            t("practice_known", count=numbers.known) if numbers.known else ""))
        hold_scroll(self.body)   # K11: after a click the page stays where you were
        clear_layout(self.body)
        self.body.addWidget(self._today_card(numbers))
        if subjects:
            self.body.addSpacing(theme.size("space-md"))
            cards = SubjectCards(allow_none=True)
            cards.setObjectName("subject_cards")
            cards.current = self.chosen_subject
            cards.fill(subjects)
            cards.chosen.connect(lambda _subject: self.choose_subject(cards.current))
            self.body.addWidget(cards)
            if not subject_id:
                self.body.addWidget(muted(t("practice_choose_subject"), "small"))
        if lectures:
            self.body.addSpacing(theme.size("space-md"))
            self.body.addWidget(label(t("practice_lectures"), "card_title", wrap=False))
            self.body.addWidget(muted(t("practice_lectures_hint", limit=numbers.limit), "small"))
            for lecture in lectures:
                self.body.addWidget(self._lecture_row(lecture))
        if without:
            self.body.addSpacing(theme.size("space-md"))
            toggle = group_toggle(t("practice_without", count=len(without)), is_open,
                                  partial(self._toggle_without, not is_open))
            toggle.setObjectName("without_toggle")
            self.body.addWidget(toggle)
            if is_open:
                self.body.addWidget(muted(t("practice_without_hint"), "small"))
                if problem:
                    self.body.addWidget(label(problem, "error"))
                for row in without:
                    self.body.addWidget(self._without_row(row, row["sha256"] in preparing))
        self.body.addStretch()

    def _subject_cards(self) -> list[tuple]:
        """K16: each subject: its questions, how much is known, the reviews due; none yet: "No questions yet"."""
        cards = []
        for subject in db.list_subjects(self.conn):
            numbers = self.control.numbers(subject["id"])
            facts = (i18n.facts(t("practice_questions", count=numbers.total),
                                t("practice_known_percent", value=round(100 * numbers.known / numbers.total)),
                                t("practice_reviews", count=numbers.due) if numbers.due else "")
                     if numbers.total else t("practice_cards_none"))
            cards.append((subject["id"], subject["name"], subject["color"] or 0, facts))
        return cards

    def _today_card(self, numbers: Numbers) -> Card:
        """The card at the top: how many questions to review today, and "Start"."""
        box = Card()
        box.setObjectName("today")
        layout = box.layout()
        if not numbers.total:
            # No questions at all: say where they come from.
            layout.addWidget(label(t("practice_empty_title"), "card_title"))
            layout.addWidget(muted(t("practice_empty")))
            return box
        layout.addWidget(label(t("practice_today"), "card_title", wrap=False))
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-lg"))
        if numbers.today:
            count = QLabel(str(numbers.today))
            count.setProperty("role", "hero")
            count.setObjectName("today_count")
            row.addWidget(count)
            # Of today's questions: how many are reviews, how many are new.
            reviews = min(numbers.due, numbers.today)
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(label(t("practice_to_review"), "strong"))
            texts.addWidget(muted(i18n.facts(
                t("practice_reviews", count=reviews) if reviews else "",
                t("practice_new", count=numbers.today - reviews) if numbers.today > reviews else "",
                t("practice_about", minutes=practice.minutes_for(numbers.today))), "small"))
            row.addLayout(texts, stretch=1)
            start = primary_button(t("practice_start"), default=False, icon_name="play")
            start.setObjectName("start")
            start.clicked.connect(self.start_daily)
            row.addWidget(start)
        elif numbers.more:
            # Today's limit is reached, and more are ready.
            row.addWidget(label(t("practice_limit_done", limit=numbers.limit), "strong"), stretch=1)
            more = icon_button(t("practice_review_more", count=numbers.more), "play")
            more.setObjectName("review_more")
            more.clicked.connect(self.start_more)
            row.addWidget(more)
        else:
            row.addWidget(label(t("practice_nothing"), "strong"), stretch=1)
        layout.addLayout(row)
        if numbers.today and numbers.more:
            layout.addWidget(muted(t("practice_more_ready", count=numbers.more), "small"))
        if numbers.week:
            layout.addWidget(muted(t("practice_coming", tomorrow=numbers.tomorrow, week=numbers.week), "small"))
        if numbers.waiting:
            layout.addWidget(muted(t("practice_waiting", count=numbers.waiting), "small"))
        return box

    def _lecture_row(self, lecture: LectureNumbers) -> Card:
        """One lecture that has questions: its numbers, a bar (how many you know well), "Open" (its
        page) and "Practise" (by hand)."""
        box = _row_card(f"lecture:{lecture.file_id}")
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-md"))
        row.addWidget(self._dot(lecture.subject_color), alignment=Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(theme.size("space-xs"))
        texts.addWidget(label(lecture.name, "strong"))
        if self.has_translation and lecture.translated:
            texts.addWidget(muted(lecture.translated, "small"))
        texts.addWidget(muted(i18n.facts(
            lecture.subject, t("practice_questions", count=lecture.total),
            t("practice_ready", count=lecture.ready) if lecture.ready else "",
            t("practice_known", count=lecture.known) if lecture.known else "",
            t("practice_waiting_short", count=lecture.waiting) if lecture.waiting else ""), "small"))
        # Its name lets the bar fill up when the page opens, and move after a session (part D1).
        texts.addWidget(progress_bar(round(100 * lecture.known / lecture.total), lecture.subject_color,
                                     name=f"known:{lecture.file_id}"))
        row.addLayout(texts, stretch=1)
        opener = icon_button(t("open_section"), "book-open")
        opener.clicked.connect(partial(self.lecture_requested.emit, lecture.file_id))
        row.addWidget(opener, alignment=Qt.AlignmentFlag.AlignTop)
        practise = icon_button(t("practise"), "layers")
        practise.setObjectName("practise")
        practise.clicked.connect(partial(self.start_hand, lecture.file_id, 0, False))
        row.addWidget(practise, alignment=Qt.AlignmentFlag.AlignTop)
        box.layout().addLayout(row)
        return box

    def _without_row(self, row, preparing: bool) -> Card:
        """One lecture without questions, with "Prepare study pack" (one AI call, after asking you)."""
        box = _row_card(f"without:{row['id']}")
        line = QHBoxLayout()
        line.setSpacing(theme.size("space-md"))
        line.addWidget(self._dot(row["subject_color"]), alignment=Qt.AlignmentFlag.AlignTop)
        name = study_store.name_of(row)
        texts = QVBoxLayout()
        texts.setSpacing(theme.size("space-xs"))
        texts.addWidget(label(name, "strong"))
        translated = study_store.useful_translation(name, row["name_translated"])
        if self.has_translation and translated:
            texts.addWidget(muted(translated, "small"))
        texts.addWidget(muted(i18n.facts(row["subject"], document_meta(row)), "small"))
        line.addLayout(texts, stretch=1)
        prepare = icon_button(t("pack_preparing_short") if preparing else t("pack_prepare"), "sparkles")
        prepare.setObjectName("prepare")
        prepare.setEnabled(not preparing)
        prepare.clicked.connect(partial(self._prepare, row))
        line.addWidget(prepare, alignment=Qt.AlignmentFlag.AlignTop)
        box.layout().addLayout(line)
        return box

    def _dot(self, color: int) -> QLabel:
        """A subject's coloured dot."""
        dot = QLabel()
        size = theme.size("chip-dot") + theme.size("space-xs")
        dot.setPixmap(subject_dot(color).pixmap(QSize(size, size), self.devicePixelRatioF()))
        return dot

    def _toggle_without(self, is_open: bool) -> None:
        self.without_open = is_open
        self.refresh()

    def _prepare(self, row) -> None:
        """"Prepare study pack": the usual question first (its estimate, "Later" is the default)."""
        self.prepared_here = True
        self.study.make_pack(row)

    # ======================================================================================
    # 2. Starting and leaving a session
    # ======================================================================================

    def start_daily(self) -> None:
        """"Start": today's reviews (what is left of the daily limit)."""
        self._start(Session(self.control.daily_cards(), practice.DAILY))   # K16: all subjects

    def start_more(self) -> None:
        """"Review more": the next questions that are ready, over today's limit."""
        self._start(Session(self.control.daily_cards(more=True), practice.MORE))

    def start_hand(self, file_id: int, section_id: int = 0, from_lecture: bool = True) -> None:
        """"Practise" on a lecture (or one of its sections), by hand: all its questions, in course
        order. `from_lecture`: started on the lecture's page, so the session goes back to it."""
        cards = self.control.cards_of(file_id, section_id or None)
        if cards:
            self._start(Session(cards, practice.HAND, file_id if from_lecture else 0, cards[0].lecture))

    def _start(self, session: Session) -> None:
        if session.finished:
            return  # nothing to ask
        self.session = session
        self._new_question()
        self.session_bar.jump(0)  # not moving back from the end of the last session
        self.views.setCurrentIndex(1)
        self._render()

    def leave_session(self) -> None:
        """The back link, or "Done" at the end: the overview again, or the lecture page the
        session was started from."""
        session, self.session = self.session, None
        self.views.setCurrentIndex(0)
        self._shown = None
        self.refresh()
        if session is not None and session.file_id:
            self.lecture_requested.emit(session.file_id)

    # ======================================================================================
    # 3. The session's view
    # ======================================================================================

    def _session_view(self) -> QWidget:
        view = QWidget()
        # The header: a back link, the title, and the "Translation" switch on the other side.
        self.session_back = push_button(role="crumb")
        self.session_back.clicked.connect(self.leave_session)
        crumbs = QHBoxLayout()
        crumbs.addWidget(self.session_back)
        crumbs.addStretch()
        self.session_heading = label("", "heading")
        titles = QVBoxLayout()
        titles.setSpacing(theme.size("space-xs"))
        titles.addLayout(crumbs)
        titles.addWidget(self.session_heading)
        self.translation_button = push_button(t("translation_switch"))
        self.translation_button.setObjectName("translation")
        self.translation_button.setCheckable(True)
        self.translation_button.setChecked(self.translation_on)
        self.translation_button.setToolTip(t("translation_switch_tip"))
        self.translation_button.toggled.connect(self._set_translation)
        header = QHBoxLayout()
        side_margins(header)
        header.addLayout(titles, stretch=1)
        header.addWidget(self.translation_button, alignment=Qt.AlignmentFlag.AlignBottom)

        # "Question 3 of 8", and a bar.
        self.session_progress = QLabel()
        self.session_progress.setProperty("role", "muted")
        self.session_bar = progress_bar(0)
        progress = QHBoxLayout()
        side_margins(progress)
        progress.setSpacing(theme.size("space-md"))
        progress.addWidget(self.session_progress)
        progress.addWidget(self.session_bar, stretch=1)

        # The question's card: in the middle, never wider than @practice-width (long lines are
        # hard to read), in an area that scrolls when the question is long.
        self.card = Card()
        self.card.setObjectName("question_card")
        self.card.setMaximumWidth(theme.size("practice-width"))
        self.card.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.card_box = self.card.layout()
        space = theme.size("space-xl")
        self.card_box.setContentsMargins(space, space, space, space)
        self.card_box.setSpacing(theme.size("space-sm"))
        middle = QHBoxLayout()
        middle.addStretch(1)
        middle.addWidget(self.card, 100)
        middle.addStretch(1)
        holder = QWidget()
        column = QVBoxLayout(holder)
        margin = theme.size("space-xxl")
        column.setContentsMargins(margin, theme.size("space-sm"), margin, margin)
        column.addLayout(middle)
        column.addStretch()
        scroll = VerticalScroll(holder)

        layout = QVBoxLayout(view)
        layout.setContentsMargins(0, theme.size("space-md"), 0, 0)
        layout.setSpacing(theme.size("space-lg"))
        layout.addLayout(header)
        layout.addLayout(progress)
        layout.addWidget(scroll, stretch=1)
        # R9: only now that it has its parent (made visible before, it was a window of its own for a moment).
        self.translation_button.setVisible(self.has_translation)

        # The keys work wherever the focus is in the session (but in the answer box, letters and
        # digits are typed).
        for key in ("Return", "Enter"):
            self._shortcut(view, key, self._key_enter)
        for number in range(1, 5):
            self._shortcut(view, str(number), partial(self._key_number, number))
            self._shortcut(view, LETTERS[number - 1], partial(self._key_choice, number))
        return view

    def _shortcut(self, view: QWidget, key: str, action) -> None:
        shortcut = QShortcut(QKeySequence(key), view)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(action)

    def _new_question(self) -> None:
        """Forget the state of the last question, and mix the choices of the new one."""
        self.revealed = False
        self.typed = ""
        self.chosen = -1
        self.review_id = 0
        self.guess_marked = False
        card = self.session.current() if self.session else None
        self.order = list(range(len(card.choices))) if card is not None and _is_choice(card) else []
        self.rng.shuffle(self.order)

    def _translating(self) -> bool:
        return self.has_translation and self.translation_on

    def _set_translation(self, on: bool) -> None:
        self.translation_on = on
        self._render()

    def _render(self) -> None:
        """Draw the session's current question (or its end) from what we know now."""
        session = self.session
        if session is None:
            return
        card = session.current()
        self.session_back.setText(t("back_to", name=session.title) if session.file_id else t("back_practice"))
        titles = {practice.DAILY: t("session_daily"), practice.MORE: t("session_more")}
        self.session_heading.setText(titles.get(session.mode, session.title))
        # The bar moves to its new place, it does not jump (part D1).
        if card is None:
            self.session_progress.setText("")
            self.session_bar.set_target(100)
        else:
            number, count = session.progress()
            self.session_progress.setText(
                t("session_second" if session.second_try else "session_progress", number=number, count=count))
            self.session_bar.set_target(round(100 * (number - 1) / max(count, 1)))
        # At the end there is no "Question 3 of 8": the full bar starts at the page's margin.
        self.session_progress.setVisible(card is not None)

        self.answer_input = None
        clear_layout(self.card_box)
        if card is None:
            self._fill_summary()
        else:
            self._fill_top(card)
            self._fill_question(card)
            if _is_choice(card):
                self._fill_choice(card)
            else:
                self._fill_flashcard(card)
        self._take_focus()

    def _take_focus(self) -> None:
        """The focus: in the answer box (type, or just press Enter), else on the card, so the keys
        work without a click first."""
        if self.session is None or not self.isVisible():
            return
        if self.answer_input is not None:
            self.answer_input.setFocus()
        else:
            self.card.setFocus()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._take_focus()  # the page was opened on a session

    def _fill_top(self, card: PracticeCard) -> None:
        """Where the question comes from, its kind, and its "⋯" menu."""
        top = QHBoxLayout()
        top.setSpacing(theme.size("space-sm"))
        top.addWidget(self._dot(card.subject_color))
        source = ElidedLabel(i18n.facts(card.subject, card.lecture, card.section_title))
        source.setProperty("role", "small")
        source.setObjectName("source")
        top.addWidget(source, stretch=1)
        if self.session.second_try:
            top.addWidget(chip(t("second_try"), "soon"))
        top.addWidget(chip(t("kind_choice") if _is_choice(card) else t("kind_flashcard")))
        more = push_button(role="small")
        more.setObjectName("more")
        more.setToolTip(t("more_actions"))
        theme.set_icon(more, "ellipsis")
        size = theme.size("icon-size")
        more.setIconSize(QSize(size, size))
        menu = QMenu(more)
        if card.section_title and card.section_id:
            menu.addAction(t("open_its_section"), partial(self.section_requested.emit, card.file_id, card.section_id))
            menu.addSeparator()
        menu.addAction(t("remove_question"), self.remove_question)
        more.setMenu(menu)
        top.addWidget(more)
        self.card_box.addLayout(top)

    def _fill_question(self, card: PracticeCard) -> None:
        """The question in French, and its translation under it (unless the switch hides it)."""
        self.card_box.addSpacing(theme.size("space-sm"))
        question = label(card.question, "question")
        question.setObjectName("question")
        self.card_box.addWidget(question)
        translated = study_store.useful_translation(card.question, card.question_translated)
        if self._translating() and translated:
            translation = muted(translated)
            translation.setObjectName("question_translated")
            self.card_box.addWidget(translation)
        self.card_box.addSpacing(theme.size("space-sm"))

    # ----- a flashcard -----

    def _fill_flashcard(self, card: PracticeCard) -> None:
        box = self.card_box
        if not self.revealed:
            # Think, or type your answer first (the app does not check it), then show the answer.
            self.answer_input = QLineEdit(self.typed)
            self.answer_input.setObjectName("your_answer")
            self.answer_input.setPlaceholderText(t("your_answer_hint"))
            self.answer_input.textChanged.connect(self._typed)
            self.answer_input.returnPressed.connect(self.reveal)
            box.addWidget(self.answer_input)
            show = primary_button(t("show_answer"), default=False)
            show.setObjectName("show_answer")
            show.clicked.connect(self.reveal)
            row = QHBoxLayout()
            row.addWidget(show)
            row.addStretch()
            box.addLayout(row)
            return
        if self.typed.strip():
            yours = muted(t("your_answer", text=self.typed.strip()))
            yours.setObjectName("typed_answer")
            box.addWidget(yours)
        box.addWidget(self._answer_box(card))
        not_yet = push_button(t("not_yet"))
        not_yet.setObjectName("not_yet")
        not_yet.setToolTip(t("key_hint", name="1"))
        not_yet.clicked.connect(partial(self.answer_flashcard, False))
        knew = primary_button(t("knew_it"), default=False)
        knew.setObjectName("knew_it")
        knew.setToolTip(t("key_hint", name="2"))
        knew.clicked.connect(partial(self.answer_flashcard, True))
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        row.addWidget(not_yet)
        row.addWidget(knew)
        row.addStretch()
        box.addSpacing(theme.size("space-sm"))
        box.addLayout(row)
        hint = muted(self._flashcard_hint(card), "small")
        hint.setObjectName("next_hint")
        box.addWidget(hint)

    def _answer_box(self, card: PracticeCard) -> QFrame:
        """The right answer, in a soft box: French, then its translation."""
        frame = QFrame()
        frame.setProperty("role", "answer_box")
        inner = QVBoxLayout(frame)
        space = theme.size("space-md")
        inner.setContentsMargins(space, space, space, space)
        inner.setSpacing(theme.size("space-xs"))
        inner.addWidget(muted(t("answer_label"), "small"))
        answer = label(card.answer, "question")
        answer.setObjectName("answer")
        answer.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        inner.addWidget(answer)
        translated = study_store.useful_translation(card.answer, card.answer_translated)
        if self._translating() and translated:
            inner.addWidget(muted(translated))
        self._add_why(inner, card)
        return frame

    def _add_why(self, box: QVBoxLayout, card: PracticeCard) -> None:
        """Q4: why the right answer is right, shown after you answer (a question made before stage 5 has none)."""
        if not card.why:
            return
        why = muted(t("why_right", text=card.why))
        why.setObjectName("why")
        box.addWidget(why)
        translated = study_store.useful_translation(card.why, card.why_translated)
        if self._translating() and translated:
            translation = muted(translated, "small")
            translation.setObjectName("why_translated")
            box.addWidget(translation)

    def _flashcard_hint(self, card: PracticeCard) -> str:
        """What the two buttons will do, in words: it teaches how the reviews work."""
        if self.session.second_try:
            return t("second_try_note")
        if self._not_due(card):
            return t("next_review_same", date=_short_date(card.due_date))
        return t("next_review_days", days=practice.days_after_knew(card.step))

    def _not_due(self, card: PracticeCard) -> bool:
        """Practised by hand before its day: "I knew it" changes nothing."""
        return bool(card.due_date) and card.due_date > self.control.today().isoformat()

    def _typed(self, text: str) -> None:
        self.typed = text

    def reveal(self) -> None:
        """"Show answer" (or Enter)."""
        card = self.session.current() if self.session else None
        if card is None or _is_choice(card) or self.revealed:
            return
        self.revealed = True
        self._render()

    def answer_flashcard(self, knew: bool) -> None:
        """"I knew it" or "Not yet": saved (a first try), then the next question."""
        session = self.session
        card = session.current() if session else None
        if card is None or _is_choice(card) or not self.revealed or session.answered:
            return
        if not session.second_try:
            self.control.answer(card, knew, session.mode)
        session.answer(knew)
        self.next_question()

    # ----- multiple choice -----

    def _fill_choice(self, card: PracticeCard) -> None:
        box = self.card_box
        answered = self.chosen >= 0
        for number, index in enumerate(self.order):
            button = ChoiceButton(LETTERS[number % len(LETTERS)], card.choices[index])
            button.setObjectName(f"choice:{index}")
            if answered and index == card.correct:
                button.set_result("right")
            elif answered and index == self.chosen:
                button.set_result("wrong")
            button.clicked.connect(partial(self.choose, index))
            box.addWidget(button)
        if not answered:
            return
        right = self.chosen == card.correct and not self.guess_marked
        result = QHBoxLayout()
        result.setSpacing(theme.size("space-sm"))
        tag = chip(t("choice_right"), "done") if self.chosen == card.correct else chip(t("choice_wrong"), "late")
        tag.setObjectName("choice_result")
        result.addWidget(tag)
        if self.session.second_try:
            text = t("second_try_note")
        elif not right:
            text = t("choice_next_tomorrow")
        elif self._not_due(card):
            text = t("choice_next_same", date=_short_date(card.due_date))
        else:
            text = t("choice_next_days", days=practice.days_after_knew(card.step))
        hint = muted(text, "small")
        hint.setObjectName("next_hint")
        result.addWidget(hint, stretch=1)
        box.addSpacing(theme.size("space-sm"))
        box.addLayout(result)
        translated = study_store.useful_translation(card.answer, card.answer_translated)
        if self._translating() and translated:
            box.addWidget(muted(translated))
        self._add_why(box, card)
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        following = primary_button(t("next_question"), default=False)
        following.setObjectName("next")
        following.clicked.connect(self.next_question)
        row.addWidget(following)
        if self.review_id and self.chosen == card.correct and not self.guess_marked:
            # A right answer by luck: count it as "Not yet".
            guessed = push_button(t("i_guessed"))
            guessed.setObjectName("guessed")
            guessed.setToolTip(t("i_guessed_tip"))
            guessed.clicked.connect(self.mark_guessed)
            row.addWidget(guessed)
        row.addStretch()
        box.addSpacing(theme.size("space-sm"))
        box.addLayout(row)

    def choose(self, index: int) -> None:
        """You clicked a choice: the app checks it and saves the answer (a first try)."""
        session = self.session
        card = session.current() if session else None
        if card is None or not _is_choice(card) or self.chosen >= 0 or not 0 <= index < len(card.choices):
            return
        self.chosen = index
        knew = index == card.correct
        if not session.second_try:
            self.review_id = self.control.answer(card, knew, session.mode)
        session.answer(knew)
        self._render()

    def mark_guessed(self) -> None:
        """"I guessed": the saved answer becomes a miss, and the question comes back tomorrow."""
        if self.session is None or not self.review_id or self.guess_marked:
            return
        self.control.guessed(self.review_id)
        self.session.guessed()
        self.guess_marked = True
        self._render()

    # ----- moving on -----

    def next_question(self) -> None:
        """The next question (after an answer)."""
        if self.session is None or not self.session.answered:
            return
        self.session.next()
        self._new_question()
        self._render()

    def remove_question(self) -> None:
        """"Remove this question": never asked again (the lecture's page can put it back)."""
        card = self.session.current() if self.session else None
        if card is None:
            return
        self.control.remove(card.id)
        self.session.remove_current()
        self._new_question()
        self._render()

    def _fill_summary(self) -> None:
        """The end of a session: what you knew, what comes next, and "Done"."""
        session, box = self.session, self.card_box
        box.addWidget(label(t("session_done"), "card_title"))
        result = label(t("session_result", count=session.known + session.missed, known=session.known,
                         missed=session.missed), "strong")
        result.setObjectName("session_result")
        box.addWidget(result)
        if session.missed:
            box.addWidget(muted(t("session_missed_note")))
        numbers = self.control.numbers()
        if numbers.week:
            box.addWidget(muted(t("practice_coming", tomorrow=numbers.tomorrow, week=numbers.week), "small"))
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        done = primary_button(t("session_back"), default=False)
        done.setObjectName("session_back")
        done.clicked.connect(self.leave_session)
        row.addWidget(done)
        if session.mode != practice.HAND and (numbers.today or numbers.more):
            # More questions are ready: go on if you like.
            more = icon_button(t("practice_review_more", count=numbers.today or numbers.more), "play")
            more.setObjectName("review_more")
            more.clicked.connect(self.start_daily if numbers.today else self.start_more)
            row.addWidget(more)
        lecture = study_store.document(self.conn, session.file_id) if session.mode == practice.HAND else None
        if lecture is not None and self.study is not None:
            # I5: the whole test is answered: new questions join these ones (they keep their reviews).
            new_test = icon_button(t("new_test"), "refresh-cw")
            new_test.setObjectName("new_test")
            new_test.setToolTip(t("new_test_tip"))
            new_test.clicked.connect(partial(self.study.make_again, lecture, "questions"))
            row.addWidget(new_test)
        row.addStretch()
        box.addSpacing(theme.size("space-sm"))
        box.addLayout(row)

    # ----- the keys -----

    def _key_enter(self) -> None:
        """Enter: show a flashcard's answer, or go on after a multiple choice."""
        card = self.session.current() if self.session else None
        if card is None:
            return
        if _is_choice(card):
            self.next_question()
        else:
            self.reveal()

    def _key_number(self, number: int) -> None:
        """1 and 2 answer a flashcard (after its answer is shown); 1-4 choose."""
        card = self.session.current() if self.session else None
        if card is None:
            return
        if _is_choice(card):
            self._key_choice(number)
        elif self.revealed and number in (1, 2):
            self.answer_flashcard(number == 2)

    def _key_choice(self, number: int) -> None:
        card = self.session.current() if self.session else None
        if card is not None and _is_choice(card) and number <= len(self.order):
            self.choose(self.order[number - 1])


def _is_choice(card: PracticeCard) -> bool:
    """A multiple choice that can be shown (else it is asked like a flashcard)."""
    return card.kind == "choice" and len(card.choices) >= 2 and 0 <= card.correct < len(card.choices)


def _short_date(day: str) -> str:
    """'2026-11-24' -> '24 Nov', in the interface language."""
    return local_date(date.fromisoformat(day), "d MMM")


def _row_card(name: str) -> Card:
    """A row of the overview: a small card with a thin line around it."""
    box = Card(shadow=False)
    box.setProperty("compact", "true")
    box.setObjectName(name)
    space = theme.size("space-md")
    box.layout().setContentsMargins(space, space, space, space)
    return box
