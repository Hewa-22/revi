"""Checks for Q10 (round 2): the automatic website check waits 8 minutes after the PC wakes (a gap in the watch's
clock), after a start by Windows and after K20's start again; "Check the public websites now" never waits; the
Cyberlearn calendar's automatic reading waits too. A pretend clock: nothing waits for real."""
from datetime import datetime, timedelta

import pytest

from app import db
from app.ui.main_window import MainWindow
from app.ui.wake_watch import TICK_MS, WAIT_MINUTES, WakeWatch
from app.web import sites
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the windows are deleted after each test)

WOKE = datetime(2026, 11, 28, 11, 31)


class Clock:
    def __init__(self, moment: datetime):
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment

    def ticks(self, watch: WakeWatch, seconds: int) -> None:
        """Time goes on with the watch ticking (every TICK_MS), as it does while the PC is awake."""
        for _ in range(seconds * 1000 // TICK_MS):
            self.moment += timedelta(milliseconds=TICK_MS)
            watch.notice()


WATCHES: list[WakeWatch] = []


@pytest.fixture(autouse=True)
def stop_watches(qapp):
    yield
    while WATCHES:
        watch = WATCHES.pop()
        watch.timer.stop()
        watch.end.stop()


def make_watch(why: str = "", clock: Clock | None = None, watch: WakeWatch | None = None) -> tuple[WakeWatch, Clock]:
    watch = watch or WakeWatch()
    WATCHES.append(watch)
    clock = clock or Clock(WOKE - timedelta(hours=1))
    watch.clock = clock
    watch.start(why)
    return watch, clock


def test_a_gap_in_the_clock_means_the_pc_woke_and_the_check_waits_8_minutes(qapp):
    watch, clock = make_watch()
    clock.ticks(watch, 120)
    assert not watch.waiting()
    clock.moment += timedelta(hours=20)                 # the PC slept: no tick
    assert watch.waiting()                              # seen at once, before the next tick
    clock.ticks(watch, WAIT_MINUTES * 60 - 30)
    assert watch.waiting()
    clock.ticks(watch, 30)
    assert not watch.waiting()
    done = []
    watch.waited.connect(lambda: done.append(True))
    watch._over()                                       # the end of the wait: the checks go now
    assert done == [True]


def test_a_start_by_windows_waits_and_a_start_by_you_does_not(qapp):
    by_windows, clock = make_watch("the app was started by Windows")
    assert by_windows.waiting()
    clock.ticks(by_windows, WAIT_MINUTES * 60)
    assert not by_windows.waiting()
    by_you, _ = make_watch()
    assert not by_you.waiting()
    never_started = WakeWatch()                         # the tests' windows: no gap counts
    WATCHES.append(never_started)
    never_started.clock = lambda: WOKE + timedelta(days=3)
    assert not never_started.waiting()


def test_the_automatic_check_waits_but_check_now_never_does(qapp, tmp_path):
    conn = db.connect(":memory:")
    sites.set_start_url(conn, "TeleInfo", "http://127.0.0.1:9/teleinfo/")
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    started = []
    window.download_sites = lambda subjects, quiet=False: started.append(([row["name"] for row in subjects], quiet))
    watch, clock = make_watch("the app was started by Windows", watch=window.wake)
    window.check_sites_automatically()
    assert started == []
    window.check_updates()                              # "Check the public websites now"
    assert started == [(["TeleInfo"], False)]
    clock.ticks(watch, WAIT_MINUTES * 60)
    window.check_sites_automatically()
    assert started[1:] == [(["TeleInfo"], True)]
    # The calendar's automatic reading waits too.
    read = []
    window.calendar.address = lambda: "https://calendar.invalid/export.ics"
    window.calendar.check = lambda quiet=False: read.append(quiet)
    clock.moment += timedelta(hours=9)                  # a night asleep
    window.calendar.check_if_due()
    assert read == []
    clock.ticks(watch, WAIT_MINUTES * 60)
    window.calendar.check_if_due()
    assert read == [True]
    window.close()
