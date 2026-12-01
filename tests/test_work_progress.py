"""Checks for part F2 of the fix round (PLAN.md point 18): a download's progress goes around its
button (no progress window), a click shows the details with Cancel, and the files show during the
download (a quiet search: the question about analyzing them waits for the end)."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QProgressDialog, QPushButton, QWidget

from app import db, scanner
from app.ui.main_window import MainWindow
from app.ui.site_download import SiteDownloader
from app.ui.widgets import icon_button
from app.ui.work_progress import Work, WorkRing
from app.web import sites
from app.web.crawler import CrawlSettings
from tests.test_study import wait_until
from tests.test_today_page import MADE
from tests.test_today_page import delete_pages  # noqa: F401  (pytest uses it: the pages are deleted after each test)

PAGE = "<html><head><title>Cours</title></head><body><h1>Cours</h1><p>" + "Texte du cours. " * 20 + "</p></body></html>"


def test_the_ring_and_its_details(qapp):
    host = QWidget()
    button = icon_button("Check for updates now", "refresh-cw")
    button.setParent(host)
    button.resize(220, 36)
    work = Work("Downloading course websites")
    ring = WorkRing(button, work)
    assert ring.isHidden()
    cancelled = []
    work.begin(lambda: cancelled.append(True), "Analyse: starting…")
    assert not ring.isHidden() and ring.geometry() == button.rect()
    ring.open_details()                                  # what a click on the button does now
    panel = ring.panel
    text = panel.findChild(QLabel, "work_text")
    assert panel.isVisible() and text.text() == "Analyse: starting…"
    work.show("Analyse: 3 address(es) visited")
    assert text.text() == "Analyse: 3 address(es) visited"
    panel.findChild(QPushButton, "work_cancel").click()
    assert cancelled == [True] and not panel.isVisible()
    ring.open_details()
    work.end()                                           # the work ended: the ring and the panel go
    assert ring.isHidden() and not panel.isVisible()
    host.deleteLater()


def test_a_website_check_shows_on_its_button(qapp, tmp_path, course_site):
    course_site.add("/c/", PAGE)
    conn = db.connect(":memory:")
    (tmp_path / "Analyse").mkdir()
    sites.set_start_url(conn, "Analyse", course_site.url + "/c/")
    window = MainWindow(conn, tmp_path, crawl_settings=CrawlSettings(delay_seconds=0))
    MADE.append(window)
    texts = []
    window.site_work.changed.connect(lambda: texts.append(window.site_work.text))
    window.download_sites(sites.subjects_with_sites(conn), quiet=True)
    assert window.site_work.busy and not window.update_ring.isHidden()
    assert not window.findChildren(QProgressDialog)
    wait_until(qapp, lambda: window.downloader is None, seconds=10)
    assert not window.site_work.busy and window.update_ring.isHidden()
    assert any("Analyse" in text for text in texts)
    # The details of a quiet check: like "Check for updates now", its result will show at the end.
    window.downloader = SiteDownloader(conn, tmp_path, CrawlSettings(), [], window, quiet=True, work=window.site_work)
    window._site_details_opened()
    assert not window.downloader.quiet
    window.downloader = None
    window.close()


def test_files_show_during_a_download(qapp, tmp_path):
    conn = db.connect(":memory:")
    (tmp_path / "Analyse").mkdir()
    window = MainWindow(conn, tmp_path)
    MADE.append(window)
    quiet = []
    window.scan_requested.connect(lambda: (quiet.append(window.analysis.quiet), scanner.scan(conn, tmp_path)))
    window.cyberlearn.work.begin(lambda: None, "Analyse · Cours: item 1")
    assert window.live_scan_timer.isActive()
    (tmp_path / "Analyse" / "cours1.pdf").write_bytes(b"%PDF 1")
    window._live_scan()                                  # what the timer does, 5 seconds later
    assert quiet == [True] and not window.analysis.quiet
    assert [row["rel_path"] for row in db.list_files(conn)] == ["Analyse/cours1.pdf"]
    window.cyberlearn.work.end()
    window._live_scan()                                  # it ended: the download's own search runs instead
    assert quiet == [True]
    window.close()


def test_the_details_panel_has_no_black_corners(qapp):
    # 2026-11-19: Windows drew black corners around the rounded panel (a Popup without these flags).
    from app.ui.work_progress import WorkPanel

    panel = WorkPanel(Work("Downloading course websites"), None)
    flags = panel.windowFlags()
    assert flags & Qt.WindowType.FramelessWindowHint and flags & Qt.WindowType.NoDropShadowWindowHint
    assert panel.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


def test_cancel_keeps_its_word_when_the_text_takes_more_lines(qapp):
    """R5 (the user's picture of 2026-11-27: "Cancel" showed only its "×"): a long text took two lines in a panel
    left one line tall, and the small button, which may go down to no height, lost its word. The panel now fits its
    text at once, and Cancel is never squeezed."""
    host = QWidget()
    button = icon_button("Check the public websites now", "refresh-cw")
    button.setParent(host)
    button.resize(220, 36)
    work = Work("Downloading course websites")
    ring = WorkRing(button, work)
    address = "https://api-teleinfo.isc.heia-fr.ch/teleinfo/cours/chapitre-06/presentations/cours-06.pdf"
    for first, then in (("Analyse: starting…", address), (address, address + " " + address)):
        work.begin(lambda: None, first)
        ring.open_details()
        qapp.processEvents()
        panel = ring.panel
        cancel = panel.findChild(QPushButton, "work_cancel")
        for text in (first, then):
            work.show(text)
            qapp.processEvents()
            assert cancel.height() == cancel.sizeHint().height(), text
            assert panel.height() >= panel.layout().totalHeightForWidth(panel.width()), text
        work.end()
    host.deleteLater()
