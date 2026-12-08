"""Checks for Stage 12a: the study plan's rules (the days, the blocks, the work and its dates, the
priorities) and the command that prints the plan. Every test uses a pretend day: Monday 16
November 2026, unless it says otherwise."""
import hashlib
from datetime import date, time, timedelta

from app import db, planner
from tools import show_plan

MONDAY = date(2026, 11, 16)
EVENING = time(18, 0)


def hm(text: str) -> int:
    return planner.minutes_of(text)


def add_subject(conn, name: str) -> int:
    return conn.execute("INSERT INTO subjects (name, color) VALUES (?, 0)", (name,)).lastrowid


def add_document(conn, subject_id: int, rel_path: str, kind: str, minutes: list[int],
                 found: date = date(2026, 11, 10)) -> int:
    """A file of a subject with its sections (their estimated minutes). `rel_path` is below the
    subject's folder: "a01/cours.pdf" puts it in week A01."""
    subject = conn.execute("SELECT name FROM subjects WHERE id = ?", (subject_id,)).fetchone()["name"]
    stamp = f"{found.isoformat()}T08:00:00"
    file_id = conn.execute(
        """INSERT INTO files (subject_id, rel_path, size, mtime_ns, sha256, event, event_at, first_seen,
                              document_type, ai_name)
           VALUES (?, ?, 1, 1, ?, 'new', ?, ?, ?, ?)""",
        (subject_id, f"{subject}/{rel_path}", rel_path, stamp, stamp, kind, rel_path),
    ).lastrowid
    for position, value in enumerate(minutes, start=1):
        conn.execute("INSERT INTO sections (file_id, position, title_fr, est_minutes) VALUES (?, ?, ?, ?)",
                     (file_id, position, f"Section {position}", value))
    return file_id


def add_date(conn, file_id: int, kind: str, due: date, title: str, quote: str = "", done: bool = False) -> None:
    conn.execute("INSERT INTO deadlines (file_id, title_fr, kind, due_date, source_quote, done) VALUES (?, ?, ?, ?, ?, ?)",
                 (file_id, title, kind, due.isoformat(), quote, int(done)))


def plan(conn, today: date = MONDAY, now: time | None = EVENING, days: int = 7, config: dict | None = None):
    return planner.make_plan(conn, config, today, now, days)


def blocks_on(result: planner.Plan, day: date) -> list:
    return [block for block in result.blocks if block.day == day]


# ----- the days and their blocks -----

def test_a_weekday_evening_has_two_blocks():
    settings = planner.make_settings()
    assert planner.block_times(settings, settings.days["mon"]) == [(hm("19:15"), hm("20:05")), (hm("20:15"), hm("21:05"))]


def test_a_weekend_day_is_spread_around_the_meals():
    settings = planner.make_settings()
    times = planner.block_times(settings, settings.days["sat"])
    assert [planner.clock(start) for start, _ in times] == ["10:15", "13:45", "14:45", "16:05", "19:45"]
    for start, end in times:
        for meal_start, meal_end in settings.days["sat"].meals:
            assert end <= meal_start or start >= meal_end


def test_no_plan_fills_a_whole_free_slot():
    # The "Works when" of 12a: so much late work that every block is used, for 60 days with
    # weekends, public holidays and a study vacation.
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "cours.pdf", "cours", [50] * 250, found=date(2026, 10, 1))
    planner.add_vacation(conn, date(2026, 12, 21), date(2027, 1, 3), "study")
    result = plan(conn, now=None, days=60)
    settings = planner.make_settings()
    calendar = planner.Calendar.from_db(conn, settings)
    full_days = 0
    for day in result.days:
        rule = calendar.day(day.day).rule
        blocks = blocks_on(result, day.day)
        assert len(blocks) <= (rule.max_blocks if rule else 0)
        for block in blocks:
            slot = next(slot for slot in planner.free_slots(rule) if slot[0] <= block.start and block.end <= slot[1])
            assert block.start - slot[0] >= settings.margin_before
            assert slot[1] - block.end >= settings.margin_after
        full_days += bool(rule) and len(blocks) == rule.max_blocks
    assert full_days == 60
    study = [day for day in result.days if day.kind == "study"]
    assert len(study) == 14 and all(len(blocks_on(result, day.day)) == 5 for day in study)


def test_the_public_holidays_of_fribourg():
    calendar = planner.Calendar(planner.make_settings())
    for day, name in [(date(2026, 12, 8), "Immaculée Conception"), (date(2027, 5, 27), "Fête-Dieu"),
                      (date(2027, 5, 6), "Ascension"), (date(2027, 3, 29), "Lundi de Pâques")]:
        found = calendar.day(day)
        assert (found.kind, found.name) == ("holiday", name)
        assert len(planner.block_times(calendar.settings, found.rule)) == 5
    assert calendar.day(MONDAY).kind == "normal"
    # The 4 days the library misses come from a setting, so they can be removed.
    library_only = planner.Calendar(planner.make_settings({"planner": {"extra_holidays": []}}))
    assert library_only.day(date(2026, 12, 8)).kind == "normal"


def test_days_off_and_vacations():
    conn = db.connect(":memory:")
    settings = planner.make_settings()
    planner.set_day_off(conn, MONDAY, True)
    planner.add_vacation(conn, date(2026, 11, 18), date(2026, 11, 17), "rest", "Short break")
    planner.add_vacation(conn, date(2026, 11, 19), date(2026, 11, 20), "study")
    calendar = planner.Calendar.from_db(conn, settings)
    kinds = [calendar.day(MONDAY + timedelta(days=offset)).kind for offset in range(6)]
    assert kinds == ["off", "rest", "rest", "study", "study", "normal"]
    assert calendar.day(MONDAY + timedelta(days=1)).name == "Short break"
    assert planner.block_times(settings, calendar.day(MONDAY).rule) == []
    planner.set_day_off(conn, MONDAY, False)
    assert planner.Calendar.from_db(conn, settings).day(MONDAY).kind == "normal"


def test_the_settings_come_from_config_json():
    settings = planner.make_settings({"planner": {"days": {"mon": {"free": ["18:00", "22:00"]}, "tue": "nonsense"},
                                                  "block_minutes": "x"}})
    assert settings.days["mon"].free == (hm("18:00"), hm("22:00"))
    assert settings.days["mon"].max_blocks == 2
    assert settings.days["tue"].free == (hm("19:00"), hm("22:00"))
    assert settings.block == 50


# ----- the work and the date it aims at -----

def test_what_an_exam_covers():
    labels = ["A01", "A02", "A03", "A04", "A10"]
    assert planner.covered_units("Examen écrit (semaines A01 à A04)", labels) == {"A01", "A02", "A03", "A04"}
    assert planner.covered_units("QCM sur le cours A03", labels) == {"A03"}
    assert planner.covered_units("Examen A01-A02 et a10", labels) == {"A01", "A02", "A10"}
    assert planner.covered_units("Examen écrit", labels) == set()
    # Found in part 12b on the real data: the last week of the range waits for its analysis.
    assert planner.covered_units("Examen écrit (semaines A01 à A09)", labels) == {"A01", "A02", "A03", "A04"}


def course_with_weeks(conn) -> tuple[int, dict]:
    """A subject with weeks A01 to A03: a lecture and a TP in each."""
    subject = add_subject(conn, "Web")
    files = {}
    for week in ("a01", "a02", "a03"):
        files[week] = add_document(conn, subject, f"{week}/cours.html", "cours", [30, 30])
        files[week + "-tp"] = add_document(conn, subject, f"{week}/tp/index.html", "tp", [60])
    return subject, files


def aims(conn, today: date = MONDAY) -> dict[str, tuple]:
    settings = planner.make_settings()
    return {work.row["rel_path"]: (work.aim, work.aim_title, work.keep_up)
            for work in planner.all_work(conn, settings, today)}


def test_lectures_aim_at_the_exam_that_covers_them():
    conn = db.connect(":memory:")
    _, files = course_with_weeks(conn)
    exam_day = date(2026, 11, 30)
    add_date(conn, files["a01"], "examen", exam_day, "Examen écrit (semaines A01 à A02)")
    add_date(conn, files["a01"], "test", date(2026, 11, 19), "QCM", "QCM sur le cours A02 jeudi")
    found = aims(conn)
    assert found["Web/a01/cours.html"] == (exam_day, "Examen écrit (semaines A01 à A02)", False)
    assert found["Web/a02/cours.html"] == (date(2026, 11, 19), "QCM", False)
    # A03 is in no exam: keep up, 7 days after the app found it.
    assert found["Web/a03/cours.html"] == (date(2026, 11, 17), "", True)


def test_an_exam_that_names_no_week_covers_every_lecture_found_before_it():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    first = add_document(conn, subject, "C1.pdf", "cours", [40])
    add_document(conn, subject, "C2.pdf", "cours", [40], found=date(2026, 12, 20))
    add_date(conn, first, "examen", date(2026, 12, 15), "Examen écrit")
    found = aims(conn)
    assert found["Analyse/C1.pdf"][:2] == (date(2026, 12, 15), "Examen écrit")
    assert found["Analyse/C2.pdf"][2] is True  # found after the exam


def test_a_tp_aims_at_its_hand_in():
    conn = db.connect(":memory:")
    _, files = course_with_weeks(conn)
    add_date(conn, files["a01-tp"], "rendu", date(2026, 11, 20), "Rendu du TP01")
    add_date(conn, files["a02-tp"], "rendu", date(2026, 11, 21), "Rendu du TP02", done=True)
    add_date(conn, files["a03-tp"], "rendu", date(2026, 11, 2), "Rendu du TP03")
    found = aims(conn)
    assert found["Web/a01/tp/index.html"] == (date(2026, 11, 20), "Rendu du TP01", False)
    # Handed in, or its date is over: no blocks.
    assert "Web/a02/tp/index.html" not in found
    assert "Web/a03/tp/index.html" not in found


def test_studied_sections_are_not_planned():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    file_id = add_document(conn, subject, "C1.pdf", "cours", [40, 30])
    first = conn.execute("SELECT id FROM sections WHERE file_id = ? ORDER BY position", (file_id,)).fetchone()["id"]
    conn.execute("UPDATE sections SET studied_at = '2026-11-15T10:00:00' WHERE id = ?", (first,))
    (work,) = planner.all_work(conn, planner.make_settings(), MONDAY)
    assert [(piece.number, piece.minutes) for piece in work.pieces] == [(2, 30)]


# ----- the priorities -----

def test_the_most_urgent_subject_takes_both_blocks():
    conn = db.connect(":memory:")
    alpha = add_subject(conn, "Alpha")
    add_document(conn, alpha, "C1.pdf", "cours", [50, 50], found=MONDAY)
    beta = add_subject(conn, "Beta")
    lecture = add_document(conn, beta, "C1.pdf", "cours", [50, 50, 50, 50])
    add_date(conn, lecture, "examen", date(2026, 11, 18), "Examen")
    result = plan(conn)
    for day in (MONDAY, MONDAY + timedelta(days=1)):
        assert [block.work.row["subject"] for block in blocks_on(result, day)] == ["Beta", "Beta"]
    assert result.late == []


def test_late_keep_up_work_never_pushes_a_hand_in_past_its_date():
    conn = db.connect(":memory:")
    big = add_subject(conn, "Big")
    add_document(conn, big, "C1.pdf", "cours", [50] * 40, found=date(2026, 11, 1))
    small = add_subject(conn, "Small")
    serie = add_document(conn, small, "serie3.pdf", "serie", [45, 45, 15], found=MONDAY)
    add_date(conn, serie, "rendu", date(2026, 11, 20), "Rendu de la série 3")
    result = plan(conn)
    placed = [block for block in result.blocks if block.work.row["subject"] == "Small"]
    assert placed and all(block.day < date(2026, 11, 20) for block in placed)
    assert sum(minutes for block in placed for _, _, minutes in block.pieces) == 105
    assert {work.row["subject"] for work in result.late} == {"Big"}


def test_work_for_an_exam_is_not_planned_on_or_after_its_day():
    # Found in part 12c on the real data: after an exam, its lectures took every block and
    # pushed a hand-in past its date.
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    lecture = add_document(conn, subject, "C1.pdf", "cours", [50] * 10)
    add_date(conn, lecture, "examen", date(2026, 11, 18), "Examen")
    serie = add_document(conn, subject, "serie.pdf", "serie", [50, 50])
    add_date(conn, serie, "rendu", date(2026, 11, 20), "Rendu")
    result = plan(conn)
    days = {title: {block.day for block in result.blocks for work, _, _ in block.pieces if work.aim_title == title}
            for title in ("Examen", "Rendu")}
    assert days["Examen"] and max(days["Examen"]) < date(2026, 11, 18)
    assert days["Rendu"] and max(days["Rendu"]) < date(2026, 11, 20)
    assert [work.aim_title for work in result.late] == ["Examen"]


def test_a_day_off_moves_its_blocks_to_the_next_days():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [50, 50, 50, 50])
    before = plan(conn)
    assert [block.work.row["subject"] for block in blocks_on(before, MONDAY)] == ["Analyse", "Analyse"]
    planner.set_day_off(conn, MONDAY, True)
    after = plan(conn)
    assert blocks_on(after, MONDAY) == []
    tuesday = blocks_on(after, MONDAY + timedelta(days=1))
    assert [piece.number for block in tuesday for _, piece, _ in block.pieces] == [1, 2]


def test_blocks_of_today_that_began_are_left_out():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [50, 50, 50])
    result = plan(conn, now=time(19, 30))
    assert [planner.clock(block.start) for block in blocks_on(result, MONDAY)] == ["20:15"]


def test_a_subject_out_of_the_plan_gets_no_blocks():
    conn = db.connect(":memory:")
    subject = add_subject(conn, "example")
    add_document(conn, subject, "C1.pdf", "cours", [50, 50])
    assert plan(conn).blocks
    planner.set_in_plan(conn, subject, False)
    assert plan(conn).blocks == []


# ----- the command -----

def test_show_plan_prints_the_plan_and_changes_nothing(tmp_path, capsys):
    path = tmp_path / "study.db"
    conn = db.connect(path)
    subject = add_subject(conn, "Analyse")
    add_document(conn, subject, "C1.pdf", "cours", [50, 50, 50])
    conn.commit()
    conn.close()
    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
    code = show_plan.main(["--today", "2026-11-16", "--now", "18:00", "--days", "2"],
                          config_path=tmp_path / "config.json", db_path=path)
    printed = capsys.readouterr().out
    assert code == 0
    assert "Mon 16 Nov" in printed and "19:15-20:05  Analyse: C1.pdf, section 1" in printed
    assert "Tue 17 Nov" in printed and "20:15-21:05" in printed
    assert hashlib.sha256(path.read_bytes()).hexdigest() == fingerprint
    assert not (tmp_path / "config.json").exists()
