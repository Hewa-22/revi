"""
The page of one lecture (or any document) of a subject (Stage 8), in two panes (mockup C, chosen
on 2026-11-09). On one side: "Study pack" (lectures only) and the sections. Beside it, the
chosen one:
  - Study pack: Before studying (the introduction, and the goals as a checklist after studying: O11), the
    summary, a glossary, how many practice questions it has, with "Practise", and the questions you removed,
    with "Put back" (Stage 9b). The first time a lecture opens, the app asks to prepare it.
  - a section: its time, difficulty, pages and keywords; the buttons Read (at its page), Explain
    (AI, asks first; in English, French or Arabic), Videos (YouTube) and Search (Google); and its
    explanations, shown right there (kept: each language is made once, "Explain again" replaces it)
  - My notes (M5): your note on the whole document, and the notes of its sections (each section's card has its own)
  - O14: a lecture's "Exercises like the exam", a série's "Hint and solution" (a hint, then the solution step by
    step and its check, each on its own click)
The page remembers the item you chose in each lecture while the app runs. The first time: the
section where you stopped reading (a PDF), else "Study pack", else the first section.
"""
import html
import re
import sqlite3
from datetime import date
from functools import partial
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QVBoxLayout

from app import exam_exercises, i18n, notes_store, planner, progress_store, study, study_store
from app.ai import catalog
from app.analysis import FRENCH_TERMS, plain
from app.i18n import t
from app.progress_store import SectionProgress
from app.ui import motion
from app.ui.ask_analysis import made_by
from app.ui.date_rows import group_toggle, local_date
from app.ui.mock_exam_page import markdown_html
from app.ui.note_box import NoteBox
from app.ui.focus_timer import timer_tip
from app.ui.progress_control import reason_text
from app.ui.subject_page import document_meta, ring_with_word, study_time
from app.ui.theme import theme
from app.ui.two_panes import FlowLayout, HeroAction, TwoPanePage, chip, empty_state, hint_row, label, muted
from app.ui.widgets import (Card, CheckMark, ElidedLabel, ProgressRing, icon_button, primary_button, push_button,
                            side_margins, small_button)

# The key of "Study pack" in the list (the sections are "section:<id>").
OVERVIEW = "overview"
NOTES = "notes"   # M5: your notes
EXERCISES = "exercises"   # O14: a lecture's exercises like the exam, a série's hint and solution
# The languages of the explanations, each written in its own language (the same in every interface).
OWN_NAMES = {"en": "English", "fr": "Français", "ar": "العربية"}


class LecturePage(TwoPanePage):
    """One document of a subject, to study."""

    back_requested = Signal(str)       # "← Subject": the subject's name
    page_requested = Signal(str)       # K3: "← Activities": opened from that page, back to it
    read_requested = Signal(int, int)  # (file id, page): open the in-app reader
    # "Practise" (Stage 9b): (file id, section id, or 0 for the whole lecture)
    practice_requested = Signal(int, int)
    notes_changed = Signal()   # M5: a note was kept (the Fiche de cours follows)
    document_requested = Signal(int)   # O14: a série's own corrigé: its page
    planned_again = Signal(int)        # R7: "Plan it again" (the file id)

    def __init__(self, conn: sqlite3.Connection, etudes: Path, analysis_control, study_control,
                 show_translation: bool, progress_control, practice_control, parent=None):
        super().__init__(parent)
        self.set_help(t("page_help_lecture"))   # M2
        self.conn = conn
        self.etudes = etudes
        self.analysis = analysis_control
        self.study = study_control
        self.progress_control = progress_control  # Stage 9
        self.practice = practice_control          # Stage 9b
        # The lecture's practice questions, and the ones you removed (Stage 9b).
        self.cards: list = []
        self.removed: list = []
        self.removed_open = False
        self.show_translation = show_translation
        self.file_id = 0
        self.row = None
        self.sections: list = []
        self.pack: study.StudyPack | None = None
        self.explanations: dict[int, dict[str, str]] = {}  # section id -> {language: text}
        self.progress: dict[int, SectionProgress] = {}    # section id -> your progress (Stage 9)
        self.reading_page: int | None = None
        self.current_key = ""  # the item shown now
        self._shown = None  # what the page shows now: it is only rebuilt when it changes
        # Until the app closes: the item you chose in each lecture, and the language of the
        # explanation you looked at in each section.
        self.chosen: dict[int, str] = {}
        self.languages: dict[int, str] = {}
        # The section you marked as studied just now: its check mark pops once (part D1).
        self.just_studied = 0
        # O11: the goals' checklist was opened by itself (every part studied): it says why.
        self.goals_hint = False
        # The document whose list is built now: building it again keeps the list where you
        # scrolled it (part D2: sections are marked as studied from the list, one after another).
        self._listed = 0
        # O14: the exercises of this document (a lecture's, or a série's hint and solution), and what you opened in
        # them: (exercise id, "hint", "solution" or "translation"), until another document opens.
        self.exercises: list[exam_exercises.Saved] = []
        self.opened: set[tuple] = set()

        self.back_button.clicked.connect(self._back)
        # R7: a document you took out of the plan on Today ("Do not plan it") says so here, with "Plan it again".
        plan_again = small_button(t("plan_again"), "calendar")
        plan_again.setObjectName("plan_again")
        plan_again.clicked.connect(self._plan_again)
        self.plan_hint = hint_row(t("not_planned_text"), plan_again)
        self.plan_hint.setObjectName("not_planned")
        hint_place = QVBoxLayout()
        side_margins(hint_place)
        hint_place.addWidget(self.plan_hint)
        self.layout().insertLayout(1, hint_place)
        self.plan_hint.hide()
        # K3: the page it was opened from ("activities"), else "": the back link goes to the subject.
        self.back_page = ""
        self.list.chosen.connect(self.choose)
        self.list.chosen.connect(self._open_at_section)   # J7: a click on a section opens the PDF at its page

    def show_document(self, file_id: int, back_page: str = "") -> None:
        if file_id != self.file_id:
            self.opened = set()
        self.file_id = file_id
        self.back_page = back_page
        self.goals_hint = False
        self._shown = None
        self._listed = 0
        self.study.problem = ""
        self.refresh()

    def _back(self) -> None:
        """The back link: the page this one was opened from (K3), else the subject's page."""
        if self.back_page:
            self.page_requested.emit(self.back_page)
        else:
            self.back_requested.emit(self.row["subject"] if self.row else "")

    def _plan_again(self) -> None:
        """R7: the document is planned again (and its "You are behind" row shown again)."""
        planner.plan_again(self.conn, self.file_id)
        self.plan_hint.hide()
        self.planned_again.emit(self.file_id)

    def offer_pack(self) -> None:
        """The first time a lecture opens, ask to prepare its study pack."""
        if self.row is not None:
            self.study.offer_pack(self.row)

    def show_explanation(self, section_id: int, language: str) -> None:
        """An explanation is ready (or was saved before): show it in its section, in this language."""
        self.languages[section_id] = language
        key = f"section:{section_id}"
        if key in self.list.items:  # still this lecture
            self.chosen[self.file_id] = key
            self._shown = None
            self.refresh()

    # ----- showing -----

    def refresh(self) -> None:
        """Rebuild the page when what it shows changed."""
        self.show_problem(self.study.problem)
        if not self.file_id:
            return
        row = study_store.document(self.conn, self.file_id)
        if row is None:
            return
        self.row = row
        self.plan_hint.setVisible(self.file_id in planner.not_planned(self.conn))
        provider = self.analysis.provider.name
        self.sections = study_store.sections_of(self.conn, self.file_id)
        is_lecture = row["document_type"] == "cours"
        self.pack = study_store.pack_for(self.conn, row["sha256"], provider) if is_lecture else None
        self.explanations = study_store.explanations_of(self.conn, [section["id"] for section in self.sections],
                                                        provider)
        self.part_summaries = study_store.part_summaries_of(self.conn, [section["id"] for section in self.sections],
                                                            provider)
        # R4e (L5): which AI made each result.
        self.makers = study_store.pack_makers(self.conn, row["sha256"]) if self.pack is not None else {}
        section_ids = [section["id"] for section in self.sections]
        self.explanation_makers = study_store.makers_of(self.conn, "explanations", section_ids)
        self.summary_makers = study_store.makers_of(self.conn, "section_summaries", section_ids)
        preparing = self.study.is_running(("pack", row["sha256"]))
        explaining = tuple(sorted(key for key in self.study.running if key[0] in ("explain", "summary")))
        reading_page = study_store.reading_page(self.conn, self.file_id)
        self.reading_page = reading_page
        self.progress = progress_store.section_progress(self.conn, [section["id"] for section in self.sections])
        self.cards = self.practice.cards_of(self.file_id)
        self.removed = self.practice.cards_of(self.file_id, state="removed")
        practice_kind = exercises_kind(row)
        self.exercises = (exam_exercises.exercises_of(self.conn, self.file_id, practice_kind, provider) if practice_kind
                          else [])
        making = self.study.is_running((request_kind(row), self.file_id)) if practice_kind else False
        shown = (theme.current().mode, i18n.LANGUAGE, tuple(row), tuple(tuple(section) for section in self.sections),
                 tuple(saved.id for saved in self.exercises), making,
                 self.pack.model_dump_json() if self.pack else "", preparing, explaining, reading_page,
                 tuple(sorted((section_id, mine.seconds, mine.studied, mine.marked_hard, mine.misses)
                              for section_id, mine in self.progress.items())),
                 tuple(sorted((section_id, language, text) for section_id, texts in self.explanations.items()
                              for language, text in texts.items())),
                 tuple(sorted((section_id, language, text) for section_id, texts in self.part_summaries.items()
                              for language, text in texts.items())),
                 tuple((card.id, card.section_id) for card in self.cards),
                 tuple((card.id, card.question) for card in self.removed),
                 tuple(sorted(self.makers.items())), tuple(self.analysis.choice.listed()), self.study.provider.name)
        if shown == self._shown:
            return
        self._shown = shown

        # The header: back link, unit, title, facts, main button.
        name = study_store.name_of(row)
        self.back_button.setText(t("back_to", name=t("nav_" + self.back_page) if self.back_page else row["subject"]))
        unit = study_store.unit_folder(row["rel_path"])
        # "› A03" (in Arabic the mark makes it "A03 ‹", next to the back link).
        rtl_mark = i18n.RIGHT_TO_LEFT_MARK if i18n.is_rtl() else ""
        self.crumb_label.setText(rtl_mark + "› " + study_store.unit_label(unit) if unit else "")
        self.heading.setText(name)
        kind = FRENCH_TERMS.get(row["document_type"] or "", "")
        translated = study_store.useful_translation(name, row["name_translated"])
        # The header (part D2): the subject's colour, a ring of the sections you studied, and
        # under the facts how far you are.
        self.hero.set_subject(row["subject_color"])
        studying = study_store.to_study(self.sections)   # P37: never the parts not for studying (light yellow)
        done = {section["id"] for section in studying if self.progress.get(section["id"], SectionProgress()).studied}
        left = sum(section["est_minutes"] or 0 for section in studying if section["id"] not in done)
        how_far = ""
        if studying:
            percent = round(100 * len(done) / len(studying))
            ring = ProgressRing(percent, row["subject_color"], t("percent_value", value=percent),
                                name=f"lecture-ring:{self.file_id}", on_band=True)
            ring.setObjectName("lecture_ring")
            self.hero.set_lead(ring_with_word(ring))
            rest = t("time_left", time=study_time(left)) if left else ""
            how_far = i18n.facts(t("lecture_progress", studied=len(done), count=len(studying)), rest)
        else:
            self.hero.set_lead(None)
        self.meta_label.setText(i18n.lines(translated if self.show_translation else "",
                                           i18n.facts(kind[:1].upper() + kind[1:], document_meta(row)), how_far))
        # The main button: made again with each rebuild (its icon's colour).
        self.read_button = HeroAction("book-open", self._read_text(row, reading_page))
        self.read_button.setObjectName("read")
        self.read_button.clicked.connect(self.read)
        self.hero.set_side(self.read_button)

        # The list: "Goals and glossary", then the sections, each with its circle (part D2): a
        # click on the circle marks the section as studied, or takes that back.
        self.list.clear()
        keys = []
        if is_lecture:
            ready = "✓" if self.pack is not None else ("…" if preparing else "")
            self.list.add_item(OVERVIEW, t("pane_overview"), ready, lead=_list_icon("sparkles"))
            keys.append(OVERVIEW)
        if practice_kind:
            # O14: a lecture's exercises like the exam, a série's hint and solution.
            count = str(len(self.exercises)) if self.exercises else ("…" if making else "")
            self.list.add_item(EXERCISES, t("pane_exercises" if practice_kind == exam_exercises.LECTURE
                                            else "pane_serie_help"), count, lead=_list_icon("target"))
            keys.append(EXERCISES)
        # M5: your notes, on every document (also one that is not analyzed).
        self.list.add_item(NOTES, t("my_notes"), "", lead=_list_icon("pencil"))
        keys.append(NOTES)
        if self.sections:
            self.list.add_title(t("lecture_sections", count=len(self.sections)))
        for number, section in enumerate(self.sections, start=1):
            key = f"section:{section['id']}"
            minutes = t("time_minutes", minutes=section["est_minutes"]) if section["est_minutes"] else ""
            mine = self.progress.get(section["id"], SectionProgress())
            state = progress_store.state(section, mine, reading_page)
            circle = CheckMark(pop=section["id"] == self.just_studied, state="done" if mine.studied else state,
                               clickable=True)
            circle.setObjectName(f"circle:{section['id']}")
            circle.setToolTip(t("studied_undo_tip") if mine.studied else t("mark_studied"))
            circle.clicked.connect(partial(self._mark_studied, section["id"], not mine.studied))
            item =self.list.add_item(key, f"{number}. {section['title_fr']}", minutes, lead=circle)
            if not section["for_study"]:
                # J6: not for studying (the teacher, contact, help): light yellow, out of the plan and the progress.
                item.setProperty("info", "true")
                item.setToolTip(t("not_for_study_tip"))
            keys.append(key)
        self.list.setVisible(bool(keys))

        key = self._first_key(keys, reading_page)
        # The same document built again: the list stays where you scrolled it.
        self.list.choose(key, scroll=self._listed != self.file_id)
        self._listed = self.file_id
        self._show_item(key)

    def _first_key(self, keys: list[str], reading_page: int | None) -> str:
        """The item to show: the one you chose before, else where you stopped reading, else
        "Goals and glossary", else the first section."""
        key = self.chosen.get(self.file_id, "")
        if key in keys:
            return key
        if reading_page and self.row["rel_path"].lower().endswith(".pdf"):
            started = [section for section in self.sections
                       if section["start_page"] and section["start_page"] <= reading_page]
            if started:
                return f"section:{started[-1]['id']}"
        if OVERVIEW in keys:
            return OVERVIEW
        # M5: your notes only when you choose them; O14: a série opens on its first part, not its solutions.
        others = [key for key in keys if key not in (NOTES, EXERCISES)] or [key for key in keys if key != NOTES]
        return others[0] if others else ""

    def choose(self, key: str) -> None:
        """You chose an item in the list: show it, and remember it."""
        self.chosen[self.file_id] = key
        self.goals_hint = self.goals_hint and key == OVERVIEW
        if key != self.current_key:
            # Only on your click, never on a refresh: what you chose fades in.
            motion.cross_fade(self.detail_scroll, partial(self._show_item, key))

    def _open_at_section(self, key: str) -> None:
        """J7, your click on a section of a PDF: the whole PDF in the app's reader at the section's first page
        (the section's card shows beside the list as before)."""
        section = next((section for section in self.sections if key == f"section:{section['id']}"), None)
        if section is not None and section["start_page"] and self.row["rel_path"].lower().endswith(".pdf"):
            self.read_requested.emit(self.row["id"], section["start_page"])

    def _show_item(self, key: str) -> None:
        """The chosen item, in one card beside the list. Nothing to show yet (no study pack, a
        file that is not analyzed): an empty place that says what to do (part D2)."""
        same = key == self.current_key   # K11: built again after a click: it stays where you were
        self.current_key = key
        self.clear_detail(keep=same)
        number, section = next(((number, section) for number, section in enumerate(self.sections, start=1)
                                if key == f"section:{section['id']}"), (0, None))
        no_pack = (key == OVERVIEW and self.pack is None
                   and not self.study.is_running(("pack", self.row["sha256"])))
        if no_pack:
            prepare = primary_button(t("pack_prepare"), default=False, icon_name="sparkles")
            prepare.setObjectName("prepare_pack")
            prepare.clicked.connect(partial(self.study.make_pack, self.row))
            self.detail.addWidget(empty_state("sparkles", t("empty_pack_title"), t("pack_intro"), prepare))
        elif key not in (OVERVIEW, NOTES, EXERCISES) and section is None:
            self.detail.addWidget(self._nothing_to_study())
        if (no_pack and not self.cards and not self.removed) or (key not in (OVERVIEW, NOTES, EXERCISES)
                                                                 and section is None):
            self.detail.addStretch()
            return
        panel = Card(shadow=False)
        panel.setProperty("compact", "true")
        panel.setObjectName("detail")
        box = panel.layout()
        space = theme.size("space-xl")
        box.setContentsMargins(space, theme.size("space-lg"), space, space)
        box.setSpacing(theme.size("space-sm"))
        if no_pack:
            # The lecture changed: the questions of its earlier pack can still be practised.
            self._fill_questions(box)
        elif key == OVERVIEW:
            self._fill_overview(box)
        elif key == NOTES:
            self._fill_notes(box)
        elif key == EXERCISES:
            self._fill_exercises(box)
        else:
            self._fill_section(box, number, section)
        self.detail.addWidget(panel)
        self.detail.addStretch()

    def _nothing_to_study(self) -> QFrame:
        """A document without sections: not analyzed yet (with the button to analyze it: it asks
        first), or analyzed with nothing to study in it."""
        if self.row["document_type"]:
            return empty_state("file-text", t("empty_sections_title"), t("lecture_no_sections"))
        analyze = icon_button(t("analyze_this"), "sparkles")
        analyze.setObjectName("analyze_this")
        analyze.clicked.connect(partial(self.analysis.ask_files, [self.file_id]))
        return empty_state("sparkles", t("empty_analysis_title"), t("lecture_not_analyzed"), analyze)

    def _read_text(self, row, reading_page: int | None) -> str:
        """The main button: read the PDF (or continue it), open the website, or open the file."""
        if row["rel_path"].lower().endswith(".pdf"):
            return t("read_continue", page=reading_page) if reading_page and reading_page > 1 else t("read")
        return t("read_website") if row["url"] else t("read_file")

    # ----- Goals and glossary -----

    def _fill_overview(self, box: QVBoxLayout) -> None:
        """The study pack: Before studying (the introduction and the goals, a checklist after studying: O11), the
        summary, the glossary and the questions. (No pack yet: see _show_item.)"""
        row = self.row
        box.addWidget(label(t("pack_title"), "card_title"))
        if self.study.is_running(("pack", row["sha256"])):
            box.addWidget(muted(t("pack_preparing", provider=self.study.provider.label)))
            return

        # O11: Before studying, then (G4) the summary made on the AI page (Markdown, in the languages chosen there).
        if study.has(self.pack, "before"):
            box.addLayout(self._heading(t("ai_part_before"), "before"))
            if self.pack.introduction:
                box.addWidget(self._markdown(self.pack.introduction, "pack_introduction"))
                box.addSpacing(theme.size("space-sm"))
            if self.pack.goals:
                self._fill_goals(box)
            box.addSpacing(theme.size("space-sm"))
        if self.pack.summary:
            box.addLayout(self._heading(t("ai_part_summary"), "summary"))
            summary = self._markdown(self.pack.summary, "pack_summary")
            if row["rel_path"].lower().endswith(".pdf"):
                # Q3: a point's page "(p. 12)" opens the reader there.
                summary.setText(page_links(self.pack.summary))
                summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
                summary.linkActivated.connect(self._open_page_link)
            box.addWidget(summary)
            box.addSpacing(theme.size("space-sm"))
        if self.pack.glossary:
            box.addSpacing(theme.size("space-sm"))
            box.addLayout(self._heading(t("pack_glossary", count=len(self.pack.glossary)), "glossary"))
            for term in self.pack.glossary:
                box.addLayout(term_lines(term))
        if study.has(self.pack, "formulas"):
            box.addSpacing(theme.size("space-sm"))
            self._fill_formulas(box)
        box.addSpacing(theme.size("space-sm"))
        self._fill_questions(box)

    def _fill_formulas(self, box: QVBoxLayout) -> None:
        """O12: the lecture's formulas, each with its symbols, their units and when to use it (or: it has none)."""
        box.addLayout(self._heading(t("pack_formulas", count=len(self.pack.formulas)), "formulas"))
        if not self.pack.formulas:
            box.addWidget(muted(t("formulas_none"), "small"))
        for number, formula in enumerate(self.pack.formulas):
            name = label(html.escape(formula.name_fr), "strong")
            name.setTextFormat(Qt.TextFormat.RichText)
            box.addWidget(name)
            translated = study_store.useful_translation(formula.name_fr, formula.name_translated)
            if self.show_translation and translated:
                box.addWidget(muted(translated, "small"))
            shown = label(study.formula_html(formula.formula))
            shown.setObjectName(f"formula:{number}")
            shown.setTextFormat(Qt.TextFormat.RichText)
            shown.setIndent(theme.size("space-md"))
            box.addWidget(shown)
            symbols = [f"{study.formula_html(symbol.symbol)} : {html.escape(self._meaning(symbol))}"
                       + (f" ({study.formula_html(symbol.unit)})" if symbol.unit else "") for symbol in formula.symbols]
            when = formula.when_fr.strip()
            translated = study_store.useful_translation(formula.when_fr, formula.when_translated)
            if when and self.show_translation and translated:
                when += f" — {translated}"
            if when:
                symbols.append(html.escape(t("formula_when", text=when)))
            if symbols:
                details = muted("<br>".join(symbols), "small")
                details.setTextFormat(Qt.TextFormat.RichText)
                details.setIndent(theme.size("space-md"))
                box.addWidget(details)

    def _meaning(self, symbol) -> str:
        """A symbol's meaning: French, with its translation when it is shown."""
        translated = study_store.useful_translation(symbol.meaning_fr, symbol.meaning_translated)
        return f"{symbol.meaning_fr} ({translated})" if self.show_translation and translated else symbol.meaning_fr

    def _open_page_link(self, link: str) -> None:
        if link.startswith("page:") and link[5:].isdigit() and self.row is not None:
            self.read_requested.emit(self.row["id"], int(link[5:]))

    def _markdown(self, text: str, name: str) -> QLabel:
        block = label("")
        block.setObjectName(name)
        block.setTextFormat(Qt.TextFormat.MarkdownText)
        block.setText(text)
        return block

    def _fill_goals(self, box: QVBoxLayout) -> None:
        """O11: the goals, a checklist after studying: each "I can" or "Not yet" (which marks its part "Hard")."""
        box.addWidget(_strong(t("pack_goals")))
        note = label(t("goals_all_studied"), "strong") if self.goals_hint else muted(t("goals_check_hint"), "small")
        note.setObjectName("goals_hint")
        box.addWidget(note)
        answers = study_store.goal_answers(self.conn, self.file_id)
        for number, goal in enumerate(self.pack.goals):
            line = QHBoxLayout()
            line.setSpacing(theme.size("space-sm"))
            text = label("• " + goal.text_fr)
            text.setObjectName(f"goal:{number}")
            line.addWidget(text, stretch=1)
            answer = answers.get(plain(goal.text_fr), "")
            for key in ("can", "not_yet"):
                button = push_button(t("goal_" + key), "segment")
                button.setObjectName(f"goal_{key}:{number}")
                button.setCheckable(True)
                button.setChecked(answer == key)
                button.setAutoDefault(False)
                button.clicked.connect(partial(self._answer_goal, goal, "" if answer == key else key))
                line.addWidget(button, alignment=Qt.AlignmentFlag.AlignTop)
            box.addLayout(line)
            translated = study_store.useful_translation(goal.text_fr, goal.text_translated)
            if self.show_translation and translated:
                # The translation on its own lighter line, under its goal.
                translation = muted(translated, "small")
                translation.setIndent(theme.size("space-md"))
                box.addWidget(translation)

    def _answer_goal(self, goal, answer: str) -> None:
        """O11: "I can" or "Not yet" (a second click takes it back). "Not yet" marks the goal's part "Hard"."""
        section = self.sections[goal.section - 1] if 1 <= goal.section <= len(self.sections) else None
        section_id = section["id"] if section is not None else None
        hard_now = bool(section_id) and self.progress.get(section_id, SectionProgress()).marked_hard
        hard = study_store.answer_goal(self.conn, self.file_id, goal.text_fr, section_id, answer, hard_now)
        if hard is not None:
            self.progress_control.set_hard(section_id, hard)   # the pages follow (`changed`)
        else:
            self._show_item(self.current_key)

    def _heading(self, text: str, part: str) -> QHBoxLayout:
        """A product's heading, with which AI made it (R4e) and "Make it again" (I5: a new version, even when one
        exists; R4e: with two AIs or more, a menu says with which)."""
        row = QHBoxLayout()
        row.addWidget(_strong(text))
        # One line beside the heading (a wrapping label there was cut into two short lines), shortened when narrow.
        maker = ElidedLabel(made_by(self.makers.get(part)))
        maker.setProperty("role", "small")
        maker.setObjectName(f"made_by:{part}")
        row.addWidget(maker, stretch=1)
        again = icon_button(t("make_again"), "refresh-cw")
        again.setObjectName(f"again:{part}")
        again.setToolTip(t("make_again_tip"))
        again.clicked.connect(partial(self._make_again, part, again))
        row.addWidget(again)
        return row

    def _make_again(self, part: str, button, *_arguments) -> None:
        """R4e: one AI: made again at once; several: "With Claude", "With ChatGPT"… (the study help's AI first)."""
        names = self.analysis.choice.listed()
        if len(names) < 2 or self.analysis.choice.fixed is not None:
            self.study.make_again(self.row, part)
            return
        menu = QMenu(button)
        menu.setObjectName("again_menu")
        current = self.study.provider.name
        for name in [current] + [other for other in names if other != current]:
            action = menu.addAction(t("make_again_with", ai=catalog.label_of(name)))
            action.setObjectName(f"again_with:{name}")
            action.triggered.connect(partial(self.study.make_again, self.row, part, "" if name == current else name))
        self.show_menu(menu, button)

    def show_menu(self, menu: QMenu, button) -> None:
        """The tests: their own (they trigger the menu's action)."""
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()

    def _fill_questions(self, box: QVBoxLayout) -> None:
        """The lecture's practice questions (Stage 9b): how many, "Practise" (all of them, by hand,
        on the Practice page), and the questions you removed, each with "Put back"."""
        line = QHBoxLayout()
        line.setSpacing(theme.size("space-md"))
        # One line: beside a button, a wrapping text was cut into two short lines.
        line.addWidget(label(t("pack_questions", count=len(self.cards)), "strong", wrap=False))
        if self.cards:
            practise = icon_button(t("practise"), "layers")
            practise.setObjectName("practise")
            practise.clicked.connect(partial(self.practice_requested.emit, self.file_id, 0))
            line.addWidget(practise)
        if self.pack is not None and self.pack.questions:
            # I5: new questions that join these ones (they keep their reviews).
            new_test = icon_button(t("new_test"), "refresh-cw")
            new_test.setObjectName("new_test")
            new_test.setToolTip(t("new_test_tip"))
            new_test.clicked.connect(partial(self.study.make_again, self.row, "questions"))
            line.addWidget(new_test)
        line.addStretch()
        box.addLayout(line)
        if not self.removed:
            return
        toggle = group_toggle(t("removed_questions", count=len(self.removed)), self.removed_open, self._toggle_removed)
        toggle.setObjectName("removed_toggle")
        box.addWidget(toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        if self.removed_open:
            for card in self.removed:
                row = QHBoxLayout()
                row.setSpacing(theme.size("space-md"))
                row.addWidget(muted(card.question, "small"), stretch=1)
                back = push_button(t("put_back"), "small")
                back.setObjectName("put_back")
                back.clicked.connect(partial(self.practice.restore, card.id))
                row.addWidget(back, alignment=Qt.AlignmentFlag.AlignTop)
                box.addLayout(row)

    def _toggle_removed(self) -> None:
        self.removed_open = not self.removed_open
        self._show_item(self.current_key)

    # ----- O14: exercises like the exam, a série's hint and solution -----

    def _fill_exercises(self, box: QVBoxLayout) -> None:
        """A lecture's exercises like the exam (what they follow, each one, "More exercises"), or a série's hint and
        solution: none when it has its own corrigé (it opens) or a hand-in still to come (never for marked work)."""
        lecture = exercises_kind(self.row) == exam_exercises.LECTURE
        box.addWidget(label(t("pane_exercises") if lecture else t("pane_serie_help"), "card_title"))
        if not lecture:
            correction = exam_exercises.correction_of(self.conn, self.row)
            if correction is not None:
                box.addWidget(muted(t("serie_has_correction", name=study_store.name_of(correction))))
                button = small_button(t("open_document"), "check")
                button.setObjectName("open_correction")
                button.clicked.connect(partial(self.document_requested.emit, correction["id"]))
                box.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
                return
            hand_in = exam_exercises.hand_in(self.conn, self.row, date.today())
            if hand_in is not None:
                day = local_date(date.fromisoformat(hand_in.due_date), "dddd d MMMM")
                box.addWidget(muted(t("serie_handed_in", date=day)))
                return
        made_from = self.exercises[-1].made_from if self.exercises else None
        intro = (t("exercises_intro") if made_from is None else t(f"exercises_from_{made_from or 'lecture'}"))
        box.addWidget(muted(intro if lecture else t("serie_help_intro"), "small"))
        making = self.study.is_running((request_kind(self.row), self.file_id))
        if making:
            box.addWidget(muted(t("exercises_making", provider=self.study.provider.label)))
        for saved in self.exercises:
            box.addSpacing(theme.size("space-sm"))
            self._exercise(box, saved)
        if making:
            return
        if self.exercises:
            button = small_button(t("exercises_more") if lecture else t("serie_help_again"), "sparkles")
        else:
            button = primary_button(t("exercises_make") if lecture else t("serie_help_make"), default=False,
                                    icon_name="sparkles")
        button.setObjectName("make_exercises")
        button.clicked.connect(partial(self.study.make_exercises if lecture else self.study.help_serie, self.row))
        box.addSpacing(theme.size("space-sm"))
        box.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)

    def _exercise(self, box: QVBoxLayout, saved) -> None:
        """One exercise: its statement, then "Translation", "Hint" and "Show the solution", each on its own click."""
        exercise, key = saved.exercise, saved.id
        top = FlowLayout(spacing=theme.size("space-sm"), one_line=True)
        top.addWidget(label(t("mock_exercise", number=exercise.number), "strong", wrap=False))
        top.addWidget(chip(t("exercise_kind_" + exercise.kind)))
        box.addLayout(top)
        box.addWidget(self._rich(exercise.statement_fr, f"statement:{key}"))
        translated = self.show_translation and bool(exercise.statement_translated)
        if translated and (key, "translation") in self.opened:
            box.addWidget(self._rich(exercise.statement_translated, f"translated:{key}", "muted"))
        buttons = FlowLayout(spacing=theme.size("space-sm"), one_line=True)
        for what, shown, hidden, icon, wanted in (
                ("translation", "mock_translation", "mock_hide_translation", "globe", translated),
                ("hint", "exercise_hint", "exercise_hide_hint", "info", True),
                ("solution", "mock_show_solution", "mock_hide_solution", "eye", True)):
            if not wanted:
                continue
            opened = (key, what) in self.opened
            button = small_button(t(hidden if opened else shown), icon)
            button.setObjectName(f"{what}:{key}")
            button.clicked.connect(partial(self._open_part, key, what))
            buttons.addWidget(button)
        box.addLayout(buttons)
        if (key, "hint") in self.opened:
            box.addWidget(self._rich(t("exercise_hint_text", hint=exercise.hint_fr), f"hint_text:{key}"))
            if translated and exercise.hint_translated and (key, "translation") in self.opened:
                box.addWidget(self._rich(exercise.hint_translated, f"hint_translated:{key}", "muted"))
        if (key, "solution") in self.opened:
            box.addWidget(label(t("mock_solution"), "strong", wrap=False))
            box.addWidget(self._rich(exercise.solution_fr, f"solution_text:{key}"))
            if exercise.answer_fr:
                box.addWidget(self._rich(t("mock_answer", answer=exercise.answer_fr), f"answer:{key}"))
            if exercise.check_fr:
                box.addWidget(self._rich(t("mock_check", check=exercise.check_fr), f"check:{key}", "muted"))
            if not exercise.sure:
                unsure = label(t("mock_not_sure"), "error")
                unsure.setObjectName(f"not_sure:{key}")
                box.addWidget(unsure)

    def _rich(self, text: str, name: str, role: str = "") -> QLabel:
        """The AI's Markdown as rich text whose code blocks wrap (mock_exam_page.markdown_html())."""
        block = label("", role)
        block.setObjectName(name)
        block.setTextFormat(Qt.TextFormat.RichText)
        block.setText(markdown_html(text))
        block.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return block

    def _open_part(self, key: int, what: str) -> None:
        self.opened ^= {(key, what)}
        self._show_item(self.current_key)

    # ----- your notes (M5) -----

    def _note_box(self, section_id: int, placeholder: str) -> NoteBox:
        box = NoteBox(self.conn, self.file_id, section_id, placeholder)
        box.saved.connect(self.notes_changed)
        return box

    def _fill_notes(self, box: QVBoxLayout) -> None:
        """Your note on the whole document, then the notes of its sections (each opens its section)."""
        box.addWidget(label(t("my_notes"), "card_title"))
        box.addWidget(muted(t("notes_private"), "small"))
        box.addWidget(self._note_box(notes_store.DOCUMENT, t("notes_document_placeholder")))
        if self.sections:
            texts = notes_store.notes_of(self.conn, self.file_id)
            box.addSpacing(theme.size("space-sm"))
            box.addWidget(_strong(t("notes_on_sections")))
            written = [(number, section) for number, section in enumerate(self.sections, start=1)
                       if texts.get(section["id"], "").strip()]
            if not written:
                box.addWidget(muted(t("notes_sections_none"), "small"))
            for number, section in written:
                row = QHBoxLayout()
                row.setSpacing(theme.size("space-md"))
                row.addWidget(label(f"{number}. {section['title_fr']}", "strong"), stretch=1)
                go = push_button(t("open_section"), "small")
                go.setObjectName(f"note_open:{section['id']}")
                go.clicked.connect(partial(self._open_from_notes, f"section:{section['id']}"))
                row.addWidget(go, alignment=Qt.AlignmentFlag.AlignTop)
                box.addLayout(row)
                text = muted(texts[section["id"]].strip())
                text.setTextFormat(Qt.TextFormat.PlainText)   # your words, never read as HTML
                box.addWidget(text)
        # P36: a note on a part that left the lecture (a new version renamed it) stays, with the part's old title.
        left = notes_store.left_notes(self.conn, self.file_id)
        if left:
            box.addSpacing(theme.size("space-sm"))
            box.addWidget(_strong(t("notes_left_parts")))
            box.addWidget(muted(t("notes_left_hint"), "small"))
        for section_id, title in left:
            old = label(title or t("notes_left_untitled"))
            old.setTextFormat(Qt.TextFormat.PlainText)
            old.setObjectName(f"note_left:{section_id}")
            box.addWidget(old)
            box.addWidget(self._note_box(section_id, t("notes_section_placeholder")))

    def _open_from_notes(self, key: str) -> None:
        self.list.choose(key)
        self.choose(key)

    # ----- a section -----

    def _fill_section(self, box: QVBoxLayout, number: int, section) -> None:
        """One section: its facts, title, keywords and buttons, then its explanation."""
        row = self.row
        facts = [t("section_position", number=number, count=len(self.sections))]
        if section["est_minutes"]:
            facts.append(t("results_minutes", minutes=section["est_minutes"]))
        if section["difficulty"]:
            facts.append(t("results_difficulty", level=section["difficulty"]))
        if section["start_page"]:
            same = not section["end_page"] or section["end_page"] == section["start_page"]
            facts.append(t("results_page", page=section["start_page"]) if same
                         else t("results_pages", start=section["start_page"], end=section["end_page"]))
        box.addWidget(muted(i18n.facts(*facts), "small"))
        title = label(section["title_fr"], "card_title")
        title.setObjectName(f"section:{section['id']}")
        box.addWidget(title)
        translated = study_store.useful_translation(section["title_fr"], section["title_translated"])
        if self.show_translation and translated:
            box.addWidget(muted(translated))

        keywords = study_store.words(section["keywords_fr"])
        words_en = study_store.words(section["keywords_en"]) or [section["title_fr"]]
        words_fr = keywords or [section["title_fr"]]
        if keywords:
            chips = FlowLayout(spacing=theme.size("space-xs"))
            for word in keywords:
                chips.addWidget(chip(word))
            box.addSpacing(theme.size("space-xs"))
            box.addLayout(chips)

        # The buttons go on to a second line when the pane is narrow.
        buttons = FlowLayout(spacing=theme.size("space-sm"))
        if section["start_page"] and row["rel_path"].lower().endswith(".pdf"):
            read = icon_button(t("read"), "book-open")
            read.setToolTip(t("read_page_tip", page=section["start_page"]))
            read.clicked.connect(partial(self.read_requested.emit, row["id"], section["start_page"]))
            buttons.addWidget(read)
        explaining = any(key[0] == "explain" and key[1] == section["id"] for key in self.study.running)
        # J8: one AI button, for this part or for the whole lecture (each asks first, with its cost).
        ai = icon_button(t("ai_menu"), "sparkles")
        ai.setObjectName("ai_menu")
        menu = QMenu(ai)
        menu.addSection(t("ai_menu_part"))
        explain_menu = menu.addMenu(t("explain"))
        summary_menu = menu.addMenu(t("ai_menu_part_summary"))
        # Each language is written in its own language.
        for language in OWN_NAMES:
            explain_menu.addAction(t("explain_in_" + language), partial(self.study.explain, row, section, language))
            summary_menu.addAction(OWN_NAMES[language], partial(self.study.summarize_part, row, section, language))
        menu.addSection(t("ai_menu_lecture"))
        menu.addAction(t("ai_menu_new_test"), partial(self.study.make_again, row, "questions"))
        menu.addAction(t("ai_menu_lecture_summary"), partial(self.study.make_again, row, "summary"))
        ai.setMenu(menu)
        buttons.addWidget(ai)
        videos = icon_button(t("videos"), "external-link")
        videos.setToolTip(t("videos_tip", words=", ".join(words_en)))
        videos.clicked.connect(partial(open_address, study.search_url("youtube", words_en)))
        buttons.addWidget(videos)
        search = icon_button(t("search"), "search")
        menu = QMenu(search)
        menu.addAction(t("search_google_en"), partial(open_address, study.search_url("google", words_en)))
        menu.addAction(t("search_google_fr"), partial(open_address, study.search_url("google", words_fr)))
        menu.addAction(t("search_youtube_fr"), partial(open_address, study.search_url("youtube", words_fr)))
        search.setMenu(menu)
        buttons.addWidget(search)
        box.addSpacing(theme.size("space-sm"))
        box.addLayout(buttons)

        self._fill_section_questions(box, section)
        self._fill_progress(box, section)
        # M5: your note on this section.
        box.addSpacing(theme.size("space-sm"))
        box.addWidget(_strong(t("my_notes")))
        box.addWidget(self._note_box(section["id"], t("notes_section_placeholder")))
        line = QFrame()
        line.setProperty("role", "pane_line")
        box.addSpacing(theme.size("space-sm"))
        box.addWidget(line)
        box.addSpacing(theme.size("space-sm"))
        self._fill_explanation(box, section, explaining)
        self._fill_part_summaries(box, section)

    def _fill_section_questions(self, box: QVBoxLayout, section) -> None:
        """How many practice questions the section has, and "Practise" (Stage 9b: these questions,
        by hand, on the Practice page)."""
        count = sum(1 for card in self.cards if card.section_id == section["id"])
        if not count:
            return
        line = QHBoxLayout()
        line.setSpacing(theme.size("space-sm"))
        line.addWidget(label(t("section_questions", count=count), "small", wrap=False))
        practise = push_button(t("practise"), "small")
        practise.setObjectName("practise_section")
        practise.clicked.connect(partial(self.practice_requested.emit, self.file_id, section["id"]))
        line.addWidget(practise)
        line.addStretch()
        box.addLayout(line)

    def _fill_progress(self, box: QVBoxLayout, section) -> None:
        """Your progress on the section (Stage 9): its state, your study time and "Hard part", then
        the focus timer, "Mark as studied", "Hard" and "Add time"."""
        mine =self.progress.get(section["id"], SectionProgress())
        state = progress_store.state(section, mine, self.reading_page)
        reasons = progress_store.hard_reasons(section, mine)
        line = QFrame()
        line.setProperty("role", "pane_line")
        box.addSpacing(theme.size("space-sm"))
        box.addWidget(line)
        box.addSpacing(theme.size("space-sm"))
        tags = FlowLayout(spacing=theme.size("space-sm"))
        tags.addWidget(label(t("your_progress"), "strong", wrap=False))
        if state == "studied":
            # A round check mark; it pops once, right after your click (part D1).
            check = CheckMark(pop=section["id"] == self.just_studied)
            check.setObjectName("studied_check")
            tags.addWidget(check)
        if state:
            tags.addWidget(chip(t("state_" + state), "done" if state == "studied" else ""))
        if mine.seconds >= 60:
            spent = study_time(mine.seconds // 60)
            text = t("time_spent_of", time=spent, estimate=study_time(section["est_minutes"])) \
                if section["est_minutes"] else t("time_spent", time=spent)
        else:
            text = t("no_time_yet")
        tags.addWidget(label(text, "muted", wrap=False))
        if reasons:
            hard = chip(t("hard_tag"), "soon")
            hard.setObjectName("hard_tag")
            hard.setToolTip(t("hard_why", reasons=", ".join(reason_text(reason, section) for reason in reasons)))
            tags.addWidget(hard)
        box.addLayout(tags)

        control = self.progress_control
        buttons = FlowLayout(spacing=theme.size("space-sm"))
        timer = icon_button(t("focus_timer"), "clock")
        timer.setToolTip(timer_tip(control.timer.settings()))
        timer.clicked.connect(partial(control.start_timer, self.row, section))
        buttons.addWidget(timer)
        # "✓ Studied" has its own check mark: no icon then (the button showed two check marks).
        studied = push_button(t("studied_undo")) if mine.studied else icon_button(t("mark_studied"), "check")
        studied.setObjectName("mark_studied")
        if mine.studied:
            studied.setToolTip(t("studied_undo_tip"))
        studied.clicked.connect(partial(self._mark_studied, section["id"], not mine.studied))
        buttons.addWidget(studied)
        hard_button = push_button(t("hard_button"))
        hard_button.setObjectName("hard_button")
        hard_button.setCheckable(True)
        hard_button.setChecked(mine.marked_hard)
        hard_button.setToolTip(t("hard_tip"))
        hard_button.toggled.connect(partial(control.set_hard, section["id"]))
        buttons.addWidget(hard_button)
        add = icon_button(t("add_time"), "plus")
        menu = QMenu(add)
        for minutes in (15, 30, 60):
            menu.addAction(t("add_minutes", minutes=minutes), partial(control.add_time, section["id"], minutes))
        menu.addAction(t("add_other"), partial(control.add_time, section["id"], 0))
        add.setMenu(menu)
        buttons.addWidget(add)
        # J6: "Not for studying" / "For studying" (yours: the AI and the word rule never change it again).
        study = push_button(t("for_study_button") if not section["for_study"] else t("not_for_study_button"))
        study.setObjectName("for_study")
        study.setToolTip(t("not_for_study_tip"))
        study.clicked.connect(partial(control.set_for_study, section["id"], not section["for_study"]))
        buttons.addWidget(study)
        box.addLayout(buttons)
        if not section["for_study"]:
            box.addWidget(muted(t("not_for_study_note"), "small"))

    def part_studied(self, section_id: int) -> None:
        """O11 (the user's answer): a part was marked studied (here, or in the focus timer); when it was this
        lecture's last part to study, its goals' checklist opens by itself (no pop-up)."""
        studying = study_store.to_study(self.sections)
        if (not self.pack or not self.pack.goals or section_id not in {section["id"] for section in studying}
                or self.current_key == OVERVIEW):
            return
        progress = progress_store.section_progress(self.conn, [section["id"] for section in studying])
        if all(progress.get(section["id"], SectionProgress()).studied for section in studying):
            self.goals_hint = True
            self.chosen[self.file_id] = OVERVIEW
            self.list.choose(OVERVIEW)
            motion.cross_fade(self.detail_scroll, partial(self._show_item, OVERVIEW))

    def _mark_studied(self, section_id: int, studied: bool) -> None:
        """"Mark as studied", or its undo. Saving it builds the page again at once: while that
        happens, `just_studied` says which check mark pops (part D1)."""
        self.just_studied = section_id if studied else 0
        self.progress_control.mark_studied(section_id, studied)
        self.just_studied = 0

    def _fill_part_summaries(self, box: QVBoxLayout, section) -> None:
        """J8: the section's summaries (one per language made), under its explanation."""
        running = [key[2] for key in self.study.running if key[0] == "summary" and key[1] == section["id"]]
        if running:
            box.addWidget(muted(t("part_summary_preparing", provider=self.study.provider.label,
                                  language=t("language_" + running[0]))))
        for code, text in self.part_summaries.get(section["id"], {}).items():
            box.addSpacing(theme.size("space-sm"))
            box.addWidget(_strong(t("part_summary_heading", language=OWN_NAMES.get(code, code))))
            maker = made_by(self.summary_makers.get(section["id"], {}).get(code))
            if maker:   # R4e
                box.addWidget(muted(maker, "small"))
            block = label("")
            block.setObjectName(f"part_summary:{code}")
            block.setTextFormat(Qt.TextFormat.MarkdownText)
            block.setText(text)
            box.addWidget(block)

    def _fill_explanation(self, box: QVBoxLayout, section, explaining: bool) -> None:
        """The section's explanation, in the language you looked at last (buttons switch between
        the languages already made), or a short hint when there is none yet."""
        kept = self.explanations.get(section["id"], {})
        running = [key[2] for key in self.study.running if key[0] == "explain" and key[1] == section["id"]]
        if running:
            box.addWidget(muted(t("explanation_preparing", provider=self.study.provider.label,
                                  language=t("language_" + running[0]))))
        if not kept:
            if not running:
                box.addWidget(muted(t("explain_hint", provider=self.study.provider.label), "small"))
            return
        languages = [language for language in OWN_NAMES if language in kept]
        language = self.languages.get(section["id"], "")
        if language not in kept:
            language = i18n.LANGUAGE if i18n.LANGUAGE in kept else languages[0]

        header = QHBoxLayout()
        header.setSpacing(theme.size("space-sm"))
        header.addWidget(_strong(t("explanation_heading")))
        for code in languages:
            button = push_button(OWN_NAMES[code], "segment")
            button.setCheckable(True)
            button.setChecked(code == language)
            button.setAutoDefault(False)
            button.clicked.connect(partial(self._show_language, section["id"], code))
            header.addWidget(button)
        header.addStretch()
        again = icon_button(t("explain_again"), "refresh-cw")
        again.setEnabled(not explaining)
        again.clicked.connect(partial(self.study.explain_again, self.row, section, language))
        header.addWidget(again)
        box.addLayout(header)
        maker = made_by(self.explanation_makers.get(section["id"], {}).get(language))
        if maker:   # R4e: which AI made it
            box.addWidget(muted(maker, "small"))

        text = QLabel(right_to_left(kept[language]) if language == "ar" else kept[language])
        text.setObjectName("explanation")
        text.setTextFormat(Qt.TextFormat.MarkdownText)
        text.setWordWrap(True)
        text.setOpenExternalLinks(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)  # select, copy, links
        # Arabic is read right to left, even in the English interface ("Absolute": not mirrored).
        rtl = language == "ar"
        text.setLayoutDirection(Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight)
        text.setAlignment((Qt.AlignmentFlag.AlignRight if rtl else Qt.AlignmentFlag.AlignLeft)
                          | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignTop)
        box.addWidget(text)

    def _show_language(self, section_id: int, language: str) -> None:
        self.languages[section_id] = language
        self._show_item(self.current_key)

    # ----- reading -----

    def read(self) -> None:
        """The main button: a PDF opens in the reader (where you stopped), a web lecture opens
        the real website, any other file opens in its usual program."""
        row = self.row
        if row is None:
            return
        if row["rel_path"].lower().endswith(".pdf"):
            self.read_requested.emit(row["id"], study_store.reading_page(self.conn, row["id"]) or 1)
        elif row["url"]:
            open_address(row["url"])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.etudes / PurePosixPath(row["rel_path"]))))


def term_lines(term: study.Term) -> QVBoxLayout:
    """One glossary term: the French term in bold with its English meaning, and under it the
    Arabic meaning, on the right side like any Arabic text (also in the English interface)."""
    lines = QVBoxLayout()
    lines.setSpacing(0)
    # G4: a term has only the languages chosen for it (before G4: English and Arabic).
    meaning = f" — {html.escape(term.english)}" if term.english else ""
    first = label(f"<b>{html.escape(term.term_fr)}</b>{meaning}")
    first.setTextFormat(Qt.TextFormat.RichText)
    lines.addWidget(first)
    if term.french:
        lines.addWidget(muted(term.french, "small"))
    if term.arabic:
        arabic = QLabel(term.arabic)
        arabic.setWordWrap(True)
        arabic.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        # "Absolute": right, even in the Arabic interface where Qt would mirror it.
        arabic.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
        lines.addWidget(arabic)
    return lines


def right_to_left(markdown: str) -> str:
    """An Arabic explanation, made to read right to left everywhere: each paragraph, heading and
    list item starts with an invisible right-to-left mark. Without it, a line that starts with
    code or a French word (`ls -l`, **tube**) turned left to right, with its number on the wrong
    side. Code blocks, tables and lines (---) stay as they are."""
    result, in_code = [], False
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_code = not in_code
        elif (not in_code and stripped and not stripped.startswith("|")
              and not re.fullmatch(r"([-*_=])(\s*\1){2,}", stripped)):
            # After the marks that start a heading, a quote or a list item: "## ", "> ", "- ", "1. "
            start = re.match(r"\s*(?:#{1,6}\s+|>\s*|[-*+]\s+|\d+[.)]\s+)*", line).end()
            line = line[:start] + i18n.RIGHT_TO_LEFT_MARK + line[start:]
        result.append(line)
    return "\n".join(result)


PAGE_MARK = re.compile(r"\(p\.\s?(\d{1,4})\)")


def page_links(markdown: str) -> str:
    """Q3: "(p. 12)" in a summary becomes a link to that page of the PDF ("page:12")."""
    return PAGE_MARK.sub(lambda found: f"[(p. {found.group(1)})](page:{found.group(1)})", markdown)


def open_address(address: str) -> None:
    """Open a web address in your browser (search links, the course website)."""
    QDesktopServices.openUrl(QUrl(address))


def _list_icon(icon_name: str) -> QLabel:
    """A small icon before the text of a list item, as wide as the circle of a section: the
    texts of the list line up."""
    icon = QLabel()
    size = theme.size("check-size")
    icon.setFixedSize(size, size)
    icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
    mark = theme.size("icon-size-small")
    icon.setPixmap(theme.icon(icon_name).pixmap(QSize(mark, mark), icon.devicePixelRatioF()))
    icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return icon


def _strong(text: str) -> QLabel:
    return label(text, "strong")


def exercises_kind(row) -> str:
    """O14: a lecture gets exercises like the exam, a série its hint and solution; another document nothing."""
    return {"cours": exam_exercises.LECTURE, "serie": exam_exercises.SERIE}.get(row["document_type"] or "", "")


def request_kind(row) -> str:
    """O14: the study request that makes them (StudyController's key)."""
    return "exercises" if row["document_type"] == "cours" else "serie"
