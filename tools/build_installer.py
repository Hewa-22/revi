"""
V4 (Revi): builds the setup a classmate runs, in the project's dist folder (ignored by git):
  1. PyInstaller: Revi.exe, with its Python and Qt beside it, in dist\\Revi (packaging/revi.spec), and the licenses;
  2. the check of that folder: no file of the user's data or of the docs (by its name), and no file that holds this
     PC's user folder or the project's path (only such files' names are printed, never what they hold);
  3. the source code's file, dist\\Revi-<version>-source.zip (AGPL-3.0: the program's code from git, never the data or
     the docs), checked the same way;
  4. Inno Setup: dist\\Revi-setup-<version>.exe (packaging/revi.iss).
41m: a folder with no git history (the source file unpacked) builds too, without git's steps: no check of
uncommitted changes, and no new source file (the one it came from is that setup's source).
It installs nothing and starts nothing it built. The tests never run it. From the project folder:
    .venv\\Scripts\\python -m tools.build_installer
"""
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath

PROJECT = Path(__file__).resolve().parent.parent
DIST = PROJECT / "dist"
BUILD = PROJECT / "build"
NAME = "Revi"
# Inno Setup 7, installed for this user (2026-12-01), or for all users.
ISCC_PLACES = [Path(os.environ.get(variable, "")).joinpath(*parts) for variable, parts in (
    ("LOCALAPPDATA", ("Programs", "Inno Setup 7", "ISCC.exe")),
    ("ProgramFiles", ("Inno Setup 7", "ISCC.exe")),
    ("ProgramFiles(x86)", ("Inno Setup 7", "ISCC.exe")))]
# The program's source code in the source file (what builds it and runs it): never the docs, the tests or the data.
SOURCE = ("app", "main.py", "packaging", "requirements.txt", "LICENSE", "tools/__init__.py", "tools/build_installer.py",
          "tools/make_icon.py")
# The licenses that go beside Revi.exe.
LICENSES = (("LICENSE", "LICENSE.txt"), ("packaging/THIRD-PARTY.txt", "THIRD-PARTY.txt"),
            ("packaging/licenses/LGPL-3.0.txt", "licenses/LGPL-3.0.txt"))
# What the setup and the source file never hold: the user's data (config.json with the calendar's key, the database
# and its copies, the log, the lock, the installer's note) and the docs (they quote the user).
REFUSED_NAMES = {"config.json", "config.json.part", "app.log", "app.lock", "earlier copy.txt", "study.db"}
REFUSED_STARTS = ("config-", "config.broken", "app.log.", "study-")
REFUSED_ENDS = (".md", ".bundle", ".db", ".db-journal", ".db-wal", ".part", ".ics")
REFUSED_FOLDERS = {"backups", "etudes", "docs", "handoff", "samples", ".git", ".venv", "claude_cwd", "codex_cwd",
                   "dry_run"}
# Point 36: Qt's OpenSSL copies (whatever PATH held when building) and its OpenSSL plugin never go in
# (packaging/revi.spec); Python's own OpenSSL, for requests' https, must.
QT_OPENSSL = re.compile(r"(libssl|libcrypto)-.+-x64\.dll|qopensslbackend\.dll", re.IGNORECASE)
PYTHON_SSL = ("_ssl.pyd", "libssl-3.dll", "libcrypto-3.dll")


def refused_name(relative: PurePosixPath) -> str:
    """Why this file may not be in the setup ("" when it may)."""
    name = relative.name.lower()
    folders = {part.lower() for part in relative.parts[:-1]}
    if name in REFUSED_NAMES or name.startswith(REFUSED_STARTS) or name.endswith(REFUSED_ENDS):
        return "the user's data or a doc"
    if folders & REFUSED_FOLDERS:
        return "a folder of the user's data or of the docs"
    return ""


def personal_marks(project: Path = PROJECT, home: Path | None = None) -> list[bytes]:
    """What would show this PC's user or the project folder inside a file: their paths (and the user's folder name),
    as UTF-8 and as Windows' UTF-16 text, as written, in small and in capital letters."""
    home = home or Path.home()
    texts = {str(project), project.as_posix(), str(home), home.as_posix(), f"\\{home.name}\\", f"/{home.name}/"}
    marks = set()
    for text in texts:
        for form in (text, text.lower(), text.upper()):
            marks.add(form.encode("utf-8"))
            marks.add(form.encode("utf-16-le"))
    return sorted(marks)


def holds(data: bytes, marks: list[bytes]) -> bool:
    return any(mark in data for mark in marks)


def packed(path: Path):
    """What is packed and compressed inside a file: a zip's entries (name, bytes, True: a file's name), or the parts
    PyInstaller put into the program (its Python modules: their names are a module's, False)."""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            for entry in archive.infolist():
                if not entry.is_dir():
                    yield entry.filename, archive.read(entry), True
        return
    if path.suffix.lower() != ".exe":
        return
    from PyInstaller.archive.readers import PKG_ITEM_PYZ, CArchiveReader

    try:
        package = CArchiveReader(str(path))
    except Exception:   # not a program PyInstaller made (Qt's own QtWebEngineProcess.exe)
        return
    for name, entry in package.toc.items():
        if entry[-1] != PKG_ITEM_PYZ:
            yield name, package.extract(name), False
            continue
        modules = package.open_embedded_archive(name)
        for module in modules.toc:
            data = modules.extract(module, raw=True)
            if data:
                yield f"{name}/{module}", data, False


def check_folder(folder: Path, marks: list[bytes]) -> list[str]:
    """The files of the built folder that may not go into the setup, with why (names only; also what is packed inside
    a program or a zip)."""
    found = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        relative = PurePosixPath(path.relative_to(folder).as_posix())
        why = refused_name(relative) or ("holds this PC's user folder or the project's path"
                                         if holds(path.read_bytes(), marks) else "")
        if not why:
            inside = [name for name, data, file in packed(path)
                      if (file and refused_name(PurePosixPath(name))) or holds(data, marks)]
            if inside:
                why = f"packs the user's data, a doc or this PC's paths: {', '.join(inside[:5])}"
        if why:
            found.append(f"{relative}: {why}")
    return found


def check_openssl(folder: Path) -> list[str]:
    """Point 36: what is wrong with the built folder's OpenSSL: a copy of Qt's in it, or Python's own missing."""
    names = {path.relative_to(folder).as_posix(): path.name.lower() for path in folder.rglob("*") if path.is_file()}
    found = [f"{relative}: Qt's OpenSSL, which Revi never uses" for relative, name in sorted(names.items())
             if QT_OPENSSL.fullmatch(name)]
    found += [f"_internal/{name}: missing (Python's own OpenSSL, for https)" for name in PYTHON_SSL
              if f"_internal/{name}" not in names]
    return found


def check_zip(archive: Path, marks: list[bytes]) -> list[str]:
    """The same check for the source file's entries."""
    found = []
    with zipfile.ZipFile(archive) as source:
        for entry in source.infolist():
            if entry.is_dir():
                continue
            relative = PurePosixPath(entry.filename)
            why = refused_name(relative) or ("holds this PC's user folder or the project's path"
                                             if holds(source.read(entry), marks) else "")
            if why:
                found.append(f"{relative}: {why}")
    return found


def with_git(project: Path = PROJECT) -> bool:
    return (project / ".git").exists()


def version() -> str:
    sys.path.insert(0, str(PROJECT))
    from app import VERSION

    return VERSION


def run(command: list[str], what: str) -> None:
    print(f"... {what}", flush=True)
    result = subprocess.run(command, cwd=PROJECT)
    if result.returncode != 0:
        raise SystemExit(f"{what} failed (exit code {result.returncode})")


def size(path: Path) -> str:
    total = sum(item.stat().st_size for item in path.rglob("*") if item.is_file()) if path.is_dir() else \
        path.stat().st_size
    return f"{total / 1_000_000:.1f} MB"


def main() -> int:
    number = version()
    iscc = next((place for place in ISCC_PLACES if place.is_file()), None)
    if iscc is None:
        raise SystemExit("Inno Setup 7 (ISCC.exe) was not found")
    git = with_git()
    changed = git and subprocess.run(["git", "status", "--porcelain", "--", *SOURCE], cwd=PROJECT,
                                     capture_output=True, text=True, check=True).stdout.strip()
    if changed:
        raise SystemExit("The program's code has changes that are not committed: commit them first, so that the "
                         "source file is the code of the setup.")
    program = DIST / NAME
    for old in (program, BUILD / "revi"):
        if old.exists():
            shutil.rmtree(old)   # only what this tool built before
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN", "--distpath",
         str(DIST), "--workpath", str(BUILD), str(PROJECT / "packaging" / "revi.spec")], "PyInstaller")
    for source, target in LICENSES:
        (program / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT / source, program / target)
    marks = personal_marks()
    found = check_folder(program, marks)
    if found:
        raise SystemExit("The built folder holds files that may not be shared:\n  " + "\n  ".join(found))
    found = check_openssl(program)
    if found:
        raise SystemExit("The built folder's OpenSSL is not as it should be:\n  " + "\n  ".join(found))
    print(f"The built folder: {sum(1 for item in program.rglob('*') if item.is_file())} files, {size(program)}; "
          "none of the user's data or the docs, by their names; no file holds this PC's user folder or the "
          "project's path; no OpenSSL of Qt's, Python's own for https.")
    if git:
        archive = DIST / f"{NAME}-{number}-source.zip"
        archive.unlink(missing_ok=True)
        run(["git", "archive", "--format=zip", f"--prefix={NAME}-{number}-source/", "-o", str(archive), "HEAD",
             *SOURCE], "the source code's file")
        found = check_zip(archive, marks)
        if found:
            archive.unlink()
            raise SystemExit("The source file holds files that may not be shared:\n  " + "\n  ".join(found))
        print(f"The source file: {archive.name}, {size(archive)}; checked the same way.")
    else:
        print("No git history here: no new source file (the source file this folder came from is the setup's).")
    setup = DIST / f"{NAME}-setup-{number}.exe"
    setup.unlink(missing_ok=True)
    run([str(iscc), "/Q", f"/DAppVersion={number}", f"/DSourceDir={program}", f"/DOutputDir={DIST}",
         str(PROJECT / "packaging" / "revi.iss")], "Inno Setup")
    print(f"The setup: {setup}, {size(setup)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
