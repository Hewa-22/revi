"""Checks for part F1 of the fix round (PLAN.md point 18): the mouse wheel leaves a list alone until it is
clicked, Claude's login message and "Try again now", the Cyberlearn courses' "Leave out" and "New
subject…", clean folder names, and proposals made word by word."""
from datetime import date, datetime, timedelta

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton

from app import cyberlearn, db
from app.config import load_config
from app.i18n import t
from app.ui.add_subject import SOURCE_CYBERLEARN, folder_name
from app.ui.analysis_control import Pause
from app.ui.date_dialogs import _date_field
from app.ui.main_window import PAGE_SETTINGS, MainWindow
from app.ui.widgets import hand
from app.web import moodle
from tests.test_planner import add_subject
from tests.test_today_page import MADE, visible
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

NOW = datetime(2026, 11, 18, 16, 0)


def wheel(widget) -> None:
    """One step of the mouse wheel over `widget`, upwards."""
    event = QWheelEvent(QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))), QPoint(0, 0), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)


def test_the_wheel_changes_a_list_only_after_a_click(qapp):
    box = hand(QComboBox())
    box.addItems(["— no subject —", "Electronique", "Programming"])
    box.setCurrentIndex(1)
    wheel(box)                                     # the page scrolls over it: it stays
    assert box.currentIndex() == 1 and box.focusPolicy() == Qt.FocusPolicy.StrongFocus
    date_box = _date_field(date(2026, 11, 18))
    wheel(date_box)
    assert date_box.date().toPython() == date(2026, 11, 18)

    class Clicked(QComboBox):
        def hasFocus(self) -> bool:                # as after a click on it
            return True

    clicked = hand(Clicked())
    clicked.addItems(["a", "b"])
    clicked.setCurrentIndex(1)
    wheel(clicked)
    assert clicked.currentIndex() == 0


def test_scrolling_settings_leaves_the_courses_alone_and_their_buttons(qapp, tmp_path):
    conn = db.connect(":memory:")
    electronique = add_subject(conn, "Electronique")
    cyberlearn.save_courses(conn, [moodle.MoodleCourse(46872, "API_Elec_26-27", "26-27_HEIA-FR_API_Electronique"),
                                   moodle.MoodleCourse(47829, "Algèbre linéaire 1",
                                                       "2026-27 HEIA Algèbre linéaire 1 - I1-p")], NOW)
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    window.show_page(PAGE_SETTINGS)
    page = window.settings_page
    combo = visible(page, QComboBox, "course:API_Elec_26-27")[0]
    assert combo.currentData() == electronique     # proposed
    wheel(combo)
    assert combo.currentData() == electronique and not any(course.confirmed for course in cyberlearn.courses(conn))
    # A proposal: "Confirm". No proposal: "Leave out" (it was "Confirm" too).
    assert visible(page, QPushButton, "confirm_course:API_Elec_26-27")[0].text() == t("settings_course_confirm")
    leave = visible(page, QPushButton, "confirm_course:Algèbre linéaire 1")[0]
    assert leave.text() == t("settings_course_leave_out")
    leave.click()
    algebra = next(course for course in cyberlearn.courses(conn) if course.course == "Algèbre linéaire 1")
    assert algebra.confirmed and algebra.subject_id is None
    # "New subject…" opens the Add subject window with that course chosen, and a clean name.
    seen = []

    def ask(dialog) -> bool:
        seen.append((dialog.source(), dialog.course_combo.currentData(), dialog.name_edit.text()))
        return False

    window.ask_add_subject = ask
    visible(page, QPushButton, "new_subject:Algèbre linéaire 1")[0].click()
    assert seen == [(SOURCE_CYBERLEARN, "Algèbre linéaire 1", "Algèbre linéaire 1")]
    window.close()


def test_the_login_message_and_try_again_now(qapp, tmp_path):
    window = MainWindow(db.connect(":memory:"), tmp_path)
    MADE.append(window)
    window.analysis.pauses[window.analysis.provider.name] = Pause(datetime.now() + timedelta(hours=1), "login")
    window.refresh()
    assert "claude auth login --claudeai" in window.ai_label.text() and not window.try_button.isHidden()
    window.try_button.click()
    assert not window.analysis.is_paused() and window.try_button.isHidden()
    window.close()


def test_clean_folder_names_from_course_names():
    names = {
        "2026-27 HEIA Algèbre linéaire 1 - I1-p": "Algèbre linéaire 1",
        "2026-27 HEIA Analyse I1-p": "Analyse",
        "26-27_HEIA-FR_API_Electronique": "API Electronique",
        "26/27_HES-SO-FR_Initiation à la programmation": "Initiation à la programmation",
        "2627_HES-SO-FR_I1-p_technique_numérique": "Technique numérique",
        "2627_Téléinformatique_I1-p": "Téléinformatique",
        "Bien préparer sa rentrée à la HES-SO en mathématiques": "Bien préparer sa rentrée à la HES-SO en mathématiques",
        "HES-SO//FR Méthodologie & Sécurité IT": "Méthodologie & Sécurité IT",
        "HEIA_FR_Les enjeux de la durabilité": "Les enjeux de la durabilité",
    }
    assert {course: folder_name(course) for course in names} == names


def test_proposals_compare_whole_words():
    conn = db.connect(":memory:")
    electronique, programming = add_subject(conn, "Electronique"), add_subject(conn, "Programming")
    add_subject(conn, "Technologie Internet")
    assert cyberlearn.propose(conn, "2627_Téléinformatique_I1-p") is None          # it proposed "Electronique"
    assert cyberlearn.propose(conn, "26-27_HEIA-FR_API_Technique_Numérique") is None
    assert cyberlearn.propose(conn, "API_Elec_26-27") == electronique              # a shortening
    assert cyberlearn.propose(conn, "26/27_HES-SO-FR_Initiation à la programmation") == programming
    teleinfo = add_subject(conn, "TeleInfo")
    assert cyberlearn.propose(conn, "2627_Téléinformatique_I1-p") == teleinfo
