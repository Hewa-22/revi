# Revi

A study assistant for your courses, from any school, on Windows 11 (called Study Assistant until 2026-11-30). A
tray icon and a window that:
- watch your course folders;
- download your course websites, and your courses from your school account (a Moodle site: Cyberlearn's by default,
  another in Settings, "My school account");
- have Claude analyze new files (only after asking you);
- then help you study: the lectures, practice questions, a study plan with an exam mode, dates, pop-ups and marks.

## Run the app
```powershell
.venv\Scripts\python main.py
```
The icon appears near the Windows clock: click it to open the window. The window's × only hides it. To quit,
right-click the icon and choose **Quit** (or press Ctrl+C in the terminal).

To run it without the code editor, open **Settings → General** and tick **In the Start menu**. Then start
"Revi" from the Start menu, like any program. **Start with Windows** starts it in the tray when the PC
starts. Only one copy runs at a time.

## Install it, or give it to a classmate
```powershell
.venv\Scripts\python -m tools.build_installer
```
builds `dist\Revi-setup-<version>.exe` (one file to run: for that user only, no administrator rights) and
`dist\Revi-<version>-source.zip` (Revi's code: give both, as its license, the GNU AGPL, asks). It needs PyInstaller
(in `requirements.txt`) and Inno Setup 7. The installed Revi keeps its data in `%LOCALAPPDATA%\Revi`; its first start
offers the data of the copy run from the project folder. Each classmate needs an AI of their own (Settings, My AIs).

## Your course files
Put your files in `Documents\Etudes`, with **one folder per subject**:
```
Etudes\
  Analyse\        chap1.pdf, Semaine 2\serie2.pdf, ...
  Physique\       cours.pptx, TP1.docx, ...
```
The app looks for new or changed files when it starts, every 30 minutes, and when you click "Search now". It never
calls Claude for this.

Each file gets a readable **display name**, guessed for free on your PC (the AI's clean name replaces the guess).
You can type your own name. The real file is never renamed. Scans and photos are read by Windows' own text
recognition.

## Course websites and Cyberlearn
- **Add subject** takes a folder, a public website, both, or one of your Cyberlearn courses.
- A website is downloaded politely, with no AI and no login: only pages under the start address, plus PDF, Word and
  PowerPoint files on the same site. It follows `robots.txt`, waits 3 seconds between requests, and saves files in
  `<subject>\Site web\`. It is checked again by itself (daily by default), and only what really changed is replaced.
  Files on other sites are only listed, each with a **Download** button.
- **Cyberlearn:** log in from Settings, in the app's own window. You type your password there; the app never sees
  it, and the session is never saved. Then **Download from my school account** takes your courses' files into
  `<subject>\Cyberlearn\`. The calendar's address, pasted in Settings, brings the Cyberlearn dates in without a login.

## The AI
The app uses Claude through Claude Code (`claude -p`) on your subscription, never with an API key. It asks before
every request, shows the cost, and keeps a daily limit (15 calls by default). Everything is chosen on the **AI**
page. **Settings → AI connection** shows whether Claude Code is installed and logged in. If it is not,
**Log in to Claude…** opens PowerShell with `claude auth login --claudeai`.

## Settings
Everything is on the **Settings** page (the last item of the sidebar), with a "?" beside each setting.
`config.json` is created on the first start. You may also edit it with the app closed; in paths, write `/` instead
of `\`. Keep it to yourself: it holds your Cyberlearn calendar's private address.

## Example files
```powershell
.venv\Scripts\python tools\make_samples.py
```
This creates the folder `samples\` with one small file of each type (PDF, scan, photo, Word, PowerPoint, web page,
saved web page). Copy it into `Documents\Etudes\` to try the app.

## Run the tests
```powershell
.venv\Scripts\python -m pytest -q -p no:cacheprovider -n auto
```
The tests never use the internet or the real AI.

## Set up on a new PC
```powershell
py -V:3.14 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```
Claude Code must be installed and logged in (`claude auth login --claudeai`) for the AI. Windows' French OCR
language is needed for scans.
