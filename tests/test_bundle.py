"""P21: the copy of the whole git history (tools/bundle.py), made on a small repository of the test's own."""
import subprocess

import pytest

from tools import bundle


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args], cwd=cwd,
                   check=True, capture_output=True)


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    git("init", "-q", "-b", "master", cwd=root)
    (root / "notes.txt").write_text("first\n", encoding="utf-8")
    git("add", "notes.txt", cwd=root)
    git("commit", "-q", "-m", "First", cwd=root)
    git("branch", "stage-1", cwd=root)
    return root


def test_the_bundle_holds_every_branch_and_can_be_cloned(repository, tmp_path):
    folder = tmp_path / "backup"
    target = bundle.make(folder, root=repository)
    assert target == folder / bundle.NAME and target.exists()
    assert not (folder / (bundle.NAME + ".part")).exists()
    heads = subprocess.run(["git", "bundle", "list-heads", str(target)], capture_output=True, text=True,
                           check=True).stdout
    assert "refs/heads/master" in heads and "refs/heads/stage-1" in heads
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(target), str(clone)], check=True, capture_output=True)
    assert (clone / "notes.txt").read_text(encoding="utf-8") == "first\n"


def test_a_new_bundle_takes_the_place_of_the_old_one(repository, tmp_path):
    folder = tmp_path / "backup"
    bundle.make(folder, root=repository)
    (repository / "notes.txt").write_text("second\n", encoding="utf-8")
    git("commit", "-q", "-am", "Second", cwd=repository)
    target = bundle.make(folder, root=repository)
    assert [path.name for path in folder.iterdir()] == [bundle.NAME]
    log = subprocess.run(["git", "bundle", "list-heads", str(target)], capture_output=True, text=True, check=True)
    head = subprocess.run(["git", "rev-parse", "master"], cwd=repository, capture_output=True, text=True, check=True)
    assert head.stdout.strip() in log.stdout


def test_a_folder_inside_the_project_or_not_a_full_path_is_refused(repository, tmp_path):
    assert bundle.refused(repository / "backup", root=repository)
    assert bundle.refused(repository, root=repository)
    assert bundle.refused(bundle.Path("backup"), root=repository)
    assert bundle.refused(tmp_path / "backup", root=repository) == ""
    with pytest.raises(ValueError):
        bundle.make(repository / "backup", root=repository)
    assert not (repository / "backup").exists()


def test_the_folder_is_kept_in_the_repository_settings(repository, tmp_path):
    assert bundle.saved_folder(repository) is None
    git("config", "--local", bundle.SETTING, str(tmp_path / "my backup"), cwd=repository)
    assert bundle.saved_folder(repository) == tmp_path / "my backup"
