"""
Loads the theme file (theme.qss): picks light or dark, fills in the "@name" variables,
and applies the result to the whole app. It also gives the Python code what QSS cannot do:
colours for drawing (shadows, dots, badges), tinted icons and the fonts.

Rule: Python files never contain colours or sizes. They ask this file: color("text"), size("space-lg").

"theme" in config.json: "system" (follow Windows, and switch live when Windows changes),
"light" or "dark".
"""
import logging
import re
import tempfile
import weakref
from pathlib import Path

import shiboken6
from PySide6.QtCore import QByteArray, QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

logger = logging.getLogger(__name__)

FOLDER = Path(__file__).parent
THEME_FILE = FOLDER / "theme.qss"
ICON_FOLDER = FOLDER.parent / "icons"
FONT_FOLDER = FOLDER.parent / "fonts"

MODES = ("light", "dark")
# Where the rules start in theme.qss.
RULES_MARKER = "/* Rules"
# "@name: value;" (also "@light.name" and "@dark.name").
DEFINITION = re.compile(r"@([a-z0-9._-]+)\s*:\s*([^;]+);")
# "@name" used inside a rule.
USE = re.compile(r"@([a-z0-9_-]+)")
COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
# N3, the look's options (Settings, "Look"; config.json's "look"): the choices, the defaults (theme.qss's plain
# values, but the accent: V2 made blue the default, whose values are "--blue"; orange's are the plain ones), the mark
# of a choice's value ("@light.accent--blue") and the text sizes' factors (@text-small...).
LOOK_CHOICES = {"accent": ("blue", "orange", "green", "purple", "pink"), "text_size": ("small", "normal", "large"),
                "spacing": ("comfortable", "compact"), "corners": ("round", "less")}
DEFAULT_LOOK = {"accent": "blue", "text_size": "normal", "spacing": "comfortable", "corners": "round"}
CHOICE_MARK = "--"
TEXT_SCALES = {"small": "text-small", "large": "text-large"}
FONT_SIZE = re.compile(r"^font-size(-[a-z]+)?$")


class ThemeError(Exception):
    """theme.qss uses a variable that has no value."""


def read_theme(text: str) -> tuple[dict[str, str], str]:
    """Split theme.qss into its variables {name: value} and its rules (text)."""
    start = text.index(RULES_MARKER)
    variables_part = COMMENT.sub("", text[:start])  # comments may show "@name" as examples
    variables = {name: value.strip() for name, value in DEFINITION.findall(variables_part)}
    return variables, text[start:]


def look_of(look: dict | None) -> dict[str, str]:
    """N3: config.json's "look" group, with the default for each option that is missing or wrong."""
    look = look if isinstance(look, dict) else {}
    return {option: look[option] if look.get(option) in choices else DEFAULT_LOOK[option]
            for option, choices in LOOK_CHOICES.items()}


def values_for(variables: dict[str, str], mode: str, look: dict | None = None) -> dict[str, str]:
    """The values for one mode: "@dark.text" becomes "text" in dark mode. Shared values count for both.
    N3: `look` (config.json's "look"): "@light.accent--blue" takes the place of "accent" in light mode when the accent
    is blue (the same for the spacing and the corners), and every "@font-size..." follows the text size."""
    look = look_of(look)
    values = {name: value for name, value in variables.items() if "." not in name and CHOICE_MARK not in name}
    prefix = mode + "."
    for name, value in variables.items():
        if name.startswith(prefix) and CHOICE_MARK not in name:
            values[name[len(prefix):]] = value
    for option in ("accent", "spacing", "corners"):
        ending = CHOICE_MARK + look[option]
        for name, value in variables.items():
            if not name.endswith(ending):
                continue
            plain = name[:-len(ending)]
            if "." in plain:
                if not plain.startswith(prefix):
                    continue
                plain = plain[len(prefix):]
            values[plain] = value
    scale = TEXT_SCALES.get(look["text_size"])
    if scale:
        factor = float(values[scale].rstrip("%")) / 100
        for name, value in list(values.items()):
            if FONT_SIZE.match(name) and value.endswith("pt"):
                values[name] = f"{int(float(value[:-2]) * factor + 0.5)}pt"
    return values


def font_families(values: dict[str, str], language: str) -> list[str]:
    """The fonts, in order: Inter first (Noto Sans Arabic first for the Arabic interface), then
    the other one, then the fallback. Each letter takes the first font of the list that has it."""
    first, second = ("font-arabic", "font-ui") if language == "ar" else ("font-ui", "font-arabic")
    return [values[first], values[second], values["font-fallback"]]


def mode_values(variables: dict[str, str], mode: str, language: str = "en",
                look: dict | None = None) -> dict[str, str]:
    """All values for one mode, plus the ones theme.py makes itself:
      - @font-list: the fonts for the rules (Windows gives tables, menus... a font of their own,
        and only a rule of the theme file wins over it)
      - @icon-chevron-down: QSS can only show an icon from a file: a tinted copy for this mode"""
    values = values_for(variables, mode, look)
    values["font-list"] = ", ".join(f'"{family}"' for family in font_families(values, language))
    values["icon-chevron-down"] = tinted_file("chevron-down", values["icon"])
    # The check mark of a ticked check box, on the orange (Stage 8b).
    values["icon-check"] = tinted_file("check", values["on-accent"])
    return values


def build_stylesheet(rules: str, values: dict[str, str]) -> str:
    """Replace every "@name" in the rules by its value. Raises ThemeError for an unknown name.
    The comments are removed first: an "@" written in a comment is never read as a variable."""
    def replace(match: re.Match) -> str:
        name = match.group(1)
        if name not in values:
            raise ThemeError(f"theme.qss: @{name} has no value")
        return values[name]
    return USE.sub(replace, COMMENT.sub("", rules))


def mix(first: QColor, second: QColor, share: float) -> QColor:
    """A colour between two colours: share 0 gives the first one, 1 the second one."""
    parts = zip(first.getRgb()[:3], second.getRgb()[:3])
    return QColor(*(round(start + (end - start) * share) for start, end in parts))


def contrast(first: str, second: str) -> float:
    """How readable one colour is on the other (1 = not at all, 21 = black on white).
    Text needs at least 4.5. Uses the WCAG formula."""
    def luminance(color: str) -> float:
        channels = []
        for value in QColor(color).getRgbF()[:3]:
            channels.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
        red, green, blue = channels
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class Theme(QObject):
    """The current look. `changed` rings after every switch (light <-> dark), so widgets that draw
    things themselves (shadows, icons) can update."""

    changed = Signal()

    def __init__(self, setting: str = "system", language: str = "en", look: dict | None = None):
        super().__init__()
        self.setting = setting if setting in ("system", "light", "dark") else "system"
        self.language = language
        self.look = look_of(look)   # N3
        self.variables, self.rules = read_theme(THEME_FILE.read_text(encoding="utf-8"))
        self.mode = "light"
        self.values = values_for(self.variables, self.mode, self.look)
        self.font_family = ""
        self._icons: dict[tuple[str, str, int, str], QIcon] = {}
        # Widgets with an icon, re-tinted after a switch.
        self._icon_users: list[tuple[weakref.ref, str, str, str]] = []
        self._forget_at = 200  # the list is cleaned when it reaches this size

    # ----- applying -----

    def apply(self, app: QGuiApplication | None = None) -> None:
        """Pick the mode, then give the app its style, palette and font."""
        app = app or QGuiApplication.instance()
        hints = app.styleHints()
        if self.setting == "system":
            hints.unsetColorScheme()  # follow Windows
            self.mode = "dark" if hints.colorScheme() == Qt.ColorScheme.Dark else "light"
        else:
            # The title bar of the windows follows this too.
            hints.setColorScheme(Qt.ColorScheme.Dark if self.setting == "dark" else Qt.ColorScheme.Light)
            self.mode = self.setting
        self.values = mode_values(self.variables, self.mode, self.language, self.look)
        self._icons.clear()
        if hasattr(app, "setStyleSheet"):  # a QApplication (with widgets)
            app.setStyle("Fusion")  # the base style that follows custom styling best
            app.setPalette(self.palette())
            app.setFont(self.font())
            app.setStyleSheet(build_stylesheet(self.rules, self.values))
        self._update_icons()
        self.changed.emit()

    def follow_windows(self, app: QGuiApplication) -> None:
        """Switch live when Windows changes between light and dark (only for "system")."""
        app.styleHints().colorSchemeChanged.connect(self._windows_changed)

    def _windows_changed(self, _scheme) -> None:
        if self.setting == "system":
            self.apply()

    def set_setting(self, setting: str) -> None:
        """Change "system" / "light" / "dark" and apply it now."""
        self.setting = setting
        self.apply()

    def set_accent(self, accent: str | None) -> None:
        """N3: another accent colour now; the sizes the pages were built with stay until "Restart now"."""
        self.look = look_of({**self.look, "accent": accent})
        self.apply()

    def set_language(self, language: str) -> None:
        """V5: the fonts of another interface language (the welcome, before any page is built)."""
        self.language = language
        self.apply()

    # ----- values for Python code -----

    def value(self, name: str) -> str:
        if name not in self.values:
            raise ThemeError(f"theme.qss: @{name} has no value")
        return self.values[name]

    def color(self, name: str) -> QColor:
        return QColor(self.value(name))

    def size(self, name: str) -> int:
        """'16px' -> 16. / '16px' ← 16."""
        return int(re.sub(r"[a-z]+$", "", self.value(name)))

    def fraction(self, name: str) -> float:
        """'16%' -> 0.16. / '16%' ← 0.16."""
        return float(self.value(name).rstrip("%")) / 100

    def subject_color(self, number: int) -> QColor:
        return self.color(f"subject{number % 10}")

    def band_color(self, number: int) -> QColor:
        """A subject's colour as the background of a header with white text (part D2): made
        darker by @band-shade, so the text is readable on all ten colours."""
        return mix(self.subject_color(number), self.color("band-ink"), self.fraction("band-shade"))

    def print_value(self, name: str) -> str:
        """A colour for paper (the Fiche PDF): always the LIGHT mode value, even in dark mode."""
        return values_for(self.variables, "light", self.look)[name]

    def palette(self) -> QPalette:
        """Qt's colour palette, for the parts the rules do not reach (message boxes, text views)."""
        palette = QPalette()
        roles = {
            QPalette.ColorRole.Window: "background", QPalette.ColorRole.WindowText: "text",
            QPalette.ColorRole.Base: "surface", QPalette.ColorRole.AlternateBase: "surface-sunken",
            QPalette.ColorRole.Text: "text", QPalette.ColorRole.Button: "surface-raised",
            QPalette.ColorRole.ButtonText: "text", QPalette.ColorRole.Highlight: "accent-soft",
            QPalette.ColorRole.HighlightedText: "text", QPalette.ColorRole.ToolTipBase: "surface-raised",
            QPalette.ColorRole.ToolTipText: "text", QPalette.ColorRole.PlaceholderText: "text-muted",
            QPalette.ColorRole.Link: "accent-strong",
        }
        for role, name in roles.items():
            palette.setColor(role, self.color(name))
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, self.color("text-disabled"))
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, self.color("text-disabled"))
        return palette

    # ----- fonts -----

    def font(self) -> QFont:
        """Inter (or Noto Sans Arabic for the Arabic interface), else Segoe UI Variable."""
        load_fonts()
        families = font_families(self.values, self.language)
        family = families[0] if families[0] in QFontDatabase.families() else self.value("font-fallback")
        self.font_family = family
        font = QFont(family, self.size("font-size"))
        # A list of fonts: each letter takes the first one that has it. French course titles stay
        # in Inter in the Arabic interface, and Arabic letters use Noto Sans Arabic everywhere.
        font.setFamilies([family] + families[1:])
        return font

    # ----- icons -----

    def icon(self, name: str, color_name: str = "icon", pixels: int = 48, checked_color: str = "") -> QIcon:
        """A Lucide icon (app/ui/icons/<name>.svg), tinted with a theme colour. `checked_color`:
        another colour while the button is checked (the selected item of the sidebar)."""
        color = self.value(color_name)
        checked = self.value(checked_color) if checked_color else ""
        key = (name, color, pixels, checked)
        if key not in self._icons:
            icon = QIcon(tinted_pixmap(name, QColor(color), pixels))
            if checked:
                icon.addPixmap(tinted_pixmap(name, QColor(checked), pixels), QIcon.Mode.Normal, QIcon.State.On)
            self._icons[key] = icon
        return self._icons[key]

    def set_icon(self, widget, name: str, color_name: str = "icon", checked_color: str = "") -> None:
        """Give a button its icon, and give it again (re-tinted) after each light/dark switch."""
        widget.setIcon(self.icon(name, color_name, checked_color=checked_color))
        self._icon_users.append((weakref.ref(widget), name, color_name, checked_color))
        if len(self._icon_users) >= self._forget_at:
            # Forget the widgets that were closed, so the list does not grow while the app runs.
            self._icon_users = [entry for entry in self._icon_users if _alive(entry[0]())]
            self._forget_at = max(200, 2 * len(self._icon_users))

    def _update_icons(self) -> None:
        alive = []
        for reference, name, color_name, checked_color in self._icon_users:
            widget = reference()
            if not _alive(widget):
                continue  # the window was closed
            widget.setIcon(self.icon(name, color_name, checked_color=checked_color))
            alive.append((reference, name, color_name, checked_color))
        self._icon_users = alive


def _alive(widget) -> bool:
    """True if the Qt object still exists (Python may keep a dead "shell" a little longer)."""
    return widget is not None and shiboken6.isValid(widget)


def tinted_pixmap(name: str, color: QColor, pixels: int) -> QPixmap:
    """Draw an SVG icon in one colour: Lucide icons use "currentColor", which we replace."""
    path = ICON_FOLDER / f"{name}.svg"
    if not path.exists():
        raise ThemeError(f"icon not found: {path.name}")
    svg = path.read_text(encoding="utf-8").replace("currentColor", color.name())
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, pixels, pixels))
    painter.end()
    return pixmap


def tinted_file(name: str, color: str) -> str:
    """A copy of an SVG icon in one colour, in the temporary folder, for the QSS rules.
    Returns its path with "/" (QSS needs that form)."""
    folder = Path(tempfile.gettempdir()) / "Revi-icons"
    folder.mkdir(exist_ok=True)
    target = folder / f"{name}-{QColor(color).name()[1:]}.svg"
    if not target.exists():
        svg = (ICON_FOLDER / f"{name}.svg").read_text(encoding="utf-8")
        target.write_text(svg.replace("currentColor", QColor(color).name()), encoding="utf-8")
    return target.as_posix()


_fonts_loaded = False


def load_fonts() -> None:
    """Load the fonts bundled in app/ui/fonts (once)."""
    global _fonts_loaded
    if _fonts_loaded:
        return
    _fonts_loaded = True
    for path in sorted(FONT_FOLDER.glob("*.ttf")):
        if QFontDatabase.addApplicationFont(str(path)) < 0:
            logger.warning("Font could not be loaded: %s", path.name)


# ----- the one theme of the app -----

_current: Theme | None = None


def setup(app, setting: str, language: str, look: dict | None = None) -> Theme:
    """Called once by main.py: apply the theme and follow Windows' light/dark setting. `look`: N3's options."""
    global _current
    _current = Theme(setting, language, look)
    _current.apply(app)
    _current.follow_windows(app)
    return _current


def current() -> Theme:
    """The app's theme. Without setup() (in the tests), a light theme that is not applied."""
    global _current
    if _current is None:
        _current = Theme("light")
    return _current


# Short names for the code.
def color(name: str) -> QColor:
    return current().color(name)


def size(name: str) -> int:
    return current().size(name)


def icon(name: str, color_name: str = "icon") -> QIcon:
    return current().icon(name, color_name)


def set_icon(widget, name: str, color_name: str = "icon", checked_color: str = "") -> None:
    current().set_icon(widget, name, color_name, checked_color)
