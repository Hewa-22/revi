"""
The "Show analysis" window: everything the AI found in one file.
French titles are shown with their translation under them.
(Stage 8 turns this into full pages where you can correct things.)
"""
import html
import json
import sqlite3
from datetime import date, datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QTextBrowser, QVBoxLayout

from app import analysis_store
from app.ai import catalog
from app.analysis import FRENCH_TERMS
from app.i18n import t
from app.ui.widgets import close_row, integrate_title_bar


class AnalysisDialog(QDialog):
    def __init__(self, conn: sqlite3.Connection, file_id: int, name: str, show_translation: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("results_title", file=name))
        self.resize(780, 660)
        self.browser = QTextBrowser()
        # Course content is French, written left-to-right, even when the interface is Arabic.
        self.browser.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.browser.setHtml(results_html(analysis_store.file_results(conn, file_id), show_translation))

        layout = QVBoxLayout(self)
        layout.addWidget(self.browser, stretch=1)
        layout.addLayout(close_row(self))
        # No separate title bar, like the main window.
        integrate_title_bar(self)


def results_html(results: dict, show_translation: bool) -> str:
    """The results as a small web page (Qt shows simple HTML)."""
    def title(french: str, translated: str | None) -> str:
        text = f"<b>{_e(french)}</b>"
        if show_translation and translated:
            text += f"<br>{_e(translated)}"
        return text

    def details(parts: list[str]) -> str:
        return f"<br><small>{_e(' · '.join(parts))}</small>" if parts else ""

    file = results["file"]
    parts = []
    facts = []
    if file["document_type"]:
        facts.append(t("results_type", type=FRENCH_TERMS.get(file["document_type"], file["document_type"])))
    if file["analysis_at"]:
        facts.append(t("results_by", provider=catalog.label_of(file["analysis_provider"] or "?"),
                       date=_swiss_date(file["analysis_at"][:10])))
    if facts:
        parts.append("<p>" + "<br>".join(_e(fact) for fact in facts) + "</p>")

    parts.append(_heading(t("results_sections", count=len(results["sections"]))))
    for row in results["sections"]:
        info = []
        if row["start_page"] and row["end_page"] and row["end_page"] != row["start_page"]:
            info.append(t("results_pages", start=row["start_page"], end=row["end_page"]))
        elif row["start_page"]:
            info.append(t("results_page", page=row["start_page"]))
        if row["est_minutes"]:
            info.append(t("results_minutes", minutes=row["est_minutes"]))
        if row["difficulty"]:
            info.append(t("results_difficulty", level=row["difficulty"]))
        keywords = json.loads(row["keywords_en"] or "[]") + json.loads(row["keywords_fr"] or "[]")
        if keywords:
            info.append(t("results_keywords", words=", ".join(keywords)))
        parts.append(f"<p>{title(row['title_fr'], row['title_translated'])}{details(info)}</p>")
    if not results["sections"]:
        parts.append(f"<p>{_e(t('results_none'))}</p>")

    parts.append(_heading(t("results_deadlines", count=len(results["deadlines"]))))
    for row in results["deadlines"]:
        when = _swiss_date(row["due_date"]) + (f" {row['due_time']}" if row["due_time"] else "")
        info = [FRENCH_TERMS.get(row["kind"], row["kind"]), t("confidence_" + (row["confidence"] or "low")),
                t("deadline_" + row["status"])]
        quote = f"<br><i>“{_e(row['source_quote'])}”</i>" if row["source_quote"] else ""
        parts.append(f"<p><b>{_e(when)}</b> — {title(row['title_fr'], row['title_translated'])}{details(info)}{quote}</p>")
    if not results["deadlines"]:
        parts.append(f"<p>{_e(t('results_none'))}</p>")

    parts.append(_heading(t("results_grading", count=len(results["grading_rules"]))))
    for row in results["grading_rules"]:
        info = []
        if row["weight_percent"] is not None:
            info.append(t("results_weight", weight=f"{row['weight_percent']:g}"))
        if row["minimum_grade"] is not None:
            info.append(t("results_minimum", grade=f"{row['minimum_grade']:.1f}"))
        if row["note"]:
            info.append(row["note"])
        parts.append(f"<p><b>{_e(row['component'])}</b>{details(info)}</p>")
    if not results["grading_rules"]:
        parts.append(f"<p>{_e(t('results_none'))}</p>")

    parts.append(_heading(t("results_activities", count=len(results["activities"]))))
    for row in results["activities"]:
        info = [FRENCH_TERMS.get(row["kind"], row["kind"])]
        if row["due_date"]:
            info.append(_swiss_date(row["due_date"]))
        elif row["week"]:
            info.append(t("results_week", week=row["week"]))
        if row["required"]:
            info.append(t("results_required"))
        parts.append(f"<p>{title(row['title_fr'], row['title_translated'])}{details(info)}</p>")
    if not results["activities"]:
        parts.append(f"<p>{_e(t('results_none'))}</p>")
    return "\n".join(parts)


def _heading(text: str) -> str:
    return f"<h3>{_e(text)}</h3>"


def _e(text) -> str:
    """Make text safe inside HTML (< and & become codes)."""
    return html.escape(str(text))


def _swiss_date(iso_date: str) -> str:
    """'2027-01-26' -> '26.01.2027'."""
    try:
        return date.fromisoformat(iso_date).strftime("%d.%m.%Y")
    except ValueError:
        try:
            return datetime.fromisoformat(iso_date).strftime("%d.%m.%Y")
        except ValueError:
            return iso_date
