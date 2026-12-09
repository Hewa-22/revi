"""
O13 (stage 8): a similar exam on its own page (the user's answers of 2026-11-26): its exercises with their points, a
statement's translation under "Translation", and "Show the solution" under each one (the solution step by step, the
result and its check; a result the AI is not sure of says so); then your points for it: an exercise with less than half
its points marks the parts it needs "Hard". A timer you may start (the exam's length, counting down; stopped at any
time), and "Save as PDF" (the exercises, then the solutions on the pages after them).
"""
import html
import re
import time
from functools import partial
from pathlib import Path

from PySide6.QtCore import QRegularExpression, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QRegularExpressionValidator, QTextDocument
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from app import fiche, i18n, old_exams
from app.i18n import t
from app.ui.exam_page import points_text
from app.ui.theme import theme
from app.ui.two_panes import FlowLayout, Hero, chip, empty_state, label, muted
from app.ui.widgets import (Card, VerticalScroll, clear_layout, help_button, hold_scroll, push_button, side_margins,
                            small_button)

POINTS_TEXT = r"\d{0,3}([.,]\d{0,2})?"
BODY = re.compile(r"<body[^>]*>(.*)</body>", re.DOTALL)
PRE = re.compile(r'<pre([^>]*?)style="')


def markdown_html(text: str) -> str:
    """A Markdown text as the HTML Qt makes of it, its body only (it goes inside a label or a page). Its code blocks
    wrap (in a Markdown label a long line of code made the label, the page and the whole window as wide as itself),
    and stay left to right on the left in Arabic too (the batch of stage 8: they were on the right)."""
    document = QTextDocument()
    document.setMarkdown(text or "")
    found = BODY.search(document.toHtml())
    body = found.group(1) if found else html.escape(text or "")
    return PRE.sub(r'<pre dir="ltr" align="left"\1style="white-space:pre-wrap; ', body)


def clock_text(seconds: float) -> str:
    """The time left: 1:52:10, or 9:05 under an hour."""
    seconds = max(0, round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


class MockExamPage(QWidget):
    """One similar exam: try it, open each solution, type your points."""

    back_requested = Signal()
    hard_requested = Signal(list)   # the parts (section ids) your points mark "Hard": the main window marks them
    done = Signal(str)              # the small message

    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.mock: old_exams.Mock | None = None
        self.exam_title = ""
        self.subject = ""
        self.color = 0
        self.show_translation = True
        self.solutions: set[str] = set()      # the exercises whose solution is open (until another exam is shown)
        self.translations: set[str] = set()   # ... and whose translation is open
        self.clock = time.monotonic           # the tests give a pretend clock (seconds)
        self.ends_at: float | None = None     # the timer's end on that clock; None: no timer
        self.ticker = QTimer(self)
        self.ticker.setInterval(1000)
        self.ticker.timeout.connect(self._tick)
        self.pick_file = self._pick_file      # the tests replace it: where the PDF goes, or None
        self.back_button = push_button(t("exam_back"), "crumb")
        self.back_button.setObjectName("mock_back")
        self.back_button.clicked.connect(self.back_requested)
        self.hero = Hero()
        self.timer_button = small_button(t("mock_timer_start"), "clock")
        self.timer_button.setObjectName("mock_timer")
        self.timer_button.clicked.connect(self.toggle_timer)
        self.time_label = label("", "strong", wrap=False)
        self.time_label.setObjectName("mock_time")
        pdf = small_button(t("mock_pdf"), "download")
        pdf.setObjectName("mock_pdf")
        pdf.clicked.connect(self.save_pdf)
        actions = FlowLayout(spacing=theme.size("space-sm"), one_line=True)
        for widget in (self.timer_button, self.time_label, pdf):
            actions.addWidget(widget)
        holder = QWidget()
        self.body = QVBoxLayout(holder)
        side_margins(self.body, bottom=theme.size("space-xxl"))
        self.body.setSpacing(theme.size("space-lg"))
        self.body.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll = VerticalScroll(holder)
        top = QVBoxLayout()
        side_margins(top)
        top.setSpacing(theme.size("space-md"))
        back = QHBoxLayout()
        back.addWidget(self.back_button)
        back.addStretch()
        back.addWidget(help_button(t("page_help_mock"), "page_help"))
        top.addLayout(back)
        top.addWidget(self.hero)
        top.addLayout(actions)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.size("space-md"), 0, 0)
        layout.setSpacing(theme.size("space-lg"))
        layout.addLayout(top)
        layout.addWidget(self.scroll, stretch=1)

    def show_mock(self, mock_id: int, exam_title: str, subject: str, color: int) -> None:
        """Another similar exam (or the same one again): its solutions closed, no timer."""
        if self.mock is None or self.mock.id != mock_id:
            self.solutions, self.translations = set(), set()
            self.stop_timer()
            self.scroll.verticalScrollBar().setValue(0)
        self.mock = old_exams.mock_exam(self.conn, mock_id)
        self.exam_title, self.subject, self.color = exam_title, subject, color
        self.refresh()

    def refresh(self) -> None:
        if self.mock is not None:
            self.mock = old_exams.mock_exam(self.conn, self.mock.id) or self.mock
        hold_scroll(self.body)
        clear_layout(self.body)
        if self.mock is None:
            self.hero.set_subject(None)
            self.hero.heading.setText("")
            self.hero.meta_label.setText("")
            self.body.addWidget(empty_state("graduation-cap", t("mock_gone")))
            return
        exam = self.mock.exam
        self.hero.set_subject(self.color)
        self.hero.heading.setText(exam.title_fr or t("mock_title"))
        self.hero.meta_label.setText(i18n.facts(self.subject, self.exam_title,
                                                t("exam_form_exercises", count=len(exam.exercises)),
                                                t("exam_form_points", points=points_text(exam.total_points)),
                                                t("time_minutes", minutes=exam.duration_minutes)
                                                if exam.duration_minutes else ""))
        self.timer_button.setVisible(bool(exam.duration_minutes))
        self._show_time()
        for exercise in exam.exercises:
            self.body.addWidget(self._exercise_card(exercise))
        self.body.addWidget(self._result_card())

    # ----- an exercise -----

    def _exercise_card(self, exercise) -> Card:
        box = Card(shadow=False)
        box.setObjectName(f"exercise:{exercise.number}")
        top = FlowLayout(spacing=theme.size("space-sm"), one_line=True)
        top.addWidget(label(t("mock_exercise", number=exercise.number), "card_title", wrap=False))
        top.addWidget(chip(t("exam_form_points", points=points_text(exercise.points))))
        top.addWidget(chip(t("exercise_kind_" + exercise.kind)))
        box.layout().addLayout(top)
        box.layout().addWidget(self._markdown(exercise.statement_fr, f"statement:{exercise.number}"))
        buttons = FlowLayout(spacing=theme.size("space-sm"), one_line=True)
        if self.show_translation and exercise.statement_translated:
            opened = exercise.number in self.translations
            translate = small_button(t("mock_hide_translation") if opened else t("mock_translation"), "globe")
            translate.setObjectName(f"translation:{exercise.number}")
            translate.clicked.connect(partial(self._toggle, self.translations, exercise.number))
            buttons.addWidget(translate)
        solved = exercise.number in self.solutions
        solution = small_button(t("mock_hide_solution") if solved else t("mock_show_solution"), "eye")
        solution.setObjectName(f"solution:{exercise.number}")
        solution.clicked.connect(partial(self._toggle, self.solutions, exercise.number))
        buttons.addWidget(solution)
        if exercise.number in self.translations and exercise.statement_translated:
            translated = self._markdown(exercise.statement_translated, f"translated:{exercise.number}")
            translated.setProperty("role", "muted")
            box.layout().addWidget(translated)
        box.layout().addLayout(buttons)
        if solved:
            box.layout().addSpacing(theme.size("space-sm"))
            box.layout().addWidget(label(t("mock_solution"), "strong", wrap=False))
            box.layout().addWidget(self._markdown(exercise.solution_fr, f"solution_text:{exercise.number}"))
            if exercise.answer_fr:
                box.layout().addWidget(self._markdown(t("mock_answer", answer=exercise.answer_fr),
                                                      f"answer:{exercise.number}"))
            if exercise.check_fr:
                check = self._markdown(t("mock_check", check=exercise.check_fr), f"check:{exercise.number}")
                check.setProperty("role", "muted")
                box.layout().addWidget(check)
            if not exercise.sure:
                unsure = label(t("mock_not_sure"), "error")
                unsure.setObjectName(f"not_sure:{exercise.number}")
                box.layout().addWidget(unsure)
        if solved or exercise.number in self.mock.points:
            box.layout().addLayout(self._points_row(exercise))
        return box

    def _points_row(self, exercise) -> QHBoxLayout:
        """Your points for an exercise (kept at once: Enter, or when you leave the field)."""
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        row.addWidget(label(t("mock_your_points"), "", wrap=False))
        field = QLineEdit(points_text(self.mock.points[exercise.number]) if exercise.number in self.mock.points else "")
        field.setObjectName(f"points:{exercise.number}")
        field.setValidator(QRegularExpressionValidator(QRegularExpression(POINTS_TEXT), field))
        field.setFixedWidth(theme.size("number-field-width"))
        field.editingFinished.connect(partial(self._save_points, exercise, field))
        row.addWidget(field)
        row.addWidget(label(t("mock_of_points", points=points_text(exercise.points)), "", wrap=False))
        row.addStretch()
        return row

    def _markdown(self, text: str, name: str) -> QLabel:
        block = label("")
        block.setObjectName(name)
        block.setTextFormat(Qt.TextFormat.RichText)
        block.setText(markdown_html(text))
        block.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return block

    def _toggle(self, opened: set, number: str) -> None:
        opened ^= {number}
        self.refresh()

    def _save_points(self, exercise, field: QLineEdit) -> None:
        """Your points for this exercise (at most its own; an empty field takes them away). The parts of an exercise
        under half its points become "Hard"."""
        if self.mock is None:
            return
        text = field.text().strip().replace(",", ".")
        points = dict(self.mock.points)
        if not text:
            points.pop(exercise.number, None)
        else:
            try:
                points[exercise.number] = min(float(text), exercise.points or float(text))
            except ValueError:
                return
        if points == self.mock.points:
            return
        old_exams.save_points(self.conn, self.mock.id, points)
        self.mock = old_exams.mock_exam(self.conn, self.mock.id) or self.mock
        weak = old_exams.weak_parts(self.mock)
        if weak:
            self.hard_requested.emit(weak)
        self.refresh()

    def _result_card(self) -> Card:
        """Your points in all (once you typed some), and the parts marked "Hard"."""
        box = Card(shadow=False)
        box.setObjectName("mock_result")
        box.layout().addWidget(label(t("mock_result_title"), "card_title", wrap=False))
        scored = self.mock.scored
        if scored is None:
            box.layout().addWidget(muted(t("mock_result_none")))
            return box
        typed = len(self.mock.points)
        total = sum(exercise.points for exercise in self.mock.exam.exercises if exercise.number in self.mock.points)
        result = label(t("mock_result", points=points_text(scored), total=points_text(total)), "strong")
        result.setObjectName("mock_score")
        box.layout().addWidget(result)
        if typed < len(self.mock.exam.exercises):
            box.layout().addWidget(muted(t("mock_result_some", count=typed, total=len(self.mock.exam.exercises)),
                                         "small"))
        if old_exams.weak_parts(self.mock):
            box.layout().addWidget(muted(t("mock_result_hard"), "small"))
        return box

    # ----- the timer -----

    def toggle_timer(self) -> None:
        if self.ends_at is None:
            self.start_timer()
        else:
            self.stop_timer()

    def start_timer(self) -> None:
        """The exam's length, counting down from now."""
        if self.mock is None or not self.mock.exam.duration_minutes:
            return
        self.ends_at = self.clock() + self.mock.exam.duration_minutes * 60
        self.ticker.start()
        self._show_time()

    def stop_timer(self) -> None:
        self.ends_at = None
        self.ticker.stop()
        self._show_time()

    def _tick(self) -> None:
        if self.ends_at is not None and self.clock() >= self.ends_at:
            self.ends_at = None
            self.ticker.stop()
            self.time_label.setText(t("mock_time_up"))
            self.timer_button.setText(t("mock_timer_start"))
            self.done.emit(t("mock_time_up"))
            return
        self._show_time()

    def _show_time(self) -> None:
        running = self.ends_at is not None
        self.timer_button.setText(t("mock_timer_stop") if running else t("mock_timer_start"))
        self.time_label.setText(t("mock_time_left", time=clock_text(self.ends_at - self.clock())) if running else "")

    # ----- the PDF -----

    def _pick_file(self, suggested: Path) -> Path | None:
        chosen, _kind = QFileDialog.getSaveFileName(self, t("mock_pdf"), str(suggested), t("mock_pdf_filter"))
        return Path(chosen) if chosen else None

    def save_pdf(self) -> None:
        """"Save as PDF": the exercises, then their solutions on the pages after them (to print)."""
        if self.mock is None:
            return
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(Path.home())
        name = re.sub(r'[<>:"/\\|?*]', " ", t("mock_pdf_name", subject=self.subject, date=self.mock.made_at[:10]))
        path = self.pick_file(Path(folder) / f"{' '.join(name.split())}.pdf")
        if path is None:
            return
        if fiche.write_pdf(Path(path), mock_html(self.mock, self.subject, self.exam_title), self.mock.exam.title_fr):
            self.done.emit(t("mock_pdf_saved", name=Path(path).name))
        else:
            self.done.emit(t("mock_pdf_failed", name=Path(path).name))


def mock_html(mock: old_exams.Mock, subject: str, exam_title: str) -> str:
    """The similar exam as an HTML page for the PDF: its exercises, then (a new page) their solutions."""
    exam = mock.exam
    direction = "rtl" if i18n.is_rtl() else "ltr"
    facts = i18n.facts(subject, exam_title, t("exam_form_points", points=points_text(exam.total_points)),
                       t("time_minutes", minutes=exam.duration_minutes) if exam.duration_minutes else "")
    parts = [f'<html><body dir="{direction}">', f"<h2>{html.escape(exam.title_fr or t('mock_title'))}</h2>",
             f"<p>{html.escape(facts)}</p>"]
    for exercise in exam.exercises:
        parts.append(f"<h3>{html.escape(t('mock_exercise', number=exercise.number))} ·"
                     f" {html.escape(t('exam_form_points', points=points_text(exercise.points)))}</h3>")
        parts.append(f'<div dir="ltr">{markdown_html(exercise.statement_fr)}</div>')
    parts.append(f'<h2 style="page-break-before: always">{html.escape(t("mock_solutions"))}</h2>')
    for exercise in exam.exercises:
        parts.append(f"<h3>{html.escape(t('mock_exercise', number=exercise.number))}</h3>")
        parts.append(f'<div dir="ltr">{markdown_html(exercise.solution_fr)}')
        if exercise.answer_fr:
            parts.append(markdown_html(t("mock_answer", answer=exercise.answer_fr)))
        if exercise.check_fr:
            parts.append(markdown_html(t("mock_check", check=exercise.check_fr)))
        parts.append("</div>")
        if not exercise.sure:
            parts.append(f"<p><i>{html.escape(t('mock_not_sure'))}</i></p>")
    parts.append("</body></html>")
    return "\n".join(parts)
