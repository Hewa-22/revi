"""
The installed program's start (V4, Revi.exe, made by PyInstaller from packaging/revi.spec). Its small programs come
first, before anything of the window is loaded: "Revi.exe --read" reads course files (app/read.py) and
"Revi.exe --ocr <file>" runs Windows OCR (app/ocr.py), as `python -m app.read` and `-m app.ocr` do from the project
(app/program.py). "Revi.exe --check-web" checks the web engine of the school account's login with a page made in
memory (tools/checks/frozen_start.py). Anything else starts the app (main.py).
"""
import os
import sys

# C2g: pymupdf's layout analyzer is left out of the setup (packaging/revi.spec): pymupdf must never print its
# suggestion to install it, which would land in the reading program's answer.
os.environ.setdefault("PYMUPDF_SUGGEST_LAYOUT_ANALYZER", "0")

READ = "--read"   # app/program.py's READ and OCR
OCR = "--ocr"
WEB = "--check-web"


def streams() -> None:
    """A program without a console may start without Python's standard streams: the app's pipes are taken by their
    numbers."""
    if sys.stdin is None:
        sys.stdin = open(0, encoding="utf-8", closefd=False)
    if sys.stdout is None:
        sys.stdout = open(1, "w", encoding="utf-8", closefd=False)
    if sys.stderr is None:
        sys.stderr = open(2, "w", encoding="utf-8", closefd=False)


def check_web() -> int:
    """The web engine starts and shows a page made in memory, in a profile that writes nothing (no internet)."""
    from PySide6.QtCore import QCoreApplication, Qt, QTimer

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv[:1])
    profile = QWebEngineProfile()   # off the record
    view = QWebEngineView()
    page = QWebEnginePage(profile, view)
    view.setPage(page)
    loaded: list[bool] = []
    page.loadFinished.connect(loaded.append)
    page.loadFinished.connect(app.quit)
    QTimer.singleShot(60_000, app.quit)
    page.setHtml("<p>Revi</p>")
    app.exec()
    good = bool(loaded and loaded[0])
    print("web engine:", "ok" if good else "no page", flush=True)
    return 0 if good else 1


def run(arguments: list[str]) -> int:
    if arguments[1:2] == [READ]:
        streams()
        from app import read

        return read.main()
    if arguments[1:2] == [OCR]:
        streams()
        from app import ocr

        return ocr.main(arguments[2:])
    if arguments[1:2] == [WEB]:
        streams()
        return check_web()
    import main

    return main.main()


if __name__ == "__main__":
    sys.exit(run(sys.argv))
