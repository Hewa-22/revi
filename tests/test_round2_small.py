"""Checks for part G1 of the second fix round (PLAN.md point 19): the greeting line has a line of its own,
a table row is one unit (no frame on one cell), and a Cyberlearn course's own sections are the groups of
its subject page (not one "Cyberlearn" week)."""
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem, QTableWidget, QTableWidgetItem

from app import db, study_store
from app.ui.widgets import RowHover, page_layout, push_button
from tests.test_planner import add_document, add_subject


def test_the_greeting_line_is_never_squeezed_by_the_buttons(qapp):
    page, _layout, eyebrow, _heading, actions = page_layout("Subjects")
    for text in ("Check for updates now", "Analyze waiting files (1)", "Add subject"):
        actions.addWidget(push_button(text))
    eyebrow.set_full_text("Thursday 19 November · Good morning")
    page.resize(760, 300)
    page.show()
    QApplication.processEvents()
    assert eyebrow.width() > 600           # it was beside the buttons: about 200 pixels, shortened with "…"
    page.close()


def test_a_table_row_is_one_unit(qapp):
    table = QTableWidget(1, 2)
    table.setItem(0, 0, QTableWidgetItem("Electronique"))
    RowHover(table)
    option = QStyleOptionViewItem()
    option.state = QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_HasFocus
    option.widget = table
    table.itemDelegate().initStyleOption(option, table.model().index(0, 0))
    assert not option.state & QStyle.StateFlag.State_HasFocus


def test_a_cyberlearn_course_keeps_its_own_sections():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Electronique")
    for path, kind in (("Cyberlearn/Semaine 1/Cours 1.pdf", "cours"), ("Cyberlearn/Semaine 1/Série 1.pdf", "serie"),
                       ("Cyberlearn/Semaine 2/Cours 2.pdf", "cours"), ("Cyberlearn/Semaine 2/Série 2.pdf", "serie"),
                       ("Cyberlearn/Généralités/Plan du cours.pdf", "planning")):
        add_document(conn, subject, path, kind, [30])
    groups = study_store.page_groups(study_store.documents(conn, "Electronique"))
    assert [(group.kind, group.label) for group in groups] == [("unit", "Semaine 1"), ("unit", "Semaine 2"),
                                                                ("info", "")]
