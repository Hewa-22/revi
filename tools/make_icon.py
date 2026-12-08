"""
V2 (Revi): writes `app/ui/revi.ico`, the app's icon at every size of `app_icon.SIZES`, from `app_icon.draw()`. Run it
again after a change of the drawing or of theme.qss's @brand colours: a test compares the file with the drawing.
The .ico writer lives here (C1g): the app only reads the file.
Usage: .venv\\Scripts\\python -m tools.make_icon
"""
import os
import struct
import sys

# Drawn in memory, nothing on the screen (the icon has no text, so the fonts do not matter).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402

from app.ui import app_icon  # noqa: E402


def ico_bytes(images: list[QImage]) -> bytes:
    """An .ico file of these square pictures: 32-bit pictures for the sizes up to 128, PNG for 256 (as Windows' own
    icons are), so every reader of .ico files reads it."""
    entries, blobs = [], []
    offset = 6 + 16 * len(images)
    for image in images:
        size = image.width()
        blob = _png(image) if size >= 256 else _bitmap(image)
        entries.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(blob), offset))
        blobs.append(blob)
        offset += len(blob)
    return struct.pack("<HHH", 0, 1, len(images)) + b"".join(entries) + b"".join(blobs)


def _png(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data().data())


def _bitmap(image: QImage) -> bytes:
    """A picture as an .ico holds it: a bitmap's header (twice the height: the picture, then its mask), the rows from
    the bottom up in blue, green, red, alpha, then the mask (all shown: the alpha decides)."""
    size = image.width()
    plain = image.convertToFormat(QImage.Format.Format_ARGB32)
    rows = []
    for y in range(size - 1, -1, -1):
        row = bytearray()
        for x in range(size):
            colour = plain.pixelColor(x, y)
            row += bytes((colour.blue(), colour.green(), colour.red(), colour.alpha()))
        rows.append(bytes(row))
    mask = b"\0" * (((size + 31) // 32) * 4 * size)
    header = struct.pack("<IiiHHIIiiII", 40, size, 2 * size, 1, 32, 0, 4 * size * size + len(mask), 0, 0, 0, 0)
    return header + b"".join(rows) + mask


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    data = ico_bytes([app_icon.draw(size) for size in app_icon.SIZES])
    app_icon.ICO_PATH.write_bytes(data)
    print(f"{app_icon.ICO_PATH}: {len(data):,} bytes, sizes {', '.join(map(str, app_icon.SIZES))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
