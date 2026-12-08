# tools/checks: hidden checks of the real app (not tests)

These scripts help with "my own checks" (STATUS.md, "Checks and tidying that wait"): hidden pictures at the real
screen scale, and one real start of the app on copies of the user's data. They are not part of the app, and pytest
does not run them. They were kept in the old Claude's scratch folder and moved here for the handoff (2026-11-25).

**Rules (CLAUDE.md):**
- Nothing may appear on the user's screen. The scripts draw with the native platform and `WA_DontShowOnScreen`.
  Never use `QT_QPA_PLATFORM=offscreen` for looks: its fonts are wrong.
- Use **copies** of the user's data. The real `data/study.db` is opened read-only, or copied into memory with
  `db.open_copy()`.
- **Delete the copies afterwards:** they hold the user's course files.
- No internet, no AI, no sound, no Recycle Bin, no restart. The calendar address (a secret) is never copied.
- Run them from the project folder, with an output folder **outside** the project (a temp folder).
- Read the process's own exit code too (`$LASTEXITCODE`): `hidden_start.py` prints `main()`'s, but on 2026-11-25
  Python's own end crashed after the work (0xC0000409; STATUS.md, the checks of 5p1 and 5p2).

| Script | What it does | Made for |
|---|---|---|
| `hidden_start.py` | **The template of the batch of checks.** It copies the user's database, config.json (calendar address blanked, dark mode, Arabic) and the whole Etudes folder (about 250 MB) into a work folder (since C1 the user's data are the installed Revi's, `%LOCALAPPDATA%\Revi`, read only). It starts `main.main()` hidden, with every replacement a hidden start needs, then runs `CheckedWindow.check()`, prints a report, and says whether the real database kept its step. **`check()` holds the checks of the last batch (its docstring says which; the file's docstring names the commits of the earlier ones): replace them for a new batch.** A second argument `first` starts on an EMPTY work folder (a first start: the welcome, answered in Arabic), `look` with N3's other look. The Startup folder, the Start menu and PowerShell are pretend ones (since round 4); any other plain window (a part of a page with no parent, R9) is kept off the screen and said (since round 1). | The batches since 2026-11-19 |
| `work_folder.py` | `refused()`: why a work folder must not be emptied (the project, the course folder, the home folder, files no earlier run made); `hidden_start.py` asks it first | P7 (2026-11-25) |
| `stray_windows.py` | The windows that are not windows (R9): the main window hidden on an in-memory copy of the user's database (the installed Revi's, read only, since C4d); the AI page opened three times, every page, three lectures and every subject; every other window shown is listed with the app's lines that showed it (and kept off the screen) | R9 (round 1, 2026-11-30) |
| `tour_pictures.py` | Hidden pictures of every page's tour, step by step, and a page's "?" with "Take the tour again", in one look per run (light or dark; en, fr or ar; some pages only); made-up data in memory, the user's data is not read | V6 (round 4, 2026-12-01) |
| `frozen_start.py` | The built program (`dist\Revi\Revi.exe`, never installed) started hidden on a work folder with example files: its reading program, its web engine, Windows OCR, and the app itself for a while with no error in its log; it needs `dist\Revi` (`tools/build_installer.py` builds it) | V4b (round 4, 2026-12-01) |

The one-off scripts of earlier batches (the pictures of one round's pages, a measure, a width) were removed in the
cleanup C1 (2026-12-01); git keeps them: `git log --diff-filter=D --name-only -- tools/checks`.

What a hidden start must replace (all done in `hidden_start.py`):
- `TrayIcon.show` and `showMessage`;
- every `PopupCard` (made hidden), and `popup_control.play_sound`;
- `QDialog.exec` (answered "cancel"), and every tooltip (hidden at its Polish);
- `calendar_control.fetch` and `MainWindow.check_sites_automatically` (no internet);
- the provider's `extract` and `extract_images` (they raise: no AI), and those of every AI made later (`AnalysisController.choice.make`, R4);
- R4: `ToolControl.readers` (no AI's own tool, key or model on this PC is read for real);
- `AnalysisController.after_scan`, `study_control.ask_first` and `MainWindow.offer_already_studied`;
- `deleting.move_to_trash` (a pretend bin in the work folder);
- `ScreenWatch._start_again` (no restart);
- `connection.check` (a pretend logged-in state: no `claude` command);
- `main.CONFIG_PATH`, `DATA_DIR`, `DB_PATH` and `LOCK_PATH`, pointed at the copies;
- the second backup folder, put inside the work folder.
