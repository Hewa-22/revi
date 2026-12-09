"""Checks for tools/dry_run.py: it writes what would be sent, and sends nothing."""
import os

from app import paths
from app.config import DEFAULTS
from app.ocr import OcrResult
from tools import dry_run, make_samples, show_plan


def test_dry_run_writes_the_calls_and_sends_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(dry_run, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(dry_run, "OUT_FOLDER", tmp_path / "out")
    # The photo is "read" by a pretend OCR (the tests never need Windows OCR).
    monkeypatch.setattr(dry_run, "read_scan", lambda path: OcrResult("ok", "Série 4 : dérivées", 1, "fr-FR"))
    folder = tmp_path / "Analyse"
    folder.mkdir()
    make_samples.make_pdf(folder / "C1.pdf")
    make_samples.make_html(folder / "planning.html")
    make_samples.make_photo(folder / "photo.png")

    assert dry_run.main([str(folder)]) == 0
    printed = capsys.readouterr().out
    assert "read with Windows OCR" in printed            # the photo's text came from OCR
    assert "3 file(s) -> 3 call(s)" in printed and "Nothing was sent" in printed
    calls = [path.read_text(encoding="utf-8") for path in sorted((tmp_path / "out").glob("call_*.txt"))]
    assert len(calls) == 3
    assert any("=== Source 1 | File: C1.pdf ===" in call for call in calls)
    assert any("Série 4 : dérivées" in call for call in calls)
    assert (tmp_path / "out" / "instructions.txt").exists() and (tmp_path / "out" / "schema.json").exists()


def test_dry_run_reads_the_settings_and_never_writes_them(tmp_path):
    """C4d: the installed Revi's config.json is read through a copy: never written, the calendar's key left out."""
    path = tmp_path / "config.json"
    path.write_text('{"translation_language": "ar", "cyberlearn": {"calendar_url": "https://example.test/x"}}',
                    encoding="utf-8")
    before = path.read_bytes()
    settings = dry_run.read_settings(path)
    assert path.read_bytes() == before and sorted(tmp_path.iterdir()) == [path]
    assert settings["translation_language"] == "ar" and "ai" in settings     # the missing ones from DEFAULTS
    assert settings["cyberlearn"]["calendar_url"] == ""
    assert dry_run.read_settings(tmp_path / "none.json")["translation_language"] == DEFAULTS["translation_language"]


def test_the_tools_read_the_installed_copys_data():
    """C4d: since 2026-12-01 the user's data are the installed Revi's, not the project's (empty since C1)."""
    home = paths.home_of(True, os.environ)
    assert dry_run.CONFIG_PATH == home / "config.json"
    assert (show_plan.CONFIG_PATH, show_plan.DB_PATH) == (home / "config.json", home / "data" / "study.db")
