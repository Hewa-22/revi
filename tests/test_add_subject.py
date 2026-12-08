"""Checks for the "Add subject" window."""
import pytest
from PySide6.QtWidgets import QPushButton

from app import i18n
from app.ui.add_subject import (
    SOURCE_BOTH,
    SOURCE_FOLDER,
    SOURCE_SITE,
    AddSubjectDialog,
    SubjectChoice,
    check_name,
    check_url,
)


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Analyse", ""),
        ("", "error_name_empty"),
        ("Ana/lyse", "error_name_invalid"),
        ("CON", "error_name_invalid"),
        (".cache", "error_name_invalid"),
        ("Analyse.", "error_name_invalid"),
        ("physique", "error_name_exists"),  # "Physique" exists (Windows ignores upper/lower case)
    ],
)
def test_check_name(tmp_path, name, expected):
    (tmp_path / "Physique").mkdir()
    assert check_name(name, tmp_path) == expected


@pytest.mark.parametrize(
    "url, expected",
    [("https://s.ch/cours/", ""), ("http://s.ch", ""), ("s.ch/cours", "error_url"), ("ftp://s.ch", "error_url")],
)
def test_check_url(url, expected):
    assert check_url(url) == expected


def test_the_three_choices(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "LANGUAGE", "fr")
    (tmp_path / "Physique").mkdir()
    dialog = AddSubjectDialog(tmp_path, {"Physique": "https://s.ch/physique/"}, 3)

    # Folder: a new name, no website.
    dialog.name_edit.setText("Analyse")
    assert dialog.choice() == SubjectChoice(SOURCE_FOLDER, "Analyse", "")
    assert dialog.problem() == ""

    # Website: a new name and an address.
    dialog.source_buttons[SOURCE_SITE].setChecked(True)
    assert "http://" in dialog.problem()  # no address yet
    dialog.url_edit.setText("https://s.ch/analyse/")
    assert dialog.choice().url == "https://s.ch/analyse/" and dialog.problem() == ""

    # Folder + website: an existing folder; its known website is filled in.
    dialog.source_buttons[SOURCE_BOTH].setChecked(True)
    choice = dialog.choice()
    assert (choice.source, choice.name, choice.url) == (SOURCE_BOTH, "Physique", "https://s.ch/physique/")
    assert dialog.problem() == ""


def test_existing_folder_choice_needs_existing_subjects(qapp, tmp_path):
    dialog = AddSubjectDialog(tmp_path, {}, 3)
    assert not dialog.source_buttons[SOURCE_BOTH].isEnabled()


def test_enter_adds_wherever_the_focus_is_like_every_other_window(qapp, tmp_path):
    """32b: Add is the default button and no other button takes Enter (Cancel either: Tab to it, then Enter, adds);
    Esc cancels, as QDialog does."""
    dialog = AddSubjectDialog(tmp_path, {}, 3)
    add = dialog.findChild(QPushButton, "add")
    others = [button for button in dialog.findChildren(QPushButton) if button is not add]
    assert add.text() == i18n.t("add_button") and add.isDefault()
    assert i18n.t("cancel") in [button.text() for button in others]
    assert [button.text() for button in others if button.autoDefault() or button.isDefault()] == []


def test_a_subject_without_website_never_gets_the_previous_one(qapp, tmp_path):
    # Review fix: choosing Analyse (with a website) then Physique (without) kept Analyse's address.
    for name in ("Analyse", "Physique"):
        (tmp_path / name).mkdir()
    dialog = AddSubjectDialog(tmp_path, {"Analyse": "https://s.ch/analyse/", "Physique": None}, 3)
    dialog.source_buttons[SOURCE_BOTH].setChecked(True)
    dialog.existing_combo.setCurrentText("Analyse")
    assert dialog.choice().url == "https://s.ch/analyse/"
    dialog.existing_combo.setCurrentText("Physique")
    assert dialog.choice().url == ""
    # An address you type yourself for Physique is kept.
    dialog.url_edit.setText("https://s.ch/physique/")
    dialog.existing_combo.setCurrentText("Physique")
    assert dialog.choice().url == "https://s.ch/physique/"
