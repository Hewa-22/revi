"""Checks for P7: the hidden check (tools/checks/hidden_start.py) empties its work folder, so it takes only a safe
one. Pretend folders only: no test touches the real project, course folder or home."""
from pathlib import Path

from tools.checks.work_folder import MARK, refused


def test_the_hidden_check_takes_only_a_safe_work_folder(tmp_path):
    home = tmp_path / "home"
    project, etudes = home / "Projets" / "study-app", home / "Documents" / "Etudes"
    for folder in (project / "data", etudes / "Analyse"):
        folder.mkdir(parents=True)

    def why(work: Path) -> str:
        return refused(work, project, etudes, home)

    assert "full path" in why(Path("data"))   # the script works in the project: "data" would be the real data
    for unsafe in (project, project / "data", etudes, etudes / "Analyse", home / "Documents", home, tmp_path):
        assert why(unsafe), unsafe
    work = tmp_path / "temp" / "check"
    assert why(work) == ""                    # a new folder
    work.mkdir(parents=True)
    assert why(work) == ""                    # an empty one
    (work / "notes.txt").write_text("mine", encoding="utf-8")
    assert "no earlier run" in why(work)      # someone's files
    (work / MARK).write_text("made by the check", encoding="utf-8")
    assert why(work) == ""                    # an earlier run's folder
    assert why(work / MARK) == "it is a file"
