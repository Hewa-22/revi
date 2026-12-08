"""Checks for the analysis logic: schema, instructions, jobs, checking answers (with the pretend AI)."""
import json
from datetime import date

import pytest

from app import analysis, scanner
from app.ai.fake import FakeProvider
from app.ai.provider import BadAnswer, NotAvailable
from app.analysis import FileToAnalyze, Job


def test_schema_with_and_without_translation():
    with_translation = analysis.answer_schema("en")
    section = with_translation["$defs"]["Section"]
    assert "title_translated" in section["required"]
    assert set(with_translation["required"]) == set(analysis.LIST_NAMES)
    # pydantic's "title" labels are removed (fewer tokens).
    assert '"title":' not in json.dumps(with_translation)

    without = json.dumps(analysis.answer_schema("none"))
    assert "_translated" not in without
    assert "title_fr" in without


@pytest.mark.parametrize("today, year", [(date(2026, 11, 7), "2026-27"), (date(2027, 3, 1), "2026-27"),
                                         (date(2027, 8, 20), "2027-28")])
def test_academic_year(today, year):
    assert analysis.academic_year(today) == year


def test_instructions_give_the_date_and_the_translation():
    english = analysis.instructions(date(2026, 11, 7), "en")
    assert "Saturday 2026-11-07" in english and "2026-27" in english
    assert "English translation" in english
    assert "Arabic translation" in analysis.instructions(date(2026, 11, 7), "ar")
    assert "_translated" not in analysis.instructions(date(2026, 11, 7), "none")


def page(file_id, subject="Info", chars=1000, name=None):
    return FileToAnalyze(file_id, f"{subject}/Site web/{name or file_id}.html", "h", subject, chars, f"https://s.ch/{file_id}")


def test_small_pages_are_grouped_by_subject_and_long_files_alone():
    files = [page(1), page(2), page(3, subject="Physique"), page(4, chars=50_000),
             FileToAnalyze(5, "Info/cours.pdf", "h", "Info", 400_000)]
    jobs = analysis.plan_jobs(files, max_chars=150_000)
    groups = sorted(sorted(file.file_id for file in job.files) for job in jobs)
    assert groups == [[1, 2], [3], [4], [5]]
    pdf_job = next(job for job in jobs if job.files[0].file_id == 5)
    assert pdf_job.calls == 3  # 400 000 characters in parts of 150 000

    many = [page(number) for number in range(1, 46)]
    sizes = [len(job.files) for job in analysis.plan_jobs(many, max_chars=150_000)]
    assert sizes == [20, 20, 5]  # at most 20 sources per call


def test_long_text_is_cut_at_page_boundaries():
    text = "\n".join(f"=== Page {number} ===\n" + "mot " * 50 for number in range(1, 11))
    parts = analysis.split_text(text, max_chars=600)
    assert len(parts) > 1
    assert "".join(parts) == text
    assert all(len(part) <= 600 for part in parts)
    assert all(part.startswith("=== Page") for part in parts)
    assert analysis.split_text("short", 600) == ["short"]


def answer_data(**lists):
    data = {name: [] for name in analysis.LIST_NAMES}
    data.update(lists)
    return data


def test_check_answer_tidies_up_and_drops_invented_dates():
    data = answer_data(
        documents=[{"source": 1, "document_type": "cours", "display_title_fr": "  Cours 1\n– Limites "}],
        sections=[{"source": 1, "title_fr": "Limites", "est_minutes": 0, "difficulty": 9, "start_page": 5,
                   "end_page": 2, "keywords_en": ["limit", "Limit", "calculus"], "keywords_fr": []}],
        deadlines=[
            {"source": 1, "title_fr": "Examen", "kind": "examen", "date": "2027-01-26", "time": "8h15",
             "source_quote": "le 26 janvier", "confidence": "high"},
            {"source": 1, "title_fr": "Test", "kind": "test", "date": "bientôt", "source_quote": "", "confidence": "low"},
        ],
        grading_rules=[{"source": 1, "component": "Examen", "weight_percent": 150, "minimum_grade": 4}],
    )
    answer = analysis.check_answer(data)
    assert answer.documents[0].display_title_fr == "Cours 1 – Limites"
    section = answer.sections[0]
    assert (section.difficulty, section.est_minutes, section.start_page, section.end_page) == (5, 1, 2, 5)
    assert section.keywords_en == ["limit", "calculus"]
    assert [d.title_fr for d in answer.deadlines] == ["Examen"]  # "bientôt" is not a date
    assert answer.deadlines[0].time == ""                        # "8h15" is not HH:MM
    assert answer.grading_rules[0].weight_percent is None and answer.grading_rules[0].minimum_grade == 4

    with pytest.raises(BadAnswer):
        analysis.check_answer({"documents": "not a list"})


def test_answers_are_shared_out_by_source_and_parts_merged():
    answer = analysis.check_answer(answer_data(
        documents=[{"source": 1, "document_type": "tp", "display_title_fr": "TP 1"},
                   {"source": 2, "document_type": "tp", "display_title_fr": "TP 2"}],
        sections=[{"source": 2, "title_fr": "Partie A", "est_minutes": 20, "difficulty": 2,
                   "keywords_en": [], "keywords_fr": []},
                  {"source": 7, "title_fr": "Inconnue", "est_minutes": 20, "difficulty": 2,
                   "keywords_en": [], "keywords_fr": []}],
    ))
    shared = analysis.split_by_source(answer, [1, 2])
    assert shared[1].documents[0].display_title_fr == "TP 1" and not shared[1].sections
    assert [s.title_fr for s in shared[2].sections] == ["Partie A"]  # source 7 does not exist: dropped
    assert shared[2].sections[0].source == 1

    deadline = {"source": 1, "title_fr": "Examen", "kind": "examen", "date": "2027-01-26",
                "source_quote": "x", "confidence": "high"}
    part_1 = analysis.check_answer(answer_data(
        documents=[{"source": 1, "document_type": "cours", "display_title_fr": "Cours 4"}], deadlines=[deadline]))
    part_2 = analysis.check_answer(answer_data(
        documents=[{"source": 1, "document_type": "cours", "display_title_fr": "Suite"}], deadlines=[deadline]))
    merged = analysis.merge_parts([part_1, part_2])
    assert [d.display_title_fr for d in merged.documents] == ["Cours 4"]  # the first part names it
    assert len(merged.deadlines) == 1                                     # no double


@pytest.fixture
def two_pages(tmp_path):
    """Two small saved web pages of one subject, ready to be analyzed."""
    files = []
    for number, heading in ((1, "Échéances"), (2, "Travaux pratiques")):
        path = tmp_path / "Info" / "Site web" / f"p{number}.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"<h1>{heading}</h1><p>Rendu le 12.12.2026 à minuit.</p>", encoding="utf-8")
        files.append(FileToAnalyze(number, f"Info/Site web/p{number}.html", scanner.file_hash(path), "Info", 80,
                                   f"https://s.ch/p{number}"))
    return files


def run(job, provider, etudes):
    """C1e: as the app does it (analysis_control's ReadThread, then AnalysisThread)."""
    calls = []
    outcome = analysis.send_job(analysis.prepare_job(job, etudes), provider, "RULES", analysis.answer_schema("en"),
                                calls.append)
    return outcome, calls


def test_a_group_of_pages_is_one_call_and_each_page_gets_its_answer(tmp_path, two_pages):
    provider = FakeProvider()
    outcome, calls = run(Job(two_pages, 1), provider, tmp_path)
    assert len(provider.calls) == 1
    sent = provider.calls[0]
    assert "=== Source 1 | Web page: https://s.ch/p1 ===" in sent and "=== Source 2 | Web page: https://s.ch/p2 ===" in sent
    assert outcome.answers[1].documents[0].display_title_fr == "[fake] Échéances"
    assert outcome.answers[2].documents[0].display_title_fr == "[fake] Travaux pratiques"
    assert outcome.answers[1].deadlines[0].date == "2026-12-12"
    assert [call.outcome for call in calls] == ["ok"] and calls[0].files == 2


def test_a_changed_file_is_not_sent(tmp_path, two_pages):
    (tmp_path / two_pages[0].rel_path).write_text("<h1>Nouveau</h1>", encoding="utf-8")
    provider = FakeProvider()
    outcome, _calls = run(Job(two_pages[:1], 1), provider, tmp_path)
    assert provider.calls == [] and outcome.changed == [1]


def test_a_long_file_is_sent_in_parts(tmp_path):
    path = tmp_path / "Info" / "long.html"
    path.parent.mkdir(parents=True)
    path.write_text("".join(f"<h2>Chapitre {n}</h2><p>{'texte ' * 60}</p>" for n in range(1, 9)), encoding="utf-8")
    file = FileToAnalyze(1, "Info/long.html", scanner.file_hash(path), "Info", 3000)
    provider = FakeProvider(max_chars_per_call=900)
    outcome, calls = run(Job([file], 4), provider, tmp_path)
    assert len(provider.calls) > 1 and "(part 1 of" in provider.calls[0]
    assert len(calls) == len(provider.calls)
    titles = [section.title_fr for section in outcome.answers[1].sections]
    assert "Chapitre 1" in titles and "Chapitre 8" in titles


def test_not_available_and_bad_answer(tmp_path, two_pages):
    provider = FakeProvider()
    provider.fail_next = NotAvailable("limit")
    outcome, calls = run(Job(two_pages, 1), provider, tmp_path)
    assert outcome.not_available.reason == "limit" and not outcome.answers and not outcome.failed
    assert calls[0].outcome == "not_available"

    provider.fail_next = BadAnswer("nonsense", tokens_in=50)
    outcome, calls = run(Job(two_pages, 1), provider, tmp_path)
    assert set(outcome.failed) == {1, 2} and calls[0].outcome == "bad_answer" and calls[0].tokens_in == 50
