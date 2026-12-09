"""
P21 (2026-11-25): the whole history of the project (every branch and commit) as one file, `study-app.bundle`, in a
folder outside the project. Made again after each merge into master. The folder (the user's choice: D:\\Study app
backup) is kept in this repository's own git settings, so later runs need no argument. 41n: D: is a part of this
PC's only disk, so that copy does not outlive the disk: copy the file elsewhere too (a USB stick, a private cloud).
Restore: `git clone "<folder>\\study-app.bundle" study-app`.
Usage: .venv\\Scripts\\python -m tools.bundle [--folder "<folder>"]
"""
import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETTING = "study.bundleFolder"
NAME = "study-app.bundle"


def git(*args: str, cwd: Path = ROOT) -> str:
    """Run git; its error output is shown, never hidden."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8")
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed ({done.returncode}): {done.stderr.strip()}")
    return done.stdout.strip()


def saved_folder(root: Path = ROOT) -> Path | None:
    done = subprocess.run(["git", "config", "--local", "--get", SETTING], cwd=root, capture_output=True, text=True,
                          encoding="utf-8")
    return Path(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else None


def refused(folder: Path, root: Path = ROOT) -> str:
    """Why this folder cannot hold the bundle, or "": it must be a full path outside the project."""
    if not folder.is_absolute():
        return f"not a full path: {folder}"
    folder, root = folder.resolve(), root.resolve()
    if folder == root or root in folder.parents:
        return f"inside the project (git would see it): {folder}"
    return ""


def make(folder: Path, root: Path = ROOT) -> Path:
    """Write the bundle as ".part", check it, then put it in the place of the old one: never half a file."""
    problem = refused(folder, root)
    if problem:
        raise ValueError(problem)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / NAME
    part = folder / (NAME + ".part")
    part.unlink(missing_ok=True)
    git("bundle", "create", str(part), "--all", cwd=root)
    git("bundle", "verify", str(part), cwd=root)
    part.replace(target)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A copy of the whole git history in a folder outside the project.")
    parser.add_argument("--folder", help="where the bundle goes (kept for the next times)")
    options = parser.parse_args(argv)
    folder = Path(options.folder) if options.folder else saved_folder()
    if folder is None:
        print(f"No folder yet: give one with --folder (it is kept in git's setting {SETTING}).")
        return 2
    problem = refused(folder)
    if problem:
        print(f"Refused: {problem}")
        return 2
    target = make(folder)
    if options.folder:
        git("config", "--local", SETTING, str(folder))
    commits = git("rev-list", "--all", "--count")
    branches = git("for-each-ref", "--format=%(refname:short)", "refs/heads/").splitlines()
    print(f"{target}: {target.stat().st_size / 1_000_000:.1f} MB, {commits} commits, branches: {', '.join(branches)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
