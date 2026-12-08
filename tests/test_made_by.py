"""Checks for R4e (L5 and the user's answer): every result says which AI made it; "Make it again" with another AI
replaces it after a warning in the user's words. Pretend AIs only: nothing is ever sent."""
import json

from PySide6.QtWidgets import QLabel, QPushButton

from app import db, study, study_store
from app.ai.claude_cli import ClaudeCliProvider
from app.i18n import t
from app.ui import study_control
from app.ui.ask_analysis import again_warning, made_by
from tests.test_my_ais import two_ais_window
from tests.test_planner import add_document, add_subject
from tests.test_study import wait_until
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)


def test_each_product_keeps_the_ai_that_made_it():
    conn = db.connect(":memory:")
    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 39   # R4e's step (later ones may follow)
    pack = study.StudyPack(goals=[study.Goal(text_fr="Expliquer le Web")], summary="Le Web")
    study_store.save_pack(conn, "abc", pack, "claude", "claude-sonnet-5-5", ["before", "summary"])
    study_store.save_pack(conn, "abc", pack, "chatgpt", "gpt-6.2-sol", ["summary"])
    assert study_store.pack_makers(conn, "abc") == {"before": ("claude", "claude-sonnet-5-5"),
                                                    "summary": ("chatgpt", "gpt-6.2-sol")}
    # A pack made before R4: its own AI for every product it has.
    conn.execute("UPDATE study_packs SET makers = NULL")
    assert study_store.pack_makers(conn, "abc") == {"before": ("chatgpt", "gpt-6.2-sol"),
                                                    "summary": ("chatgpt", "gpt-6.2-sol")}
    web = add_subject(conn, "Web")
    lecture = add_document(conn, web, "C1.html", "cours", [30])
    section = conn.execute("SELECT id FROM sections WHERE file_id = ?", (lecture,)).fetchone()[0]
    study_store.save_explanation(conn, section, "en", "HTTP is…", "gemini", "gemini-3.8-flash-001")
    study_store.save_part_summary(conn, section, "fr", "HTTP est…", "ollama", "gemma3:12b")
    assert study_store.makers_of(conn, "explanations", [section]) == {section: {"en": ("gemini",
                                                                                       "gemini-3.8-flash-001")}}
    assert study_store.makers_of(conn, "section_summaries", [section]) == {section: {"fr": ("ollama", "gemma3:12b")}}


def test_the_words_of_who_made_it():
    assert made_by(("claude", "claude-sonnet-5-5")) == t("made_by", ai="Claude (claude-sonnet-5-5)")
    assert made_by(("chatgpt", "codex")) == t("made_by", ai="ChatGPT")   # Codex's own choice: no model name
    assert made_by(None) == "" and made_by(("", "")) == ""
    claude = ClaudeCliProvider({}, None, command=["claude"])
    assert again_warning(("chatgpt", "gpt-6.2-sol"), claude) == t("again_other_ai", old="ChatGPT", new="Claude")
    assert again_warning(("claude", "claude-sonnet-5-5"), claude) == ""
    assert again_warning(None, claude) == ""


def test_make_it_again_with_another_ai_says_so_first(qapp, tmp_path, monkeypatch):
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    lecture = add_document(conn, web, "C1.html", "cours", [30, 20])
    (tmp_path / "Web" / "C1.html").write_text("<h1>Le Web</h1><p>HTTP et HTML.</p>", encoding="utf-8")
    sha = conn.execute("SELECT sha256 FROM files WHERE id = ?", (lecture,)).fetchone()[0]
    study_store.save_pack(conn, sha, study.StudyPack(goals=[study.Goal(text_fr="Expliquer le Web")],
                                                     summary="Le Web, ses pages."), "claude", "claude-sonnet-5-5")
    window, made, _opened = two_ais_window(tmp_path, conn)
    window.config["ai"].update({"my_ais": ["claude", "chatgpt"], "one_ai": "claude"})
    asked = []
    monkeypatch.setattr(study_control, "ask_first", lambda parent, title, text, details, yes, no:
                        asked.append(text) or True)
    window.show_document(lecture)
    page = window.lecture_page
    page.choose("overview")
    # One line beside its heading, shortened when narrow (an ElidedLabel): its whole text.
    shown = [getattr(label, "full_text", "") or label.text() for label in page.findChildren(QLabel)
             if label.isVisibleTo(window)]
    assert t("made_by", ai="Claude (claude-sonnet-5-5)") in shown
    # Two AIs: "Make it again" asks with which (the study help's first).
    menus = []
    page.show_menu = lambda menu, button: menus.append([action.text() for action in menu.actions()]) or \
        menu.actions()[1].trigger()
    again = next(button for button in page.findChildren(QPushButton) if button.objectName() == "again:summary"
                 and button.isVisibleTo(window))
    again.click()
    assert menus == [[t("make_again_with", ai="Claude"), t("make_again_with", ai="ChatGPT")]]
    assert asked[-1].startswith(t("again_other_ai", old="Claude", new="ChatGPT"))   # the user's words, first
    wait_until(qapp, lambda: not window.study.running)
    makers = study_store.pack_makers(conn, sha)
    assert makers["summary"][0] == "chatgpt" and makers["before"][0] == "claude"   # only the summary was made again
    assert len(made["chatgpt"].calls) == 1 and not made["claude"].calls
    assert json.loads(conn.execute("SELECT makers FROM study_packs").fetchone()[0])["summary"][0] == "chatgpt"
    # The same AI again: no warning.
    window.study.make_again(study_store.document(conn, lecture), "summary", "chatgpt")
    assert not asked[-1].startswith(t("again_other_ai", old="ChatGPT", new="ChatGPT"))
    wait_until(qapp, lambda: not window.study.running)
    window.close()
