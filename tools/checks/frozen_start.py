"""
V4 (Revi): the built program (dist\\Revi\\Revi.exe) started hidden, never installed: Qt's offscreen platform (no
window, no tray icon), its data folder and its shortcut folders in a work folder outside the project (LOCALAPPDATA and
APPDATA point there), a config.json made there from the defaults (not a first start: no welcome; the pretend AI, so
nothing is sent), and example course files (tools/make_samples.py), never the user's. It checks:
  1. "Revi.exe --read": a request on its standard input, its JSON answer (the reading program of a frozen copy); and
     "Revi.exe --check-web": the school account's web engine shows a page made in memory (no internet);
  2. the app itself, for SECONDS: its log (started, the search for files, no error), the database it made (the files
     measured, their text read by Revi.exe --read; a photo's text by Revi.exe --ocr), then it is stopped.
The work folder holds only made-up files: deleted afterwards (by hand, once looked at). 41n: a work folder that is
not safe is refused, as for hidden_start.py (tools/checks/work_folder.py): never one that is, holds or is inside the
project, the course folder or the installed Revi's data folder (%LOCALAPPDATA%\\Revi, whose config.json the check
would replace). Usage, from the project:
    .venv\\Scripts\\python tools\\checks\\frozen_start.py <work folder outside the project>
"""
import copy
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))
from app.config import DEFAULTS  # noqa: E402
from app.paths import home_of  # noqa: E402
from tools.checks.work_folder import MARK, refused  # noqa: E402

PROGRAM = PROJECT / "dist" / "Revi" / "Revi.exe"
SECONDS = 45
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HOME = home_of(True, os.environ)   # the installed Revi's data folder: only its course folder's name is read

work = Path(sys.argv[1])
saved = HOME / "config.json"
real_etudes = Path(json.loads(saved.read_text(encoding="utf-8")).get("etudes_folder", DEFAULTS["etudes_folder"])
                   if saved.exists() else DEFAULTS["etudes_folder"])
problem = refused(work, PROJECT, real_etudes, Path.home()) or refused(work, HOME, real_etudes, Path.home())
if not problem and ((work / "local" / "Revi").resolve() == HOME.resolve()
                    or (work / "Etudes").resolve() == real_etudes.resolve()):   # a link to the real folders
    problem = "its copies would be the real data or course folder"
if problem:
    raise SystemExit(f"refused work folder {work}: {problem}")
work = work.resolve()
assert PROGRAM.is_file(), f"build it first: {PROGRAM}"
work.mkdir(parents=True, exist_ok=True)
(work / MARK).write_text("made by tools/checks/frozen_start.py: a next run may use this folder again\n",
                         encoding="utf-8")
local, roaming, etudes = work / "local", work / "roaming", work / "Etudes"
home = local / "Revi"
for folder in (home / "data", roaming, etudes / "Exemple"):
    folder.mkdir(parents=True, exist_ok=True)
subprocess.run([sys.executable, str(PROJECT / "tools" / "make_samples.py"), str(etudes / "Exemple")], check=True,
               capture_output=True)
# Four of them: five new documents of a subject at once would open "Where are you in your subjects?" (F3), a question
# nobody answers here.
KEPT = {"C1.pdf", "scan_0001.pdf", "photo_tableau.png", "serie3 (1).docx"}
for sample in (etudes / "Exemple").iterdir():
    if sample.name not in KEPT:
        sample.unlink()
config = copy.deepcopy(DEFAULTS)
config["etudes_folder"] = etudes.as_posix()
config["ai"]["provider"] = "fake"
(home / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
environment = {**os.environ, "LOCALAPPDATA": str(local), "APPDATA": str(roaming), "QT_QPA_PLATFORM": "offscreen"}

# 1. The reading program.
pdf = next(etudes.rglob("*.pdf"))
answer = subprocess.run([str(PROGRAM), "--read"], input=json.dumps({"files": [str(pdf)]}).encode("utf-8"),
                        capture_output=True, env=environment, timeout=120, creationflags=NO_WINDOW)
lines = answer.stdout.decode("utf-8", errors="replace").strip().splitlines()
read = json.loads(lines[-1]) if lines else {}
files = read.get("files") or [{}]
print("1. Revi.exe --read: exit code", answer.returncode, "| status", files[0].get("status"), "| characters",
      len(files[0].get("text") or ""), "| stderr", len(answer.stderr), "bytes")
# 1b. The web engine of the school account's login: a page made in memory (no internet), with no GPU (offscreen).
web = subprocess.run([str(PROGRAM), "--check-web"], capture_output=True, timeout=180, creationflags=NO_WINDOW,
                     env={**environment, "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu"})
print("1b. Revi.exe --check-web: exit code", web.returncode, "|",
      web.stdout.decode("utf-8", errors="replace").strip().splitlines()[-1:] or "no output")

# 2. The app, hidden.
started = time.monotonic()
process = subprocess.Popen([str(PROGRAM)], env=environment, creationflags=NO_WINDOW)
time.sleep(SECONDS)
still = process.poll() is None
subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
process.wait(30)
print(f"2. Revi.exe ran {time.monotonic() - started:.0f} s; still running when stopped: {still} (it should be)")
log = (home / "data" / "app.log").read_text(encoding="utf-8", errors="replace") if (home / "data" / "app.log").exists() \
    else ""
print("   app.log:", len(log.splitlines()), "lines; 'App started':", "App started" in log,
      "| errors:", sum(1 for line in log.splitlines() if " ERROR " in line or "Traceback" in line))
for line in log.splitlines():
    if " ERROR " in line or "WARNING" in line:
        print("   ", line[:200])
database = home / "data" / "study.db"
if database.exists():
    conn = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    rows = conn.execute("SELECT rel_path, text_chars FROM files ORDER BY rel_path").fetchall()
    ocr = conn.execute("SELECT status, length(text) FROM ocr_texts").fetchall()
    conn.close()
    print("   database step", version, "|", len(rows), "files:")
    for rel_path, chars in rows:
        print("     ", rel_path, "| text characters:", chars)
    print("   OCR results:", ocr)
print("   the shortcuts' folder (APPDATA) holds:", sorted(str(path.relative_to(roaming)) for path in roaming.rglob("*")
                                                    if path.is_file()))
print("work folder:", work)
