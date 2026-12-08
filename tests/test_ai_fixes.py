"""Checks for step 5a of the tenth round (PLAN.md point 27): O1 a long file keeps its finished parts, O2 no answer in
time is a pause the first time and "failed" the second, O4 the study products only for the parts to study, O5 the
instructions follow Settings. The pretend AI, no internet."""
import json
from datetime import date, datetime, timedelta

import pytest

from app import activity_todo, analysis, db, planner, popups, practice_store, scanner, study, study_store, titles
from app.ai.fake import FakeProvider, fake_pack
from app.ai.provider import BadAnswer, NoAnswer
from app.config import load_config
from app.i18n import t
from app.ui.main_window import MainWindow
from tests.test_analysis_control import controller, wait_until
from tests.test_analysis_control import course  # noqa: F401  (a fixture: two course files, found by a scan)
from tests.test_planner import add_document, add_subject
from tests.test_settings_page import field, make_window, on_disk, type_in
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)

NO_ANSWER = "no answer after 600 seconds"


@pytest.fixture
def long_file(tmp_path):
    """One long web page (cut into several parts by a small AI), with a date in its first and its last part."""
    folder = tmp_path / "Analyse"
    folder.mkdir()
    lines = [f"<p>Partie {number} : " + "révision " * 12 + "</p>" for number in range(1, 9)]
    lines[0] = "<p>TP le 10.12.2026</p>" + lines[0]
    lines[-1] += "<p>Examen le 26.01.2027</p>"
    (folder / "Long.html").write_text("<h1>Long cours</h1>" + "".join(lines), encoding="utf-8")
    conn = db.connect(":memory:")
    scanner.scan(conn, tmp_path)
    return conn, tmp_path


def resume(qapp, control) -> None:
    """What the pause's timer does once its time is over."""
    control.pauses[control.provider.name].until = datetime.now() - timedelta(seconds=1)
    control.start()
    wait_until(qapp, lambda: control.thread is None)


def test_a_long_file_keeps_its_finished_parts(qapp, long_file):
    conn, etudes = long_file
    provider = FakeProvider(max_chars_per_call=300)
    provider.fail_on_call = {2: NoAnswer(NO_ANSWER)}
    control = controller(conn, etudes, provider)
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None)
    total = int(provider.calls[0].split("(part 1 of ")[1].split(")")[0])
    assert total >= 3 and len(provider.calls) == 2
    # O2: no answer the first time: the file waits in the queue, the AI is tried again in 15 minutes.
    assert control.queued_count() == 1 and control.pauses[control.provider.name].reason == "no_answer"
    assert timedelta(minutes=14) < control.paused_until - datetime.now() <= timedelta(minutes=15)
    # O1: the first part is kept.
    kept = conn.execute("SELECT part, parts FROM analysis_parts").fetchall()
    assert [(row["part"], row["parts"]) for row in kept] == [(1, total)]

    resume(qapp, control)
    later = provider.calls[2:]
    assert len(later) == total - 1                                       # only the missing parts
    assert [f"(part {number} of {total})" in text for number, text in enumerate(later, start=2)] == [True] * (total - 1)
    assert {control.state(row) for row in control.rows()} == {"done"}
    assert not conn.execute("SELECT 1 FROM analysis_parts").fetchall()   # forgotten once saved
    dates = {row[0] for row in conn.execute("SELECT due_date FROM deadlines")}
    assert {"2026-12-10", "2027-01-26"} <= dates                         # the first part's and the last one's


def test_a_bad_answer_in_the_middle_keeps_the_parts_before_it(qapp, long_file):
    conn, etudes = long_file
    provider = FakeProvider(max_chars_per_call=300)
    provider.fail_on_call = {3: BadAnswer("unexpected answer")}
    control = controller(conn, etudes, provider)
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None)
    assert {control.state(row) for row in control.rows()} == {"failed"}
    assert [row[0] for row in conn.execute("SELECT part FROM analysis_parts ORDER BY part")] == [1, 2]
    control.queue(control.rows())                                        # "Analyze" again, by hand
    wait_until(qapp, lambda: control.thread is None and not control.queued_count())
    assert "(part 1 of" not in "".join(provider.calls[3:]) and "(part 3 of" in provider.calls[3]
    assert {control.state(row) for row in control.rows()} == {"done"}


def test_no_answer_twice_is_failed(qapp, course):
    conn, etudes = course
    provider = FakeProvider()
    provider.fail_next = NoAnswer(NO_ANSWER)
    control = controller(conn, etudes, provider)
    asked = []
    control.paused.connect(lambda: asked.append(control.pause_info()))
    control.queue(control.waiting_rows())
    wait_until(qapp, lambda: control.thread is None)
    assert control.queued_count() == 2 and asked[0]["reason"] == "no_answer"
    now = datetime.now()
    (stop,) = [found for found in popups.candidates(conn, now, ai_stop=asked[0]) if found.kind == "ai_stop"]
    (message,) = popups.save(conn, [stop], now)
    assert popups.describe(message, now.date()).line == t("pop_ai_why_no_answer")
    provider.fail_next = NoAnswer(NO_ANSWER)
    resume(qapp, control)
    assert {control.state(row) for row in control.rows()} == {"failed"} and control.paused_until is None
    assert [row[0] for row in conn.execute("SELECT outcome FROM ai_calls")] == ["no_answer", "no_answer"]


def lecture_window(tmp_path, conn, sections):
    """A main window with the pretend AI and one lecture of Web whose sections take these minutes."""
    web = add_subject(conn, "Web")
    (tmp_path / "Web").mkdir()
    lecture = add_document(conn, web, "C1.html", "cours", sections)
    (tmp_path / "Web" / "C1.html").write_text("<h1>Le Web</h1><p>HTTP et HTML.</p>", encoding="utf-8")
    config_path = tmp_path / "config.json"
    window = MainWindow(conn, tmp_path, config=load_config(config_path), config_path=config_path)
    MADE.append(window)
    row = next(row for row in study_store.documents(conn, "Web") if row["id"] == lecture)
    return window, row


def test_a_product_without_an_answer_waits_once(qapp, tmp_path):
    conn = db.connect(":memory:")
    window, row = lecture_window(tmp_path, conn, [30, 20])
    analysis, study = window.analysis, window.study
    analysis.provider.fail_next = NoAnswer(NO_ANSWER)
    study.make_products([(row, ["summary"])], ["en"])
    wait_until(qapp, lambda: not study.running)
    assert len(study.product_queue) == 1 and not study.problem
    assert analysis.pauses[analysis.provider.name].reason == "no_answer"
    analysis.provider.fail_next = NoAnswer(NO_ANSWER)
    analysis.pauses[analysis.provider.name].until = datetime.now() - timedelta(seconds=1)
    analysis.start()                                                   # what the timer does
    wait_until(qapp, lambda: not study.running and not study.product_queue)
    assert NO_ANSWER in study.problem and analysis.paused_until is None
    assert [row[0] for row in conn.execute("SELECT outcome FROM ai_calls")] == ["no_answer", "no_answer"]
    window.close()


def test_the_products_only_for_the_parts_to_study(qapp, tmp_path):
    conn = db.connect(":memory:")
    window, row = lecture_window(tmp_path, conn, [30, 20, 10])
    first = study_store.sections_of(conn, row["id"])[0]
    study_store.set_for_study(conn, first["id"], False)                # the teacher's presentation, say
    window.study.make_products([(row, ["questions", "summary"])], ["en"])
    wait_until(qapp, lambda: not window.study.running and not window.study.product_queue)
    prompt = window.analysis.provider.calls[-1]
    assert "1. Section 1" not in prompt and "2. Section 2" in prompt and "3. Section 3" in prompt
    pack = study_store.pack_for(conn, row["sha256"], window.analysis.provider.name)
    assert {question.section for question in pack.questions} == {2, 3}   # the lecture's own numbers
    assert "Leave out the course's organisation" in study.pack_instructions("en", ["summary"])
    window.close()


def test_a_question_on_another_part_goes_to_the_nearest_one():
    data = {"questions": [{"section": 1, "kind": "flashcard", "question_fr": "Q ?", "answer_fr": "R"}]}
    assert study.check_pack(data, section_count=4, numbers=[3, 4]).questions[0].section == 3


def test_the_questions_of_a_part_not_for_studying_are_hidden():
    conn = db.connect(":memory:")
    web = add_subject(conn, "Web")
    lecture = add_document(conn, web, "C1.html", "cours", [30, 20])
    text = "Sections of the lecture:\n1. Section 1\n2. Section 2"
    study_store.save_pack(conn, "C1.html", study.check_pack(fake_pack(text, False), section_count=2), "fake", "fake")
    practice_store.sync(conn)
    assert len(practice_store.cards(conn, "fake")) == 4
    first, second = study_store.sections_of(conn, lecture)
    study_store.set_for_study(conn, first["id"], False)               # made before O4, on the teacher's part
    left = practice_store.cards(conn, "fake")
    assert len(left) == 2 and {card.section_id for card in left} == {second["id"]}
    assert planner.question_counts(conn, web, "fake") == {lecture: 2}
    study_store.set_for_study(conn, first["id"], True)                # "For studying" again: they come back
    assert len(practice_store.cards(conn, "fake")) == 4


OTHER = analysis.Studies.of({"school": "", "material_language": "German", "student_language": "Turkish"})


def test_the_instructions_follow_the_settings():
    day = date(2026, 11, 22)
    default = analysis.instructions(day, "en")
    assert analysis.Studies.of({}) == analysis.Studies() and analysis.Studies.of(None).heia
    assert "French course material from HEIA-FR (an engineering school in Fribourg, Switzerland)" in default
    assert "autumn semester" in default and "first language is Arabic" in study.pack_instructions("en")
    other = analysis.instructions(day, "en", OTHER)
    assert other.startswith("You read German course material and extract")
    assert "HEIA" not in other and "French" not in other and "semester runs" not in other
    assert "Write German titles correctly" in other and "of the German title" in other
    assert "French" not in json.dumps(analysis.answer_schema("en", OTHER))
    pack = study.pack_instructions("en", study.PARTS, ["en", "fr"], OTHER)
    assert "German course lecture, for one student whose first language is Turkish. The exams are in German." in pack
    assert "'Expliquer" not in pack and "most important German technical terms" in pack
    schema = study.pack_schema("en", study.PARTS, ["en", "fr"], OTHER)
    term, goal = schema["$defs"]["Term"]["properties"], schema["$defs"]["Goal"]["properties"]
    assert term["french"]["description"] == "A short explanation in French (one sentence)"   # a language you chose
    assert term["term_fr"]["description"].startswith("The German term") and "e.g." not in goal["text_fr"]["description"]
    for text in (study.explain_instructions("ar", OTHER), study.part_summary_instructions("en", OTHER)):
        assert "one section of a German course lecture" in text and "first language is Turkish" in text
        assert "French" not in text and "HEIA" not in text
    assert "a German course (a TP" in activity_todo.instructions("none", OTHER)
    assert "write in German ONE" in activity_todo.instructions("none", OTHER)
    assert "numbered German course title" in titles.instructions("ar", OTHER)


def test_the_three_fields_in_settings(qapp, tmp_path):
    conn = db.connect(":memory:")
    window = make_window(conn, tmp_path)
    page = window.settings_page
    assert window.analysis.studies() == analysis.Studies()             # nothing changes for the user
    type_in(field(page, "school"), "  EPFL  ")
    type_in(field(page, "material_language"), "English")
    type_in(field(page, "student_language"), "")                       # emptied: the default comes back
    assert field(page, "student_language").text() == "Arabic"
    assert on_disk(window)["ai"]["school"] == "EPFL" and window.config["ai"]["material_language"] == "English"
    assert window.analysis.studies() == analysis.Studies("EPFL", "English", "Arabic")   # at once, no restart
    type_in(field(page, "school"), "")                                 # no school named
    assert window.analysis.studies().school == "" and not page.restart_row.isVisibleTo(page)
    window.close()
