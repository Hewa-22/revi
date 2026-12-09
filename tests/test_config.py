"""Checks for the settings file."""
import json

import pytest

from app.config import DEFAULTS, ConfigError, load_config, save_config


def test_first_start_creates_config_with_defaults(tmp_path):
    path = tmp_path / "config.json"
    assert load_config(path) == DEFAULTS
    assert json.loads(path.read_text(encoding="utf-8")) == DEFAULTS


def test_your_values_are_kept_and_new_settings_are_added(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"interface_language": "fr"}', encoding="utf-8")
    config = load_config(path)
    assert config["interface_language"] == "fr"
    assert config["scan_interval_minutes"] == DEFAULTS["scan_interval_minutes"]


def test_missing_settings_inside_a_group_are_added(tmp_path):
    # You changed one website setting: the others are still added.
    path = tmp_path / "config.json"
    path.write_text('{"websites": {"delay_seconds": 5}}', encoding="utf-8")
    config = load_config(path)
    assert config["websites"]["delay_seconds"] == 5
    assert config["websites"]["max_pages_per_site"] == DEFAULTS["websites"]["max_pages_per_site"]
    # DEFAULTS itself was not changed.
    assert DEFAULTS["websites"]["delay_seconds"] == 3


def test_old_language_setting_gets_its_new_name(tmp_path):
    # Stage 1 wrote "language"; it is now "interface_language".
    path = tmp_path / "config.json"
    path.write_text('{"language": "fr"}', encoding="utf-8")
    config = load_config(path)
    assert config["interface_language"] == "fr"
    assert "language" not in config
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["interface_language"] == "fr" and "language" not in saved


def test_the_hidden_never_ask_setting_is_removed(tmp_path):
    # P13: "ask_before_analysis": false (never shown) sent every waiting file without asking: the app always asks.
    path = tmp_path / "config.json"
    path.write_text('{"ai": {"provider": "fake", "ask_before_analysis": false}}', encoding="utf-8")
    config = load_config(path)
    assert "ask_before_analysis" not in config["ai"] and config["ai"]["provider"] == "fake"
    assert "ask_before_analysis" not in json.loads(path.read_text(encoding="utf-8"))["ai"]
    assert "ask_before_analysis" not in DEFAULTS["ai"]


def test_unknown_choice_uses_the_default_without_changing_your_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({**DEFAULTS, "translation_language": "de"}), encoding="utf-8")
    assert load_config(path)["translation_language"] == DEFAULTS["translation_language"] == "en"
    assert json.loads(path.read_text(encoding="utf-8"))["translation_language"] == "de"


def test_broken_config_is_reported_and_not_overwritten(tmp_path):
    # A missing comma between two values.
    broken = '{"interface_language": "fr" "scan_interval_minutes": 10}'
    path = tmp_path / "config.json"
    path.write_text(broken, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)
    assert path.read_text(encoding="utf-8") == broken


def test_file_saved_by_notepad_with_bom_is_accepted(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"interface_language": "fr"}', encoding="utf-8-sig")
    assert load_config(path)["interface_language"] == "fr"


def test_a_file_in_another_encoding_is_said_plainly(tmp_path):
    # P4: Windows PowerShell 5.1 saves UTF-16 (and ANSI); the start must not stop with no word.
    path = tmp_path / "config.json"
    path.write_text('{"interface_language": "fr"}', encoding="utf-16")
    with pytest.raises(ConfigError, match="UTF-8"):
        load_config(path)
    path.write_bytes('{"etudes_folder": "C:/Études"}'.encode("cp1252"))
    with pytest.raises(ConfigError, match="UTF-8"):
        load_config(path)


def test_a_save_that_fails_keeps_the_old_file(tmp_path):
    # P4: written into a ".part" file first: a failed write leaves the file as it was, and no ".part".
    path = tmp_path / "config.json"
    save_config(path, {"interface_language": "fr"})
    with pytest.raises(TypeError):
        save_config(path, {"interface_language": object()})   # cannot be written as JSON
    assert json.loads(path.read_text(encoding="utf-8")) == {"interface_language": "fr"}
    assert [item.name for item in tmp_path.iterdir()] == ["config.json"]
