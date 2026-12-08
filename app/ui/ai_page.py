"""
The AI page (G3; PLAN.md point 19): every use of the AI in one place, and nothing is sent before your click. As cards
since O9 (stage 7, with O6 and O7; the sketches docs/design/sketches/2026-11-22_ai_page_mix_a_b.html and
..._green_made_cards.html), in two parts (K10):
"Analysis and study products":
  - "Now" (K23): what runs, why it waits ("Try again now"), and what waits after it: the next 3, then "+N more" opens
    the whole queue in place;
  - 1, the files: the subjects as chips ("Programming · 12": files to analyze; ✓ all analyzed), the chosen subject's
    weeks as N1's cards, and that week's documents as cards with a tick: a file to analyze (its size, "failed · tick
    to try again"), or an analyzed lecture (green: ticked, it gets the products below); an analyzed file that is not
    a lecture: analysis only. O6: one line says what an analysis gives;
  - 2, the study products as cards, each with what it is (O6), for the lectures you ticked; green when made for all
    of them ("made for 1 of 2": only the missing ones are made); "All products" (O7);
  - the bar: what the button will do and its cost, "Analyze everything…", and the button that says it ("Analyze 8
    files"). Never the default button: Enter never sends anything.
"More AI tools": three cards (One lecture, Translate the titles, Scans); a click opens one's choices in place.
"""
import math
from datetime import date
from functools import partial

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget

from app import analysis_store, i18n, study, study_store
from app.i18n import t
from app.ui import study_control as study_questions
from app.ui.ask_analysis import ai_name, estimate_text, files_calls, use_lines
from app.ui.boards import CardGrid
from app.ui.date_rows import local_date
from app.ui.plan_widgets import dot_label
from app.ui.subject_page import study_time
from app.ui.text_dialog import format_number
from app.ui.theme import theme
from app.ui.two_panes import label, muted
from app.ui.week_cards import TickCard, WeekCard
from app.ui.widgets import (Card, ClickableFrame, FlowLayout, clear_layout, fill_page, hand, page_layout,
                            primary_button, push_button, question, scroll_body, small_button, subject_dot)

OFFERED = ("waiting", "skipped", "failed")   # what can be sent; only "waiting" comes ticked
QUEUE_SHOWN = 3                              # O9: the queue's first lines; "+N more" opens the others


class AiPage(QWidget):
    # K10, "Explain the part" / "Summary of the part": (file id, section id, language, "explain" or "summary")
    section_requested = Signal(int, int, str, str)

    def __init__(self, analysis_control, study_control=None, config: dict | None = None, save=None, parent=None):
        """`study_control`: makes G4's products; `config` / `save(path, value)`: the default languages."""
        super().__init__(parent)
        self.analysis = analysis_control
        self.study = study_control
        self.config = config if config is not None else {}
        self.save = save
        self.rows: dict[int, object] = {}        # the files that can be sent (OFFERED)
        self.lectures: dict[int, object] = {}    # the analyzed lectures (their products)
        self.unanalyzed: dict[str, list] = {}    # each subject's files that can be sent
        self.documents: dict[str, list] = {}     # each subject's documents (for its weeks)
        self.types: dict[int, str | None] = {}   # each document's kind, from its last analysis
        self._made: dict[tuple, frozenset] = {}  # C2b: (content, AI) -> the products made; forgotten at each refresh
        self.ticked: set[int] = set()            # O9: the cards ticked: files to analyze, lectures for products
        self.parts: set[str] = set()             # O9: the study products chosen
        self.later: set[int] = set()   # M1: left for later ("Send without these"): not ticked by itself again
        self.subject = ""                        # the subject chip chosen
        self.week: dict[str, str] = {}           # each subject's week chosen
        self.focus_subject = ""   # H1: the subject whose "Analyze…" opened the page
        self.asked_waiting: list = []   # K21: the asked files that are in the queue already
        self.queue_open = False   # O9: the whole queue shown ("+N more")
        self.tool_open = ""       # O9: the tool card opened in place
        page, layout, self.eyebrow, _heading, _actions = page_layout(t("ai_title"), t("page_help_ai_cards"))
        fill_page(self, page)
        body, _scroll = scroll_body(layout, theme.size("space-lg"))

        body.addWidget(part_title(t("ai_part_analysis")))   # K10: the first part
        self.week_line = muted("", "small")   # K26: this week's use (it left the sidebar)
        self.week_line.setObjectName("ai_week_line")
        body.addWidget(self.week_line)
        body.addWidget(self._queue_card())   # H3, K23: what runs now and what waits, at the top of its part
        body.addWidget(self._files_card())
        body.addWidget(self._products_card())
        body.addWidget(self._bar_card())
        # K10: the second part, the AI's other uses.
        body.addWidget(part_title(t("ai_part_tools")))
        body.addLayout(self._tools())
        self.analysis.changed.connect(self._analysis_changed)
        if self.study is not None:
            self.study.changed.connect(self._queue_changed)

    def _shown(self) -> bool:
        """O3: the queue is rebuilt only while this page is shown (the window refreshes it when it opens); alone, as
        in the tests: always."""
        stack = self.parentWidget()
        return not isinstance(stack, QStackedWidget) or stack.currentWidget() is self

    def _analysis_changed(self) -> None:
        if self._shown():
            self.refresh_status()
            self.refresh_queue()

    def _queue_changed(self) -> None:
        self._made.clear()   # a product may have been made
        if self._shown():
            self.refresh_queue()

    def made_parts(self, row) -> frozenset:
        """The products of this lecture that are made (its study pack, read once per refresh: C2b)."""
        key = (row["sha256"], self.analysis.provider.name)
        if key not in self._made:
            pack = study_store.pack_for(self.analysis.conn, row["sha256"], self.analysis.provider.name)
            self._made[key] = frozenset(part for part in study.PARTS if study.has(pack, part))
        return self._made[key]

    # ----- "Now" and the queue (H3, K23; O9: the first lines, then "+N more") -----

    def _queue_card(self) -> Card:
        self.queue_card = Card(shadow=False)
        self.queue_card.setObjectName("ai_queue")
        top = QHBoxLayout()
        top.addWidget(label(t("ai_queue_title"), "card_title"), stretch=1)
        # R12: everything waiting leaves the queue at once, after a question.
        self.stop_all_button = small_button(t("ai_stop_all"), "circle-stop")
        self.stop_all_button.setObjectName("ai_stop_all")
        self.stop_all_button.setToolTip(t("ai_stop_all_tip"))
        self.stop_all_button.clicked.connect(self.stop_all)
        top.addWidget(self.stop_all_button, alignment=Qt.AlignmentFlag.AlignTop)
        self.queue_card.layout().addLayout(top)
        self.queue_lines = QVBoxLayout()
        self.queue_lines.setSpacing(theme.size("space-xs"))
        self.queue_card.layout().addLayout(self.queue_lines)
        self.queue_card.hide()
        return self.queue_card

    def _queue_line(self, text: str, button_text: str, icon: str, name: str, action, note: str = "",
                    color: int | None = None) -> QWidget:
        holder = QWidget()
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        if color is not None:
            line.addWidget(dot_label(color), alignment=Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(label(text))
        if note:
            words.addWidget(muted(note, "small"))
        line.addLayout(words, stretch=1)
        button = small_button(button_text, icon)
        button.setObjectName(name)
        button.clicked.connect(action)
        line.addWidget(button, alignment=Qt.AlignmentFlag.AlignTop)
        return holder

    def refresh_queue(self, rows: list | None = None) -> None:
        """K23: why it waits (with "Try again now"), the call being sent now ("Stop": that call only), the study help
        being made; then what waits: the files (since when), the products and the ones waiting for an analysis, each
        with its subject's colour and "Remove". O9: of these, the first 3, and "+N more" for the others. K21: the
        file you asked for is in the queue already. `rows`: the files' rows refresh() read (C2b), else read now."""
        clear_layout(self.queue_lines)
        analysis = self.analysis
        rows = analysis.rows() if rows is None else rows
        conn, provider = analysis.conn, analysis.provider
        colors = {row["name"]: row["color"] or 0 for row in conn.execute("SELECT name, COALESCE(color, 0) AS color"
                                                                         " FROM subjects")}
        now: list[QWidget] = []
        for row in self.asked_waiting:
            now.append(muted(t("ai_already_queued", name=study_store.name_of(row), provider=provider.label)))
        if analysis.is_paused():
            now.append(self._queue_line(analysis.status_text(), t("ai_try_now"), "refresh-cw", "ai_queue_try",
                                        analysis.try_now))
        if analysis.running:
            names = list(analysis.running.values())
            now.append(self._queue_line(t("ai_now", names=", ".join(names)), t("ai_stop_this"), "circle-stop",
                                        "ai_stop_current", analysis.stop_current,
                                        t("ai_stop_together", count=len(names)) if len(names) > 1 else ""))
        if self.study is not None:
            for thread in self.study.running.values():
                extra = thread.request.extra
                if extra.get("name"):
                    now.append(muted(t("ai_making_now", name=extra["name"])))
        waiting: list = []   # built only when shown (O3: there may be dozens)
        for row in [row for row in rows if analysis.state(row) == "queued"]:
            waiting.append(partial(self._queued_file, row))
        if self.study is not None:
            for number, request in enumerate(self.study.product_queue):
                waiting.append(partial(self._queued_product, number, request))
        subjects = {row["id"]: row["subject"] for row in rows}
        for file_id, name, parts, analyzed in study_store.pending_list(conn):
            waiting.append(partial(self._pending_product, file_id, name, parts, analyzed,
                                   colors.get(subjects.get(file_id, ""), None)))
        for widget in now:
            self.queue_lines.addWidget(widget)
        shown = waiting if self.queue_open or len(waiting) <= QUEUE_SHOWN + 1 else waiting[:QUEUE_SHOWN]
        if waiting and now:
            self.queue_lines.addWidget(muted(t("ai_queue_after", count=len(waiting)), "small"))
        for make in shown:
            self.queue_lines.addWidget(make())
        if len(shown) < len(waiting) or (self.queue_open and len(waiting) > QUEUE_SHOWN + 1):
            more = small_button(t("ai_queue_less") if self.queue_open else
                                t("ai_queue_more", count=len(waiting) - len(shown)),
                                "" if self.queue_open else "chevron-down")
            more.setObjectName("ai_queue_more")
            more.clicked.connect(self._toggle_queue)
            self.queue_lines.addWidget(more, alignment=Qt.AlignmentFlag.AlignLeft)
        self.stop_all_button.setVisible(bool(waiting))
        self.queue_card.setVisible(bool(now or waiting))

    def _queued_file(self, row) -> QWidget:
        file = analysis_store.to_analyze(row)
        tokens = math.ceil(file.chars / self.analysis.provider.chars_per_token) if file.chars else 0
        again = row["analysis_note"] == analysis_store.AGAIN   # R8: its time is its analysis's, not the queue's
        since = ""
        if row["analysis_at"] and not again:
            moment = row["analysis_at"]
            since = t("ai_waiting_since", date=local_date(date_of(moment), "ddd d MMM"), time=moment[11:16])
        return self._queue_line(i18n.facts(t("ai_queue_again" if again else "ai_queue_analysis"),
                                           study_store.name_of(row), row["subject"],
                                           t("size_tokens", tokens=format_number(tokens))),
                                t("ai_remove"), "x", f"ai_unqueue:{row['id']}",
                                partial(self.analysis.unqueue, [row["id"]]), since, row["subject_color"])

    def _queued_product(self, number: int, request) -> QWidget:
        parts = ", ".join(t("ai_part_" + part) for part in request.extra.get("parts", []))
        return self._queue_line(i18n.facts(t("ai_queue_product"), request.extra.get("name", ""), parts),
                                t("ai_remove"), "x", f"ai_unqueue_product:{number}",
                                partial(self.study.unqueue_product, number))

    def _pending_product(self, file_id: int, name: str, parts: list, analyzed: bool, color) -> QWidget:
        # P9: a product of an analyzed lecture waits for the next days' calls; the others for their analysis.
        return self._queue_line(i18n.facts(t("ai_queue_product"), name, ", ".join(t("ai_part_" + part)
                                                                                   for part in parts)),
                                t("ai_remove"), "x", f"ai_unpending:{file_id}", partial(self._drop_pending, file_id),
                                t("ai_next_days") if analyzed else t("ai_after_analysis"), color)

    def _toggle_queue(self) -> None:
        self.queue_open = not self.queue_open
        self.refresh_queue()

    def _drop_pending(self, file_id: int) -> None:
        study_store.drop_pending(self.analysis.conn, file_id)
        self.refresh_queue()

    def stop_all(self) -> None:
        """R12: everything waiting leaves the queue at once, after a question (Cancel the default): the files wait
        again, the study products leave it (also the ones kept for the next days or waiting for their file's
        analysis); what is being made now finishes (the user's answers)."""
        files = [row["id"] for row in self.analysis.rows() if self.analysis.state(row) == "queued"]
        products = study_store.pending_count(self.analysis.conn) + (len(self.study.product_queue)
                                                                     if self.study is not None else 0)
        if not files and not products:
            return
        making = bool(self.analysis.running or (self.study is not None and self.study.running))
        details = i18n.lines(t("ai_stop_all_files", count=len(files)) if files else "",
                             t("ai_stop_all_products", count=products) if products else "",
                             t("ai_stop_all_now") if making else "")
        if not self.ask_stop_all(details):
            return
        if files:
            self.analysis.stop()   # as "Stop analysis": the call being sent now finishes
        if self.study is not None:
            self.study.unqueue_all()
        else:
            study_store.drop_all_pending(self.analysis.conn)
        self.refresh()

    def ask_stop_all(self, details: str) -> bool:
        """R12's question (the tests replace it): Enter and Esc never stop anything."""
        return question(self, t("ai_stop_all_title"), t("ai_stop_all_text"), details,
                        [("stop", t("ai_stop_all"), True), ("cancel", t("cancel"), False)], safe="cancel",
                        icon="circle-stop") == "stop"

    # ----- 1, the files (O9) -----

    def _files_card(self) -> Card:
        box = Card(shadow=False)   # many cards inside: no shadow (it slows down scrolling)
        box.setObjectName("ai_files")
        box.layout().addLayout(step_title(1, t("ai_files_title")))
        box.layout().addWidget(muted(t("ai_files_what")))   # O6
        self.subject_chips = FlowLayout(spacing=theme.size("space-sm"))
        box.layout().addLayout(self.subject_chips)
        self.weeks_row = FlowLayout(spacing=theme.size("space-sm"))
        box.layout().addLayout(self.weeks_row)
        self.week_facts = muted("", "small")
        self.week_facts.setObjectName("ai_week_facts")
        box.layout().addWidget(self.week_facts)
        self.cards = CardGrid(columns=2, spacing=theme.size("space-sm"), least=theme.size("document-card-width"))
        box.layout().addLayout(self.cards)
        self.empty = muted(t("ai_nothing_here"))
        box.layout().addWidget(self.empty)
        ticks = QHBoxLayout()
        self.tick_buttons = []   # O8: shown only while there are files to analyze
        for text, icon, state in ((t("select_all"), "check", Qt.CheckState.Checked),
                                  (t("select_none"), "x", Qt.CheckState.Unchecked)):
            button = small_button(text, icon)
            button.setObjectName("ai_all" if state == Qt.CheckState.Checked else "ai_none")
            button.setToolTip(t("ai_select_tip"))
            button.clicked.connect(partial(self.tick_all, state))
            ticks.addWidget(button)
            self.tick_buttons.append(button)
        ticks.addStretch()
        box.layout().addLayout(ticks)
        return box

    def refresh(self, ticked: list[int] | None = None) -> None:
        """The files that can be analyzed and the lectures. `ticked`: only these files come ticked (a file's
        "Analyze…", a download's "Choose…"); None: every waiting file."""
        # Every file that can be sent: also "not analyzed" and "failed" (H1).
        self._made.clear()
        self.analysis.waiting_rows()   # measures the new ones' text first
        every = self.analysis.rows()   # C2b: read once, for the cards, the queue and the tools
        rows = [row for row in every if self.analysis.state(row) in OFFERED]
        if analysis_store.measure(self.analysis.conn, self.analysis.etudes, rows):
            every = self.analysis.rows()
            rows = [row for row in every if self.analysis.state(row) in OFFERED]
        self.rows = {row["id"]: row for row in rows}
        # K21: asked files already in the queue (or being analyzed) are said so at the top; nothing else is ticked.
        asked = set(ticked or ())
        self.asked_waiting = [row for row in every if row["id"] in asked
                              and self.analysis.state(row) in ("queued", "running")]
        self._read_lectures()
        files = {file_id for file_id in self.rows if (file_id in ticked if ticked is not None else
                                                      self.analysis.state(self.rows[file_id]) == "waiting"
                                                      and file_id not in self.later)}
        self.ticked = files | {file_id for file_id in self.ticked if file_id in self.lectures}
        # Opened from one subject's "Analyze…": that subject, at the week of the first file asked.
        subjects = {self.rows[file_id]["subject"] for file_id in ticked or [] if file_id in self.rows}
        self.focus_subject = subjects.pop() if len(subjects) == 1 else ""
        if self.focus_subject:
            self.subject = self.focus_subject
            first = next(file_id for file_id in ticked if file_id in self.rows)
            self.week[self.subject] = self._group_of(self.subject, first)
        self._fill_files()
        self._fill_products()
        self._update()
        self.refresh_status()
        self.refresh_queue(every)
        self.refresh_tools(every)

    def _read_lectures(self) -> None:
        """Each active subject's documents, its analyzed lectures and its files that can be sent."""
        conn = self.analysis.conn
        names = [row["name"] for row in conn.execute("SELECT name FROM subjects WHERE active = 1 AND deleted_at IS NULL"
                                                     " ORDER BY name COLLATE NOCASE")]
        self.lectures, self.unanalyzed, self.documents, self.types = {}, {}, {}, {}
        for name in names:
            documents = study_store.documents(conn, name)
            known = set()
            for row in documents:
                self.types[row["id"]] = row["document_type"]
                if row["document_type"] == "cours" and row["section_count"]:
                    # A changed lecture waits for its analysis again but has its sections: listed as a lecture.
                    self.lectures[row["id"]] = row
                    known.add(row["id"])
            self.unanalyzed[name] = [row for row in self.rows.values() if row["subject"] == name
                                     and row["id"] not in known]
            if self.unanalyzed[name] or known:
                self.documents[name] = documents

    def _weeks(self, subject: str) -> list[tuple[str, str, list]]:
        """A subject's weeks by their folders, analyzed or not (key, title, its files), then its files in no week. As
        the files' tree did: a subject page's groups need the analysis (a file's kind) first."""
        folders: dict[str, list] = {}
        for row in self.documents.get(subject, []):
            folders.setdefault(study_store.unit_folder(row["rel_path"]), []).append(row)
        weeks = [(f"unit:{study_store.unit_label(folder)}", study_store.short_unit_label(study_store.unit_label(folder)),
                  folders[folder]) for folder in sorted(folders, key=study_store.natural_key) if folder]
        if "" in folders:
            weeks.append(("rest", t("ai_other_files"), folders[""]))
        return weeks

    def _group_of(self, subject: str, file_id: int) -> str:
        """The key of the week a file is in on its subject's row."""
        return next((key for key, _title, rows in self._weeks(subject) if any(row["id"] == file_id for row in rows)), "")

    def _fill_files(self) -> None:
        """The subjects' chips, the chosen subject's weeks, and the chosen week's documents."""
        clear_layout(self.subject_chips)
        clear_layout(self.weeks_row)
        clear_layout(self.cards)
        subjects = list(self.documents)
        if self.subject not in subjects:
            waiting = [name for name in subjects if self.unanalyzed.get(name)]
            self.subject = (waiting or subjects or [""])[0]
        colors = {row["name"]: row["color"] or 0 for row in self.analysis.conn.execute(
            "SELECT name, COALESCE(color, 0) AS color FROM subjects")}
        for name in subjects:
            count = len(self.unanalyzed.get(name, []))
            chip = push_button(i18n.facts(name, str(count)) if count else f"{name} ✓", "subject_chip")
            chip.setObjectName(f"ai_subject:{name}")
            chip.setCheckable(True)
            chip.setChecked(name == self.subject)
            chip.setIcon(subject_dot(colors.get(name, 0)))
            chip.setToolTip(t("ai_subject_waiting", count=count) if count else t("ai_subject_done"))
            chip.clicked.connect(partial(self.choose_subject, name))
            self.subject_chips.addWidget(chip)
        weeks = self._weeks(self.subject)
        keys = [key for key, _title, _rows in weeks]
        key = self.week.get(self.subject, "")
        if key not in keys:
            waiting = [key for key, _title, rows in weeks if any(row["id"] in self.rows for row in rows)]
            key = (waiting or keys or [""])[0]
        self.week[self.subject] = key
        color = colors.get(self.subject, 0)
        for week, title, files in weeks:
            waiting = sum(1 for row in files if row["id"] in self.rows)
            line = t("ai_week_waiting", count=waiting) if waiting else t("ai_week_done")
            card = WeekCard(week, title, line, round(100 * (len(files) - waiting) / len(files)), color,
                            t("ai_week_tip", count=len(files), waiting=waiting), compact=True)
            card.setObjectName(f"ai_week:{week}")
            card.set_chosen(week == key)
            card.clicked.connect(partial(self.choose_week, week))
            self.weeks_row.addWidget(card)
        rows = next((rows for week, _title, rows in weeks if week == key), [])
        minutes = sum(row["minutes"] or 0 for row in rows)
        self.week_facts.setText(i18n.facts(t("subject_files", count=len(rows)),
                                           study_time(minutes) if minutes else ""))
        self.week_facts.setVisible(bool(rows))
        for row in rows:
            self.cards.add(self._document(row, color))
        self.empty.setVisible(not subjects)
        for button in self.tick_buttons:
            button.setVisible(bool(self.rows))

    def _document(self, row, color: int) -> TickCard:
        """A document as a card: to analyze (its size, its note), an analyzed lecture (green: products), or only
        analyzed (not a lecture, or in the queue): nothing to tick."""
        file_id = row["id"]
        state = self.analysis.state(row)
        name = study_store.name_of(row)
        lines, done, tickable = [], False, True
        if file_id in self.rows:
            file = analysis_store.to_analyze(row)
            tokens = math.ceil(file.chars / self.analysis.provider.chars_per_token) if file.chars else 0
            notes = [t("ai_card_" + state)] if state in ("skipped", "failed") else [t("ai_card_waiting")]
            parts = study_store._inside(row["rel_path"])
            if len(parts) == 2 and parts[1].lower() in ("index.html", "index.htm"):
                notes.append(t("ai_week_note"))   # a week's own page can hold the exam dates
            if row["document_type"] and row["document_type"] != "cours":
                notes.append(t("ai_analysis_only"))
            lines.append(i18n.facts(t("size_tokens", tokens=format_number(tokens)) if tokens else "", *notes))
        elif file_id in self.lectures:
            done = True
            made = [t("ai_part_" + part) for part in study.PARTS if part in self.made_parts(row)]
            lines.append(i18n.facts(t("document_meta", sections=row["section_count"],
                                      time=study_time(row["minutes"] or 0), difficulty=int(row["difficulty"] or 0)),
                                    t("ai_card_analyzed")))
            if made:
                lines.append(t("ai_card_made", parts=", ".join(made)))
        else:
            done, tickable = state == "done", False
            words = {"done": "ai_card_no_parts" if row["document_type"] == "cours" else "ai_analysis_only_done",
                     "queued": "ai_card_queued", "running": "ai_card_running", "needs_images": "ai_card_scan",
                     "no_text": "ai_card_no_text"}
            lines.append(t(words.get(state, "ai_card_other")))
        card = TickCard(name, lines, row["document_type"] or "", color, ticked=file_id in self.ticked, done=done,
                        tickable=tickable)
        card.setObjectName(f"ai_file:{file_id}")
        card.setToolTip(t("tooltip_real_file", path=row["rel_path"]))
        card.toggled.connect(partial(self._tick, file_id))
        return card

    def choose_subject(self, name: str) -> None:
        self.subject = name
        self._fill_files()

    def choose_week(self, key: str) -> None:
        self.week[self.subject] = key
        self._fill_files()

    def _tick(self, file_id: int, ticked: bool) -> None:
        if ticked:
            self.ticked.add(file_id)
            self.later.discard(file_id)
        else:
            self.ticked.discard(file_id)
        self._fill_products()
        self._update()

    def ticked_ids(self) -> list[int]:
        """The files ticked for their analysis."""
        return sorted(file_id for file_id in self.ticked if file_id in self.rows)

    def untick(self, file_ids: set[int]) -> None:
        """M1: these stay for later (until you tick them again)."""
        self.later |= file_ids
        self.ticked -= file_ids
        self._fill_files()
        self._fill_products()
        self._update()

    def tick_all(self, state: Qt.CheckState) -> None:
        """"Select all" / "Select none": every file that can be analyzed (the lectures ticked for products stay)."""
        if state == Qt.CheckState.Checked:
            self.later.clear()
            self.ticked |= set(self.rows)
        else:
            self.ticked -= set(self.rows)
        self._fill_files()
        self._fill_products()
        self._update()

    # ----- 2, the study products (O9 with O6 and O7) -----

    def _products_card(self) -> Card:
        products = Card(shadow=False)
        products.setObjectName("ai_products")
        top = QHBoxLayout()
        top.addLayout(step_title(2, t("ai_products_title")), stretch=1)
        # O7: every product a subject's lectures lack, in one click (asks first, with its cost).
        self.all_button = small_button(t("ai_all_products"), "sparkles")
        self.all_button.setObjectName("ai_all_products")
        self.all_button.setToolTip(t("ai_all_products_tip"))
        self.all_button.clicked.connect(self.all_products)
        top.addWidget(self.all_button, alignment=Qt.AlignmentFlag.AlignTop)
        products.layout().addLayout(top)
        products.layout().addWidget(muted(t("ai_products_what")))   # O6
        self.product_cards = CardGrid(columns=3, spacing=theme.size("space-sm"),
                                      least=theme.size("product-card-width"))
        products.layout().addLayout(self.product_cards)
        self.products_line = muted("", "small")
        self.products_line.setObjectName("ai_products_line")
        products.layout().addWidget(self.products_line)
        languages = FlowLayout(spacing=theme.size("space-sm"))
        languages.addWidget(QLabel(t("ai_languages")))
        default = (self.config.get("ai") or {}).get("languages") or ["en"]
        self.language_boxes = {}
        for code in study.LANGUAGE_FIELDS:
            box = hand(QCheckBox(t("language_" + code)))
            box.setObjectName(f"ai_language:{code}")
            box.setChecked(code in default)
            box.toggled.connect(self._update)
            self.language_boxes[code] = box
            languages.addWidget(box)
        make_default = small_button(t("ai_languages_default"), "check")
        make_default.setObjectName("ai_languages_default")
        make_default.clicked.connect(self.save_languages)
        languages.addWidget(make_default)
        products.layout().addLayout(languages)
        products.layout().addWidget(muted(t("ai_languages_note"), "small"))
        return products

    def chosen_languages(self) -> list[str]:
        return [code for code, box in self.language_boxes.items() if box.isChecked()] or ["en"]

    def save_languages(self) -> None:
        if self.save is not None:
            self.save(("ai", "languages"), self.chosen_languages())

    def ticked_lectures(self) -> list:
        """The analyzed lectures ticked (their products)."""
        return [self.lectures[file_id] for file_id in sorted(self.ticked) if file_id in self.lectures]

    def _maybe_lectures(self) -> list[int]:
        """The ticked files not analyzed yet that may be lectures (P10: only lectures get products): never analyzed,
        or a lecture before it changed."""
        return [file_id for file_id in self.ticked_ids() if file_id not in self.lectures
                and self.types.get(file_id) in (None, "", "cours")]

    def _fill_products(self) -> None:
        """A card per product: what it is (O6) and, for the lectures ticked, whether it is made: green when made for
        all of them, "made for 1 of 2" when for some (only the missing ones are made)."""
        clear_layout(self.product_cards)
        lectures = self.ticked_lectures()
        count = len(lectures) + len(self._maybe_lectures())
        for part in study.PARTS:
            made = sum(1 for row in lectures if part in self.made_parts(row))
            if not count:
                state = t("ai_product_none")
            elif made and made == count:
                state = t("ai_product_made_all", count=count)
            elif made:
                state = t("ai_product_made_some", made=made, count=count)
            else:
                state = t("ai_product_for", count=count)
            card = TickCard(t("ai_part_" + part), [t("ai_what_" + part), state], ticked=part in self.parts,
                            done=bool(count) and made == count)
            card.setObjectName(f"ai_product:{part}")
            card.toggled.connect(partial(self._choose_part, part))
            self.product_cards.add(card)
        self.products_line.setText(t("ai_products_pick") if self.parts and not count else "")
        self.products_line.setVisible(bool(self.parts) and not count)
        self.all_button.setVisible(any(not self.made_parts(row).issuperset(study.PARTS)
                                       for row in self.lectures.values()))

    def _choose_part(self, part: str, chosen: bool) -> None:
        if chosen:
            self.parts.add(part)
        else:
            self.parts.discard(part)
        self.products_line.setVisible(bool(self.parts) and not (self.ticked_lectures() or self._maybe_lectures()))
        self.products_line.setText(t("ai_products_pick"))
        self._update()

    def ticked_products(self) -> list[tuple]:
        """(analyzed lecture row, its parts) for the lectures ticked and the products chosen."""
        parts = [part for part in study.PARTS if part in self.parts]
        return [(row, parts) for row in self.ticked_lectures()] if parts else []

    def pending_products(self) -> list[tuple]:
        """(file id, parts) for the ticked files not analyzed yet: made right after their analysis."""
        parts = [part for part in study.PARTS if part in self.parts]
        return [(file_id, parts) for file_id in self._maybe_lectures()] if parts else []

    def products_ai(self):
        """R4 (L3): the AI that makes the study products (the study help's)."""
        return self.analysis.provider_for("study")

    def _products_estimate(self, items: list[tuple]) -> int:
        languages = len(self.chosen_languages())
        provider = self.products_ai()
        max_chars = provider.max_chars_per_call
        return sum(provider.estimate((row["text_chars"] or 0) + 2000 * study.pack_calls(row["text_chars"] or 0,
                                                                                        max_chars),
                                     study.pack_answer_tokens(row["section_count"], parts, languages)
                                     + 500 * (study.pack_calls(row["text_chars"] or 0, max_chars) - 1),
                                     "study").tokens   # Q2: with the study help's thinking
                   for row, parts in items)

    def _products_cost(self, items: list[tuple]) -> str:
        """The products' estimate, with the study help's model and effort (R3)."""
        return t("ai_products_cost", count=len(items), tokens=format_number(self._products_estimate(items)),
                 calls=self._products_calls(items), provider=ai_name(self.products_ai(), "study"))

    def _products_calls(self, items: list[tuple]) -> int:
        """Q1: a long lecture's products take several calls (one per piece)."""
        max_chars = self.products_ai().max_chars_per_call
        return sum(study.pack_calls(row["text_chars"] or 0, max_chars) for row, _parts in items)

    def all_products(self) -> None:
        """O7: every product the lectures of the chosen subject (or of every subject) lack, without sending a file
        (I4: what exists is skipped). It asks first, with the cost; then the usual limit question."""
        if self.study is None:
            return
        mine = [row for row in self.lectures.values() if row["subject"] == self.subject]
        every = list(self.lectures.values())
        lean_mine = self.without_made([(row, list(study.PARTS)) for row in mine])
        lean_every = self.without_made([(row, list(study.PARTS)) for row in every])
        if not lean_every:
            return
        buttons = [("all", t("ai_all_products_every", count=len(lean_every)), not lean_mine)]
        if lean_mine:
            buttons.insert(0, ("subject", t("ai_all_products_subject", subject=self.subject, count=len(lean_mine)),
                               True))
        details = i18n.lines(*[t("ai_all_products_cost", subject=name, count=len(items),
                                 tokens=format_number(self._products_estimate(items)),
                                 calls=self._products_calls(items))
                               for name, items in ((self.subject, lean_mine), (t("ai_every_subject"), lean_every))
                               if items])
        answer = question(self, t("ai_all_products_title"), t("ai_all_products_text"), details,
                          buttons + [("cancel", t("cancel"), False)], safe="cancel", icon="sparkles")
        items = {"subject": lean_mine, "all": lean_every}.get(answer)
        if not items:
            return
        limit = self.analysis.ask_limit(self._products_calls(items), self.products_ai().name)
        if limit is not None:
            self.study.make_products(items, self.chosen_languages(), over_limit=limit == "continue")
        self.refresh()

    # ----- the bar: what the button does, its cost, the button -----

    def _bar_card(self) -> Card:
        cost = Card(shadow=False)
        cost.setObjectName("ai_bar")
        self.estimate = label("")
        self.estimate.setObjectName("ai_estimate")
        self.today = muted("")
        self.status = muted("")
        self.stop_button = small_button(t("stop_analysis"), "circle-stop")
        self.stop_button.clicked.connect(self.analysis.stop)
        # Not the default button: Enter never sends anything to the AI. O9: its words say what it does.
        self.start_button = primary_button(t("ai_start"), default=False, icon_name="sparkles")
        self.start_button.setObjectName("ai_start")
        self.start_button.setAutoDefault(False)
        self.start_button.clicked.connect(self.start)
        # H1: everything at once, after a strong warning (choosing by hand is better).
        self.everything_button = small_button(t("ai_everything"), "triangle-alert")
        self.everything_button.setObjectName("ai_everything")
        self.everything_button.clicked.connect(self.analyze_everything)
        for widget in (self.estimate, self.today, self.status):
            cost.layout().addWidget(widget)
        buttons = FlowLayout(spacing=theme.size("space-sm"), one_line=True)   # O24
        for widget in (self.stop_button, self.everything_button, self.start_button):
            buttons.addWidget(widget)
        row = QHBoxLayout()
        row.addStretch()
        row.addLayout(buttons)
        cost.layout().addLayout(row)
        return cost

    def _update(self, *_changed) -> None:
        """The bar: what the button will send and its cost, against today's calls; the button's words."""
        files = [analysis_store.to_analyze(self.rows[file_id]) for file_id in self.ticked_ids()]
        lines = [estimate_text(files, self.analysis.provider)] if files else []
        items = self.ticked_products()
        pending = self.pending_products()
        if items:
            lines.append(self._products_cost(items))
        if pending:
            lines.append(t("ai_products_after_lectures", count=len(pending)))   # P10: only the lectures get them
        # R3: a very high or max effort says that it is slower and costs more (once, for both groups); R4f (L6): more
        # calls than a big service's, a free amount's note.
        heavy = (use_lines(self.analysis.provider, "analysis", *files_calls(files, self.analysis.provider))
                 if files else []) + (use_lines(self.products_ai(), "study") if items or pending else [])
        lines += [line for line in dict.fromkeys(heavy) if line]
        self.estimate.setText("\n".join(lines) or t("choose_nothing"))
        products = sum(len(parts) for _row, parts in items) + sum(len(parts) for _id, parts in pending)
        if files and products:
            words = t("ai_start_both", files=len(files), products=products)
        elif files:
            words = t("ai_start_files", count=len(files))
        elif products:
            words = t("ai_start_products", count=products)
        else:
            words = t("ai_start")
        self.start_button.setText(words)
        self.start_button.setEnabled(bool(files or items or pending))

    def refresh_status(self) -> None:
        provider, today = self.analysis.provider, date.today()
        self.week_line.setText(t("ai_week_line", provider=provider.label, limit=7 * self.analysis.max_calls_of(),
                                 calls=analysis_store.calls_this_week(self.analysis.conn, today, provider.name),
                                 files=analysis_store.files_analyzed_this_week(self.analysis.conn, today,
                                                                               provider.name)))
        today_line = t("ask_today", used=self.analysis.calls_used(), limit=self.analysis.max_calls_of())
        other = self.products_ai()
        if other.name != provider.name:   # R4: the products' AI has its own calls a day
            today_line = i18n.lines(today_line, t("ask_today_ai", ai=other.label, used=self.analysis.calls_used(
                other.name), limit=self.analysis.max_calls_of(other.name)))
        self.today.setText(today_line)
        names = dict.fromkeys(self.analysis.provider_for(group).label for group in ("analysis", "study", "exam"))
        self.eyebrow.set_full_text(i18n.facts(*names))
        self.status.setText(self.analysis.status_text())
        # Idle, the status only says the calls of today again: shown while it runs or waits. Paused, the queue at the
        # top says why, with "Try again now" (K23): not twice.
        busy = self.analysis.is_busy()
        self.status.setVisible((busy or self.analysis.limit_reached) and not self.analysis.is_paused())
        self.stop_button.setVisible(busy)
        self.everything_button.setVisible(self._anything_left())   # O8

    def start(self, asked: bool = False) -> None:
        """Send the ticked files (a second yes for several), then the products of the ticked lectures (G4: one more
        yes, one call per lecture). P9: one question when all of it needs more calls than are left today: the files
        (a long one: all its parts), the products, and the products made after their file's analysis. `asked`:
        "Analyze everything" asked already."""
        rows = [self.rows[file_id] for file_id in self.ticked_ids()]
        items = self.ticked_products()
        pending = self.pending_products()
        if rows and not asked:
            rows = self.analysis.confirmed(rows)
            left = set(self.analysis.left_out)
            self.untick(left)   # M1: "Send without these": they stay for later
            pending = [(file_id, parts) for file_id, parts in pending if file_id not in left]
        if (items or pending) and self.study is not None:
            # I4: products made already are skipped after "Analyze everything", and asked about otherwise.
            answer = "skip" if asked else self.ask_products(items, pending)
            if answer == "skip":
                items = self.without_made(items)
            if answer == "cancel":
                items, pending = [], []
        else:
            items, pending = [], []
        files_limit = products_limit = None
        if rows or items or pending:
            products_ai = self.products_ai().name
            if products_ai == self.analysis.provider.name:
                files_limit = products_limit = self.analysis.ask_limit(
                    self.analysis.calls_for(rows) + self._products_calls(items) + len(pending))
            else:
                # R4: two AIs, each with its own calls a day: a question for each one that has too few left.
                files_limit = self.analysis.ask_limit(self.analysis.calls_for(rows)) if rows else "within"
                if files_limit is not None:
                    products_limit = (self.analysis.ask_limit(self._products_calls(items) + len(pending), products_ai)
                                      if items or pending else "within")
                    files_limit = files_limit if products_limit is not None else None
        if files_limit is not None and products_limit is not None:
            if rows:
                self.analysis.queue(rows, files_limit == "continue")
            over = products_limit == "continue"
            for file_id, parts in pending:
                study_store.add_pending(self.analysis.conn, file_id, parts, self.chosen_languages())
                if over:
                    self.study.over_limit_files.add(file_id)
            if items:
                self.study.make_products(items, self.chosen_languages(), over_limit=over)
            # Sent: the products chosen and the lectures ticked for them start again from nothing.
            self.parts = set()
            self.ticked -= set(self.lectures)
        self.refresh()

    def ask_products(self, items: list[tuple], pending: list[tuple]) -> str:
        """The question before the products (G4): "again" (make all), "skip" or "cancel". I4: when some of them
        exist already, it says which, with "Skip what exists" (the main answer, cheaper) and "Make it again".
        Enter and Esc never send anything."""
        made = self.made_already(items)
        if not made:
            yes = study_questions.ask_first(
                self, t("ai_products_confirm_title"), t("ai_products_confirm", count=len(items) + len(pending)),
                i18n.lines(self._products_cost(items), *use_lines(self.products_ai(), "study")),
                t("ai_start"), t("cancel"))
            return "again" if yes else "cancel"
        lean = self.without_made(items)
        listed = ", ".join(t("ai_made_part", part=t("ai_part_" + part), count=count) for part, count in made.items())
        details = i18n.lines(
            t("ai_made_list", parts=listed),
            t("ai_skip_cost", count=len(lean), tokens=format_number(self._products_estimate(lean))),
            t("ai_again_cost", count=len(items), tokens=format_number(self._products_estimate(items))))
        return question(self, t("ai_products_confirm_title"), t("ai_made_text"), details,
                        [("skip", t("ai_skip_made"), True), ("again", t("ai_make_again"), False),
                         ("cancel", t("cancel"), False)], safe="cancel", icon="sparkles")

    def made_already(self, items: list[tuple]) -> dict[str, int]:
        """I4: for each chosen product, how many of the chosen lectures have it already."""
        found: dict[str, int] = {}
        for row, parts in items:
            for part in parts:
                if part in self.made_parts(row):
                    found[part] = found.get(part, 0) + 1
        return found

    def _anything_left(self) -> bool:
        """O8: "Analyze everything…" only when there is something to do: a file, or a product not made yet."""
        if self.rows:
            return True
        return any(not self.made_parts(row).issuperset(study.PARTS) for row in self.lectures.values())

    def without_made(self, items: list[tuple]) -> list[tuple]:
        """I4, "Skip what exists": each lecture keeps only the chosen products it does not have yet."""
        lean = []
        for row, parts in items:
            left = [part for part in parts if part not in self.made_parts(row)]
            if left:
                lean.append((row, left))
        return lean

    def analyze_everything(self) -> None:
        """Every file and every product of every analyzed lecture, after a warning that says how much it costs
        and that choosing by hand is better. Cancel is the safe answer."""
        before = (set(self.ticked), set(self.parts))
        self.ticked = set(self.rows) | set(self.lectures)
        self.later.clear()
        self.parts = set(study.PARTS)
        files = [analysis_store.to_analyze(self.rows[file_id]) for file_id in self.ticked_ids()]
        items = self.without_made(self.ticked_products())   # I4: what exists already is skipped
        details = "\n".join(([estimate_text(files, self.analysis.provider)] if files else []) + (
            [self._products_cost(items), t("ai_everything_skips")] if items else []))
        if question(self, t("ai_everything_title"), t("ai_everything_text"), details,
                    [("everything", t("ai_everything_yes"), True), ("cancel", t("cancel"), False)],
                    icon="triangle-alert") == "everything":
            self.start(asked=True)
        else:
            self.ticked, self.parts = before
            self.refresh()

    # ----- K10: more AI tools, as three cards (O9) -----

    def _tools(self) -> CardGrid:
        """One lecture, Translate the titles, Scans: three cards in a row; a click on one's title opens its choices
        in place (across the row), another click closes them."""
        self.tools = CardGrid(columns=3, spacing=theme.size("space-sm"), least=theme.size("product-card-width"))
        self.tool_cards: dict[str, Card] = {}
        self.tool_bodies: dict[str, QWidget] = {}
        for key, title, hint, body in (("lecture", t("ai_tool_lecture_title"), t("ai_tool_lecture_hint"),
                                        self._lecture_tool()),
                                       ("titles", t("ai_tool_titles_title"), t("ai_tool_titles_hint"),
                                        self._titles_tool()),
                                       ("scans", t("ai_tool_scans_title"), t("ai_tool_scans_hint"),
                                        self._scans_tool())):
            box = Card(shadow=False)
            box.setObjectName(f"ai_tool_{key}")
            head = ClickableFrame()
            head.setObjectName(f"ai_tool_open:{key}")
            head.setCursor(Qt.CursorShape.PointingHandCursor)
            column = QVBoxLayout(head)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(theme.size("space-xs"))
            top = QHBoxLayout()
            top.addWidget(label(title, "card_title"), stretch=1)
            arrow = QLabel()
            arrow.setObjectName("tool_arrow")
            top.addWidget(arrow, alignment=Qt.AlignmentFlag.AlignTop)
            column.addLayout(top)
            column.addWidget(muted(hint, "small"))
            head.clicked.connect(partial(self.open_tool, key))
            box.layout().addWidget(head)
            body.hide()
            box.layout().addWidget(body)
            box.layout().addStretch()
            self.tools.add(box)
            self.tool_cards[key], self.tool_bodies[key] = box, body
        self._show_tools()
        return self.tools

    def open_tool(self, key: str) -> None:
        """A tool's card opens in place, across the row (the one open before closes); a second click closes it."""
        self.tool_open = "" if self.tool_open == key else key
        self._show_tools()

    def _show_tools(self) -> None:
        for key, box in self.tool_cards.items():
            opened = key == self.tool_open
            self.tool_bodies[key].setVisible(opened)
            self.tools.set_value(box, 3 if opened else 1)
            arrow = box.findChild(QLabel, "tool_arrow")
            arrow.setText("▾" if opened else ("◂" if i18n.is_rtl() else "▸"))

    def _lecture_tool(self) -> QWidget:
        """A lecture's AI tools (the lecture page has them too, where you read): explain or summarize one part, a
        new test, the lecture's summary. Each asks first, with its cost."""
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, theme.size("space-sm"), 0, 0)
        pick = FlowLayout(spacing=theme.size("space-md"), one_line=True)   # O24
        self.tool_subject, self.tool_lecture, self.tool_part, self.tool_language = (
            hand(QComboBox()), hand(QComboBox()), hand(QComboBox()), hand(QComboBox()))
        for widget, name, words in ((self.tool_subject, "ai_tool_subject", t("ai_subject")),
                                    (self.tool_lecture, "ai_tool_lecture_box", t("ai_col_lecture")),
                                    (self.tool_part, "ai_tool_part", t("ai_tool_part")),
                                    (self.tool_language, "ai_tool_language", t("ai_tool_language"))):
            widget.setObjectName(name)
            pick.addWidget(named_field(words, widget))
        for code in study.LANGUAGE_FIELDS:
            self.tool_language.addItem(t("language_" + code), code)
        self.tool_subject.currentIndexChanged.connect(self._fill_tool_lectures)
        self.tool_lecture.currentIndexChanged.connect(self._fill_tool_parts)
        column.addLayout(pick)
        buttons = FlowLayout(spacing=theme.size("space-sm"))
        for name, words, action in (("ai_tool_explain", t("ai_tool_explain"), partial(self._part_tool, "explain")),
                                    ("ai_tool_part_summary", t("ai_tool_part_summary"),
                                     partial(self._part_tool, "summary")),
                                    ("ai_tool_new_test", t("ai_tool_new_test"), partial(self._lecture_part, "questions")),
                                    ("ai_tool_summary", t("ai_tool_summary"), partial(self._lecture_part, "summary"))):
            button = small_button(words, "sparkles")
            button.setObjectName(name)
            button.clicked.connect(action)
            buttons.addWidget(button)
        column.addLayout(buttons)
        return body

    def _titles_tool(self) -> QWidget:
        """Translating the titles you have into another language (from Settings, K10)."""
        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, theme.size("space-sm"), 0, 0)
        self.titles_language = hand(QComboBox())
        self.titles_language.setObjectName("ai_titles_language")
        for code in ("en", "ar"):
            self.titles_language.addItem(t("language_" + code), code)
        chosen = self.config.get("translation_language", "en")
        self.titles_language.setCurrentIndex(max(0, self.titles_language.findData(chosen)))
        translate = small_button(t("settings_translate"), "sparkles")
        translate.setObjectName("translate_titles")
        translate.setToolTip(t("settings_translate_tip"))
        translate.clicked.connect(self._translate_titles)
        row.addWidget(self.titles_language)
        row.addWidget(translate)
        row.addStretch()
        return body

    def _scans_tool(self) -> QWidget:
        """The scans Windows could not read: the AI can read their page images (one call each, asks first)."""
        body = QWidget()
        self.scan_lines = QVBoxLayout(body)
        self.scan_lines.setContentsMargins(0, theme.size("space-sm"), 0, 0)
        self.scan_lines.setSpacing(theme.size("space-xs"))
        return body

    def refresh_tools(self, rows: list | None = None) -> None:
        """The tools' lists: the subjects with analyzed lectures, the scans to read (`rows`: as refresh_queue())."""
        chosen = self.tool_subject.currentText()
        subjects = sorted({row["subject"] for row in self.lectures.values()}, key=str.lower)
        self.tool_subject.blockSignals(True)
        self.tool_subject.clear()
        self.tool_subject.addItems(subjects)
        self.tool_subject.setCurrentIndex(max(0, self.tool_subject.findText(chosen)))
        self.tool_subject.blockSignals(False)
        self._fill_tool_lectures()
        languages = self.chosen_languages()
        self.tool_language.setCurrentIndex(max(0, self.tool_language.findData(languages[0])))
        clear_layout(self.scan_lines)
        scans = [row for row in (self.analysis.rows() if rows is None else rows)
                 if self.analysis.state(row) == "needs_images"]
        for row in scans:
            line = QHBoxLayout()
            line.addWidget(dot_label(row["subject_color"]))
            line.addWidget(label(i18n.facts(study_store.name_of(row), row["subject"])), stretch=1)
            read = small_button(t("ai_tool_scans_button"), "eye")
            read.setObjectName(f"ai_tool_scan:{row['id']}")
            read.clicked.connect(partial(self.analysis.ask_images, row))
            line.addWidget(read)
            self.scan_lines.addLayout(line)
        if not scans:
            self.scan_lines.addWidget(muted(t("ai_tool_scans_none"), "small"))

    def _fill_tool_lectures(self, *_changed) -> None:
        chosen = self.tool_lecture.currentData()
        self.tool_lecture.blockSignals(True)
        self.tool_lecture.clear()
        for row in self._lectures_of(self.tool_subject.currentText()):
            self.tool_lecture.addItem(study_store.name_of(row), row["id"])
        self.tool_lecture.setCurrentIndex(max(0, self.tool_lecture.findData(chosen)))
        self.tool_lecture.blockSignals(False)
        self._fill_tool_parts()

    def _lectures_of(self, subject: str) -> list:
        return [row for row in self.lectures.values() if row["subject"] == subject]

    def _fill_tool_parts(self, *_changed) -> None:
        self.tool_part.clear()
        row = self.lectures.get(self.tool_lecture.currentData())
        if row is not None:
            for section in study_store.sections_of(self.analysis.conn, row["id"]):
                self.tool_part.addItem(section["title_fr"], section["id"])

    def _part_tool(self, what: str) -> None:
        """"Explain the part" / "Summary of the part": the lecture page at that part, then the usual question."""
        row, section_id = self.lectures.get(self.tool_lecture.currentData()), self.tool_part.currentData()
        if row is not None and section_id is not None:
            self.section_requested.emit(row["id"], section_id, self.tool_language.currentData(), what)

    def _lecture_part(self, part: str) -> None:
        """"New test" (questions that join the old ones, I5) or the lecture's summary: the usual question first."""
        row = self.lectures.get(self.tool_lecture.currentData())
        if row is not None and self.study is not None:
            self.study.make_again(row, part)

    def _translate_titles(self) -> None:
        if self.study is not None:
            self.study.translate_titles(self.titles_language.currentData())


def part_title(text: str) -> QLabel:
    """K10: the title of one of the page's two parts."""
    return label(text, "part_title")


def step_title(number: int, text: str) -> QHBoxLayout:
    """K10: a step's round number and its title ("1  Files to analyze")."""
    row = QHBoxLayout()
    row.setSpacing(theme.size("space-sm"))
    badge = QLabel(str(number))
    badge.setProperty("role", "step_number")
    badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    row.addWidget(badge)
    row.addWidget(label(text, "card_title"), stretch=1)
    return row


def date_of(moment: str):
    """The day of a stamp like 2026-11-18T15:05:12."""
    return date.fromisoformat(moment[:10])


def named_field(words: str, field: QWidget) -> QWidget:
    """O24: a list with its name before it, kept together when its row goes on to the next line."""
    pair = QWidget()
    row = QHBoxLayout(pair)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(theme.size("space-sm"))
    row.addWidget(QLabel(words))
    row.addWidget(field)
    return pair


