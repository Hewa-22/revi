"""V4 (Revi): the setup never holds the user's data or the docs. tools/build_installer.py checks the built folder and
the source file by file names, and refuses a file that holds this PC's user folder or the project's path (printing only
its name). These tests give it pretend folders; they never run PyInstaller or Inno Setup."""
import zipfile
from pathlib import Path, PurePosixPath

from tools import build_installer


def test_the_users_data_and_the_docs_are_refused_by_their_names():
    refused = ["config.json", "data/study.db", "data/app.log", "data/app.log.1", "data/app.lock",
               "data/backups/study-2026-11-30.db", "data/backups/config-2026-11-30.json", "config.broken-1.json",
               "STATUS.md", "docs/handoff/memory.txt", "Etudes/Analyse/chap1.pdf", "earlier copy.txt",
               "study.db.part", "D/study-app.bundle"]
    kept = ["Revi.exe", "_internal/app/ui/theme/theme.qss", "_internal/app/i18n/ar.json", "_internal/app/ui/revi.ico",
            "_internal/PySide6/Qt6Core.dll", "LICENSE.txt", "THIRD-PARTY.txt", "licenses/LGPL-3.0.txt",
            "app/study.py", "app/backup.py", "app/config.py"]
    assert [name for name in refused if not build_installer.refused_name(PurePosixPath(name))] == []
    assert [name for name in kept if build_installer.refused_name(PurePosixPath(name))] == []


def test_a_file_that_holds_the_users_folder_is_refused_with_its_name_only(tmp_path, capsys):
    home, project = Path("C:/Users/someone"), Path("C:/Users/someone/Projets/study-app")
    marks = build_installer.personal_marks(project, home)
    folder = tmp_path / "Revi"
    (folder / "_internal").mkdir(parents=True)
    (folder / "Revi.exe").write_bytes(b"MZ plain program")
    (folder / "_internal" / "a.pyc").write_bytes(b"x" + str(project / "app" / "a.py").encode("utf-16-le"))
    (folder / "_internal" / "b.txt").write_bytes(b"C:\\USERS\\SOMEONE\\AppData")
    (folder / "_internal" / "c.txt").write_bytes(b"a user named someone, in a sentence")
    found = build_installer.check_folder(folder, marks)
    assert found == ["_internal/a.pyc: holds this PC's user folder or the project's path",
                     "_internal/b.txt: holds this PC's user folder or the project's path"]
    assert "AppData" not in "".join(found) and capsys.readouterr().out == ""


def test_what_a_zip_packs_is_checked_too(tmp_path):
    marks = build_installer.personal_marks(Path("C:/p/study-app"), Path("C:/Users/someone"))
    folder = tmp_path / "Revi"
    folder.mkdir()
    with zipfile.ZipFile(folder / "base_library.zip", "w", zipfile.ZIP_DEFLATED) as packed:
        packed.writestr("os.pyc", b"plain")
        packed.writestr("mine.pyc", b"C:\\Users\\someone\\x.py")
    with zipfile.ZipFile(folder / "notes.zip", "w") as packed:
        packed.writestr("PLAN.md", "the user's words")
    assert build_installer.check_folder(folder, marks) == [
        "base_library.zip: packs the user's data, a doc or this PC's paths: mine.pyc",
        "notes.zip: packs the user's data, a doc or this PC's paths: PLAN.md"]


def test_the_source_file_is_checked_the_same_way(tmp_path):
    marks = build_installer.personal_marks(Path("C:/p/study-app"), Path("C:/Users/someone"))
    archive = tmp_path / "source.zip"
    with zipfile.ZipFile(archive, "w") as source:
        source.writestr("Revi-1.0.0-source/app/main.py", "print('hello')")
        source.writestr("Revi-1.0.0-source/HISTORY.md", "the user's words")
        source.writestr("Revi-1.0.0-source/app/x.py", "PATH = 'C:/Users/someone/Documents'")
    assert build_installer.check_zip(archive, marks) == [
        "Revi-1.0.0-source/HISTORY.md: the user's data or a doc",
        "Revi-1.0.0-source/app/x.py: holds this PC's user folder or the project's path"]


def test_the_source_file_holds_the_programs_code_and_no_doc():
    assert "app" in build_installer.SOURCE and "LICENSE" in build_installer.SOURCE
    assert not [path for path in build_installer.SOURCE if path.endswith(".md") or path.startswith(("docs", "tests"))]


def test_qt_openssl_is_refused_and_pythons_own_must_be_there(tmp_path):
    """Point 36: Qt's OpenSSL copies (whatever PATH held) and its OpenSSL plugin never go in; Python's own, for https,
    must."""
    folder = tmp_path / "Revi"
    internal, tls = folder / "_internal", folder / "_internal" / "PySide6" / "plugins" / "tls"
    tls.mkdir(parents=True)
    for name in ("_ssl.pyd", "libssl-3.dll", "libcrypto-3.dll"):
        (internal / name).write_bytes(b"MZ")
    (tls / "qschannelbackend.dll").write_bytes(b"MZ")
    assert build_installer.check_openssl(folder) == []
    (internal / "libssl-3-x64.dll").write_bytes(b"MZ")
    (tls / "qopensslbackend.dll").write_bytes(b"MZ")
    (internal / "libssl-3.dll").unlink()
    assert build_installer.check_openssl(folder) == [
        "_internal/PySide6/plugins/tls/qopensslbackend.dll: Qt's OpenSSL, which Revi never uses",
        "_internal/libssl-3-x64.dll: Qt's OpenSSL, which Revi never uses",
        "_internal/libssl-3.dll: missing (Python's own OpenSSL, for https)"]
