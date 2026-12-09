"""
The app's diary: what it did and which errors happened, in data/app.log.
"""
import logging
import sys
from logging.handlers import RotatingFileHandler

from app.paths import LOG_PATH


def setup_logging() -> None:
    """Send log messages to data/app.log, and to the terminal when there is one."""
    # When app.log reaches 1 MB it is renamed app.log.1 and a new one starts (2 old files at most).
    handlers = [RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=2, encoding="utf-8")]

    # When started without a terminal (pythonw.exe, Stage 13), sys.stderr is None.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )
    quiet_libraries()


def quiet_libraries() -> None:
    """41e: urllib3's warnings name a request's whole address (the calendar's key in it): only its errors."""
    logging.getLogger("urllib3").setLevel(logging.ERROR)
