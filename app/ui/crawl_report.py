"""
After a website download: what was found, the problems, the files on other sites (each with
its own Download button), and the AI offer: Analyze all / Choose pages / Later.
H6: each subject in its colour (a header like its page's), the counts as coloured tags, and the
problems in a warning box. O18: the problems grouped by kind, each kind said in plain words with
what to do; the addresses under "Show the addresses"; "Download it anyway" for what was too big.
"""
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.i18n import t
from app.ui.background import Job
from app.ui.site_download import download_job
from app.ui.theme import theme
from app.ui.two_panes import Hero, chip, label, muted
from app.ui.widgets import (Card, close_row, dialog_header, integrate_title_bar, primary_button, push_button,
                            small_button, subject_dot)
from app.web import crawler, sites

# O18: the kinds of problems, in the order the report shows them; another kind is shown with "error".
TROUBLE_KINDS = ("not_found", "no_answer", "too_big", "in_use", "not_document", "login", "no_access", "robots",
                 "no_text", "outside", "error")
# How many addresses of one kind are listed under "Show the addresses" (the others are counted).
MAX_ADDRESSES_SHOWN = 30
# The new lines of a site's frame that are shown, and how long each may be.
MAX_FRAME_LINES_SHOWN = 6
MAX_FRAME_LINE_LENGTH = 80
# H6: the counts as coloured tags: new green, changed orange, unchanged grey, removed red.
COUNT_STATES = ("new", "changed", "unchanged", "removed")
# O18: a file on another site that could not be downloaded, said in plain words (texts "download_reason_<kind>").
REASONS = ("not_found", "no_answer", "login", "in_use")


@dataclass
class Trouble:
    """The problems of one kind in a download (O18)."""

    kind: str
    results: list


def troubles(report: crawler.CrawlReport) -> list[Trouble]:
    """The problems of a download, grouped by kind, in TROUBLE_KINDS' order."""
    groups: dict[str, list] = {}
    for result in report.problems:
        groups.setdefault(result.problem if result.problem in TROUBLE_KINDS else "error", []).append(result)
    return [Trouble(kind, groups[kind]) for kind in TROUBLE_KINDS if kind in groups]


def trouble_text(kind: str, settings: crawler.CrawlSettings) -> str:
    """What a kind of problem means, in plain words, and what to do."""
    return t(f"trouble_{kind}_text", mb=f"{settings.max_file_mb:g}", section=t("settings_advanced"),
             setting=t("settings_max_file"))


def addresses(trouble: Trouble) -> str:
    """The addresses of one kind (with the technical reason for "Other problems"), at most MAX_ADDRESSES_SHOWN."""
    lines = [result.url if trouble.kind != "error" else f"{result.url} ({result.detail or result.problem})"
             for result in trouble.results[:MAX_ADDRESSES_SHOWN]]
    if len(trouble.results) > MAX_ADDRESSES_SHOWN:
        lines.append(t("report_more", count=len(trouble.results) - MAX_ADDRESSES_SHOWN))
    return "\n".join(lines)


def stopped_lines(report: crawler.CrawlReport, settings: crawler.CrawlSettings) -> list[str]:
    """Why a download stopped, in plain words, and when it is tried again (O22)."""
    if not report.stopped:
        return []
    if report.stopped == "unreachable":
        lines = [t("trouble_unreachable_title"), t("trouble_unreachable_text")]
    else:
        lines = [t("stopped_" + report.stopped, count=settings.max_pages, error=report.detail)]
    if report.retry or report.stopped == "unreachable":
        lines.append(t({"hour": "retry_hour", "next": "retry_next"}.get(report.retry, "retry_later")))
    return lines


def check_lines(report: crawler.CrawlReport) -> list[str]:
    """Q8: a light check that the site's map ended, or what a light check did not ask (they rarely change: every
    address is asked once a week)."""
    if report.mode == "map":
        return [t("report_map_same")]
    return [t("report_kept", count=report.kept)] if report.kept else []


def kept_lines(report: crawler.CrawlReport) -> list[str]:
    """41b: your changed copies, kept beside their new versions."""
    if not report.kept_yours:
        return []
    return [t("report_kept_yours", count=len(report.kept_yours), names=", ".join(report.kept_yours))]


def frame_lines(report: crawler.CrawlReport) -> list[str]:
    """Only the site's frame changed on these pages (a menu, a notice on every page): they are not
    analyzed again. What is new in the frame is shown: it may be news for you."""
    if not report.frame_pages:
        return []
    lines = [t("report_frame", count=report.frame_pages)]
    if report.frame_lines:
        shown = [f"“{line[:MAX_FRAME_LINE_LENGTH]}”" for line in report.frame_lines[:MAX_FRAME_LINES_SHOWN]]
        if len(report.frame_lines) > MAX_FRAME_LINES_SHOWN:
            shown.append("…")
        lines.append(t("report_frame_new", lines=", ".join(shown)))
    return lines


class TroubleBox(QFrame):
    """H6 and O18: the problems of a download in a soft orange box with a warning sign. Each kind: its title,
    what it means and what to do; its addresses under "Show the addresses" (they can be selected and copied).
    `anyway(results)`: "Download it anyway" for the files that were too big (None: no such button)."""

    def __init__(self, report: crawler.CrawlReport, settings: crawler.CrawlSettings, anyway=None):
        super().__init__()
        self.setProperty("role", "warning_box")
        row = QHBoxLayout(self)
        space = theme.size("space-md")
        row.setContentsMargins(space, space, space, space)
        row.setSpacing(theme.size("space-sm"))
        sign = QLabel()
        size = theme.size("icon-size")
        sign.setPixmap(theme.icon("triangle-alert", "badge-changed-fg").pixmap(size, size))
        row.addWidget(sign, alignment=Qt.AlignmentFlag.AlignTop)
        self.column = QVBoxLayout()
        self.column.setSpacing(theme.size("space-xs"))
        row.addLayout(self.column, stretch=1)
        self.anyway_button: QPushButton | None = None
        stopped = stopped_lines(report, settings)
        if stopped:
            self.column.addWidget(label(stopped[0], "strong"))
            if stopped[1:]:
                self.column.addWidget(label(" ".join(stopped[1:])))
            if report.stopped == "unreachable" and report.detail:
                self._shown_on_click(t("trouble_show_details"), t("trouble_hide_details"), report.detail, [])
        found = troubles(report)
        if found:
            self.column.addWidget(label(t("trouble_count", count=len(report.problems)), "card_title"))
        for trouble in found:
            self.column.addSpacing(theme.size("space-sm"))   # each kind apart: easier to scan (the checks of stage 2)
            self.column.addWidget(label(t(f"trouble_{trouble.kind}_title", count=len(trouble.results)), "strong"))
            self.column.addWidget(label(trouble_text(trouble.kind, settings)))
            buttons = []
            if trouble.kind == "too_big" and anyway is not None:
                self.anyway_button = small_button(t("trouble_anyway" if len(trouble.results) == 1
                                                    else "trouble_anyway_many"), "download")
                self.anyway_button.setObjectName("download_anyway")
                self.anyway_button.clicked.connect(partial(self._download_anyway, anyway, trouble.results))
                buttons.append(self.anyway_button)
            self._shown_on_click(t("trouble_show_addresses"), t("trouble_hide_addresses"), addresses(trouble),
                                 buttons, f"addresses:{trouble.kind}")

    def _shown_on_click(self, show: str, hide: str, text: str, buttons: list, name: str = "details") -> None:
        """A small button that shows (and hides again) a text that can be selected and copied."""
        hidden = label(text, "small")
        hidden.setObjectName(name)
        hidden.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hidden.hide()
        toggle = small_button(show)
        toggle.setObjectName("show:" + name)
        toggle.setCheckable(True)
        toggle.toggled.connect(partial(self._toggle, toggle, hidden, show, hide))
        line = QHBoxLayout()
        for button in buttons + [toggle]:
            line.addWidget(button)
        line.addStretch()
        self.column.addLayout(line)
        self.column.addWidget(hidden)

    @staticmethod
    def _toggle(toggle: QPushButton, hidden: QLabel, show: str, hide: str, shown: bool) -> None:
        hidden.setVisible(shown)
        toggle.setText(hide if shown else show)

    def _download_anyway(self, anyway, results: list) -> None:
        self.anyway_button.setEnabled(False)
        self.anyway_button.setText(t("downloading"))
        anyway(results)


def subject_part(name: str, color: int, report: crawler.CrawlReport, settings: crawler.CrawlSettings,
                 anyway=None) -> QFrame:
    """H6, one subject's download: its name on a header in its colour, then "Pages" and "Documents" with
    their counts as coloured tags, the frame's news, and the problems in a warning box. `anyway(results)`:
    O18's "Download it anyway" for this subject's files that were too big."""
    box = Card()
    box.setObjectName(f"report:{name}")
    header = Hero()
    header.heading.setText(name)
    header.heading.setProperty("role", "band_title")   # smaller than on the subject's page
    header.meta_label.hide()
    header.layout().setContentsMargins(theme.size("space-lg"), theme.size("space-md"), theme.size("space-lg"),
                                       theme.size("space-md"))
    header.set_subject(color)
    box.layout().addWidget(header)
    if report.stopped == "unreachable":
        box.layout().addWidget(TroubleBox(report, settings))
        return box
    for kind, key in (("page", "report_pages_label"), ("document", "report_documents_label")):
        row = QHBoxLayout()
        row.setSpacing(theme.size("space-sm"))
        row.addWidget(label(t(key), "strong", wrap=False))
        tags = [chip(t("report_count_" + state, count=report.count(kind, state)), "count_" + state)
                for state in COUNT_STATES if report.count(kind, state)]
        for tag in tags or [muted(t("report_count_none"), "small")]:
            row.addWidget(tag)
        row.addStretch()
        box.layout().addLayout(row)
    for line in kept_lines(report):
        box.layout().addWidget(label(line, "strong"))   # 41b: to be seen
    for line in frame_lines(report) + check_lines(report):
        box.layout().addWidget(muted(line, "small"))
    if report.stopped or report.problems:
        box.layout().addWidget(TroubleBox(report, settings, anyway))
    return box


class ExternalFilesTable(QTableWidget):
    """Files that course pages link to on OTHER sites, each with a Download button.
    Nothing is downloaded until you click."""

    downloaded = Signal()  # a file was downloaded (the main window then searches for new files)

    def __init__(self, conn, etudes: Path, settings: crawler.CrawlSettings, subject_ids=None, parent=None):
        super().__init__(0, 5, parent)
        self.conn = conn
        self.etudes = etudes
        self.settings = settings
        self.subject_ids = subject_ids
        self.rows: list = []
        # Running downloads are kept here, so Python does not delete them too early.
        self.threads: list[Job] = []
        self.setHorizontalHeaderLabels([t("col_subject"), t("col_file"), t("col_site"), t("col_found_on"), t("col_download")])
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        QApplication.instance().aboutToQuit.connect(self._wait_for_downloads)
        self.reload()

    def reload(self) -> None:
        self.rows = sites.list_external(self.conn, self.subject_ids)
        self.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            parts = urlsplit(row["url"])
            name = unquote(PurePosixPath(parts.path).name) or row["url"]
            for column, text in enumerate([row["subject"], name, parts.netloc, row["found_on"]]):
                item = QTableWidgetItem(text)
                item.setToolTip(row["url"] if column == 1 else text)
                if column == 0:
                    item.setIcon(subject_dot(row["color"]))   # H6: the subject's dot
                self.setItem(index, column, item)
            self.setCellWidget(index, 4, self._action(index, row))

    def fit_rows(self, most: int = 8) -> None:
        """As tall as its rows (at most `most`, then it scrolls): in a window part that scrolls itself (H6)."""
        rows = sum(self.rowHeight(index) for index in range(min(self.rowCount(), most)))
        self.setFixedHeight(rows + self.horizontalHeader().sizeHint().height() + 2 * self.frameWidth())

    def _action(self, index: int, row):
        """A Download button, or "Downloaded ✓"."""
        if row["status"] == "downloaded" and not row["update_available"]:
            return chip(t("downloaded"), "done")
        # The other site has a new version: download it only when you click (Stage 6).
        button = push_button(t("download_new_version") if row["update_available"] else t("download"))
        # "i=index" remembers the row number for this button.
        button.clicked.connect(lambda _checked=False, i=index: self.download(i))
        return button

    def download(self, index: int, anyway: bool = False) -> None:
        """Download the file of this row, in the background. `anyway`: O18, a file that was too big, once."""
        row = self.rows[index]
        self.setCellWidget(index, 4, chip(t("downloading"), "fresh"))
        thread = download_job(self.etudes / row["subject"], row["url"], self.settings, (index, row["id"]),
                              row["folder"], anyway, sites.external_paths(self.conn, row["id"]))
        # Connected to a METHOD of this table (not a lambda): Qt then runs it in the window's
        # thread, which is the only one allowed to touch the window and the database.
        thread.done.connect(self._finished)
        self.threads.append(thread)
        thread.start()

    def _finished(self, finished: tuple) -> None:
        (index, external_id), outcome = finished
        if isinstance(outcome, crawler.DownloadError):
            if outcome.reason == "too_big":
                # O18: too big for the setting: once, if you want it.
                button = push_button(t("anyway_too_big", mb=f"{self.settings.max_file_mb:g}"))
                button.setToolTip(trouble_text("too_big", self.settings))
                button.clicked.connect(partial(self.download, index, True))
                self.setCellWidget(index, 4, button)
                return
            reason = t("download_reason_" + outcome.reason, error=outcome.detail) if outcome.reason in REASONS else (
                outcome.detail or outcome.reason)
            self.setCellWidget(index, 4, chip(t("download_failed", error=reason), "late"))
            return
        rel_path, etag, last_modified = outcome
        sites.mark_external_downloaded(self.conn, external_id, rel_path, etag, last_modified)
        self.setCellWidget(index, 4, chip(t("downloaded"), "done"))
        self.downloaded.emit()

    def _wait_for_downloads(self) -> None:
        for thread in self.threads:
            thread.wait(3000)

    def busy(self) -> bool:
        """P43: a download of this table still runs (its window waits for it before it is deleted)."""
        return any(thread.isRunning() for thread in self.threads)


class CrawlReportDialog(QDialog):
    """The result of downloading one or more course websites, with the AI offer.
    `offer_text`: the estimate for the new files ("" = nothing new; None = no offer at all).
    After exec(), `choice` is "all", "choose" or "later". `anyway(subject, report, results)`: O18's "Download it
    anyway" for the files of a subject's download that were too big (None: no such button)."""

    downloaded = Signal()

    def __init__(self, conn, etudes: Path, settings: crawler.CrawlSettings, results: list,
                 offer_text: str | None = None, parent=None, renamed: int = 0, anyway=None):
        super().__init__(parent)
        self.choice = "later"
        self.setWindowTitle(t("report_title"))
        self.resize(860, 640)
        layout = QVBoxLayout(self)
        layout.addLayout(dialog_header("download", t("report_title")))   # G5

        # H6: each subject in its colour, then the files on other sites, in one part that scrolls (a
        # Cyberlearn download has many subjects); the AI offer and the buttons stay under it.
        holder = QWidget()
        parts = QVBoxLayout(holder)
        parts.setContentsMargins(0, 0, 0, 0)
        parts.setSpacing(theme.size("space-md"))
        for subject, report in results:
            color = conn.execute("SELECT COALESCE(color, 0) FROM subjects WHERE id = ?", (subject["id"],)).fetchone()
            parts.addWidget(subject_part(subject["name"], color[0] if color else 0, report, settings,
                                         partial(anyway, subject, report) if anyway is not None else None))
        subject_ids = [subject["id"] for subject, _report in results]
        if sites.list_external(conn, subject_ids):
            self.table = ExternalFilesTable(conn, etudes, settings, subject_ids)
            self.table.downloaded.connect(self.downloaded)
            self.table.fit_rows()
            external_card = Card()
            external_card.layout().addWidget(label(t("external_title"), "card_title"))
            external_card.layout().addWidget(muted(t("external_hint")))
            external_card.layout().addWidget(self.table)
            parts.addWidget(external_card)
        else:
            self.table = None
        if renamed:
            parts.addWidget(muted(t("scan_renamed", count=renamed)))   # K22: not new files, new versions
        parts.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(holder)
        layout.addWidget(scroll, stretch=1)

        bottom = QHBoxLayout()
        bottom.addStretch()
        if offer_text:
            # The AI offer for what was downloaded. Nothing is sent before you click.
            offer_card = Card()
            offer_title = QLabel(t("offer_title"))
            offer_title.setProperty("role", "card_title")
            self.offer_label = QLabel(offer_text + "\n" + t("offer_note"))
            self.offer_label.setWordWrap(True)
            offer_card.layout().addWidget(offer_title)
            offer_card.layout().addWidget(self.offer_label)
            layout.addWidget(offer_card)
            # "Later" is the default button: pressing Enter never sends anything,
            # and "Analyze all" asks a second time before sending.
            later_button = push_button(t("later"))
            later_button.clicked.connect(self.reject)
            later_button.setDefault(True)
            choose_button = push_button(t("choose_pages"))
            choose_button.clicked.connect(self._choose)
            choose_button.setAutoDefault(False)
            analyze_button = push_button(t("analyze_all"))
            analyze_button.setProperty("role", "primary")
            analyze_button.setAutoDefault(False)
            analyze_button.clicked.connect(self._analyze_all)
            for button in (later_button, choose_button, analyze_button):
                bottom.addWidget(button)
        else:
            if offer_text is not None:
                layout.addWidget(QLabel(t("report_nothing_to_analyze")))
            close_button = primary_button(t("close"))
            close_button.clicked.connect(self.accept)
            bottom.addWidget(close_button)
        layout.addLayout(bottom)
        # No separate title bar, like the main window.
        integrate_title_bar(self)

    def _analyze_all(self) -> None:
        self.choice = "all"
        self.accept()

    def _choose(self) -> None:
        self.choice = "choose"
        self.accept()

    def busy(self) -> bool:
        """P43: one of its table's downloads still runs: the window is not deleted yet (widgets.done_with)."""
        return self.table is not None and self.table.busy()


class ExternalFilesDialog(QDialog):
    """All files on other sites, for all subjects."""

    downloaded = Signal()

    def __init__(self, conn, etudes: Path, settings: crawler.CrawlSettings, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("external_title"))
        self.resize(860, 520)
        layout = QVBoxLayout(self)
        found = sites.list_external(conn)
        # H6: the app's own header (G5), and each subject's dot in the table.
        layout.addLayout(dialog_header("globe", t("external_title"), t("external_hint") if found else ""))
        if found:
            self.table = ExternalFilesTable(conn, etudes, settings)
            self.table.downloaded.connect(self.downloaded)
            layout.addWidget(self.table, stretch=1)
        else:
            self.table = None
            layout.addWidget(muted(t("no_external")))
            layout.addStretch()
        layout.addLayout(close_row(self))
        # No separate title bar, like the main window.
        integrate_title_bar(self)

    def busy(self) -> bool:
        """P43: one of its table's downloads still runs: the window is not deleted yet (widgets.done_with)."""
        return self.table is not None and self.table.busy()
