# PyInstaller's recipe for Revi.exe (V4, Revi): `.venv\Scripts\python -m tools.build_installer` runs it, never by hand.
# One folder (dist\Revi): Revi.exe, its Python and Qt beside it. Only the program's own files: never the user's data
# or the docs (tools/build_installer.py checks the built folder by file names).
from pathlib import Path, PurePosixPath

import pefile
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent   # noqa: F821 (PyInstaller gives SPECPATH: this file's folder)
APP = ROOT / "app"
# Chromium's own words (the school account's login window) in the app's languages; it falls back to en-US.
WEB_LOCALES = {"en-US.pak", "en-GB.pak", "fr.pak", "ar.pak"}
# Point 36: for Qt's own TLS, PyInstaller packs the OpenSSL copies it finds on PATH (Git's, PHP's, or none). Revi never
# uses Qt's TLS (QtNetwork serves only its local pipe; the web engine has its own), so neither they nor Qt's OpenSSL
# plugin go in. Python's own libssl-3.dll and libcrypto-3.dll (https for requests) stay: other names.
QT_OPENSSL = {"libssl-3-x64.dll", "libcrypto-3-x64.dll", "qopensslbackend.dll"}

# The files the app reads beside its code (app/ui/theme, app/i18n, app/ui/app_icon.py): the look, the icons, the
# fonts with their licenses, the texts and the icon of the windows and shortcuts.
datas = [(str(APP / "ui" / "theme" / "theme.qss"), "app/ui/theme"),
         (str(APP / "ui" / "icons"), "app/ui/icons"),
         (str(APP / "ui" / "fonts"), "app/ui/fonts"),
         (str(APP / "ui" / "revi.ico"), "app/ui")]
datas += [(str(path), "app/i18n") for path in sorted((APP / "i18n").glob("*.json"))]
# The public holidays: a country's module is imported by its name, its holidays' names are translations.
datas += collect_data_files("holidays")

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "revi.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=collect_submodules("holidays.countries") + collect_submodules("holidays.calendars"),
    excludes=["tkinter", "pytest", "_pytest", "pluggy", "xdist", "execnet", "PyInstaller", "pip", "ruff", "IPython",
              "numpy", "tests", "tools", "pymupdf.layout", "pymupdf4llm", "onnxruntime"],
    noarchive=False,
)


def wanted(destination: str) -> bool:
    """Qt's files that a widgets app never loads: QML and its tools, the virtual keyboard, the web engine's debug
    files, Chromium's words in other languages, Qt's own translations (the app has its texts). C2g: pymupdf's layout
    models (49 MB) and its C headers and libraries (mupdf-devel, 6.7 MB), only for get_layout() and pymupdf4llm,
    which Revi never calls. Point 36: Qt's OpenSSL copies and plugin."""
    name = destination.replace("\\", "/")
    if PurePosixPath(name).name.lower() in QT_OPENSSL:
        return False
    if name.startswith(("PySide6/qml/", "PySide6/plugins/qmltooling/", "PySide6/plugins/platforminputcontexts/",
                        "pymupdf/layout/", "pymupdf/mupdf-devel/")):
        return False
    if name.startswith("PySide6/resources/") and ".debug." in name:
        return False
    if name.startswith("PySide6/translations/qtwebengine_locales/"):
        return PurePosixPath(name).name in WEB_LOCALES
    return not name.startswith("PySide6/translations/")


def imported(path: str) -> set[str]:
    """The DLLs a program or library loads (its imports, also the delayed ones), in small letters."""
    found = set()
    try:
        image = pefile.PE(path, fast_load=True)
        image.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                                                  pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"]])
    except pefile.PEFormatError:
        return found
    for entries in (getattr(image, "DIRECTORY_ENTRY_IMPORT", []), getattr(image, "DIRECTORY_ENTRY_DELAY_IMPORT", [])):
        found |= {entry.dll.decode("ascii", "replace").lower() for entry in entries}
    image.close()
    return found


binaries = [entry for entry in a.binaries if wanted(entry[0])]
a.datas = [entry for entry in a.datas if wanted(entry[0])]
# Qt's libraries: only the ones Revi's Qt modules, the plugins kept and the web engine's process load, followed
# through their own imports (the others came with QML's plugins).
qt = {PurePosixPath(entry[0].replace("\\", "/")).name.lower(): entry for entry in binaries
      if entry[0].replace("\\", "/").count("/") == 1 and entry[0].replace("\\", "/").startswith("PySide6/Qt6")}
roots = [entry[1] for entry in binaries if entry[0] not in {item[0] for item in qt.values()}]
needed, waiting = set(), [source for source in roots]
while waiting:
    for name in imported(waiting.pop()):
        if name in qt and name not in needed:
            needed.add(name)
            waiting.append(qt[name][1])
a.binaries = [entry for entry in binaries if PurePosixPath(entry[0].replace("\\", "/")).name.lower() in needed
              or entry not in qt.values()]
print(f"Revi: {len(qt) - len(needed)} of Qt's {len(qt)} libraries left out (QML's and its plugins')")

pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Revi",
    icon=str(APP / "ui" / "revi.ico"),
    console=False,
    upx=False,
)
COLLECT(exe, a.binaries, a.datas, name="Revi", upx=False)  # noqa: F821
