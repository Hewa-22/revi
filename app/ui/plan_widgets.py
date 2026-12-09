"""
What the pages of the study plan share (Stage 12): a study block drawn as a tile, used by the
Today page (12b) and the week view (12c).
"""
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from app import i18n, planner, study_store
from app.i18n import t
from app.ui.date_rows import local_date
from app.ui.subject_page import study_time
from app.ui.theme import theme
from app.ui.two_panes import chip, label
from app.ui.widgets import ElidedLabel, hand, subject_dot


def aim_text(work: planner.Work) -> str:
    """What a block is for: "Examen écrit · Mon 16 Nov", or "keep up, by Sat 14 Nov"."""
    day = local_date(work.aim, "ddd d MMM")
    if work.keep_up:
        return t("block_keep_up", date=day)
    return i18n.facts(work.aim_title, day)


def sections_text(numbers: list[int]) -> str:
    first, last = min(numbers), max(numbers)
    return t("block_section", number=first) if first == last else t("block_sections", first=first, last=last)


def work_text(work: planner.Work, numbers: list[int]) -> str:
    """One line of a block: "Cours A03 · sections 1–2", "Cours A03 · practise 12 questions",
    "Old exam: Examen 2024"."""
    name = study_store.name_of(work.row)
    if work.kind == "practice":
        return i18n.facts(name, t("block_practice", count=work.questions))
    if work.kind == "old_exam":
        return t("block_old_exam", name=name)
    if work.kind == "review":
        return t("block_review", name=name)
    return i18n.facts(name, sections_text(numbers))


def kind_word(work: planner.Work) -> str:
    """O19: what a piece of work that does not fit is: a lecture to study, a TP to hand in or to do."""
    if work.row["document_type"] in planner.EXERCISE_TYPES:
        return t("behind_kind_exercise" if work.keep_up else "behind_kind_hand_in")
    return t("behind_kind_lecture")


def late_text(work: planner.Work) -> str:
    """O19: one line of what does not fit before its date, saying what it is: "Cours A03 · to study · 2 h left",
    "Review: Cours A01 · 30 min left"."""
    name = study_store.name_of(work.row)
    left =t("behind_left", time=study_time(round(work.minutes)))
    if work.revision:
        return i18n.facts(work_text(work, []), left) if work.kind != "practice" else i18n.facts(
            name, t("block_practice", count=work.questions), left)
    return i18n.facts(name, kind_word(work), left)


def block_lines(block: planner.Block) -> list[str]:
    """The lines of what a block holds, one per document (and kind of work)."""
    documents: dict[tuple, tuple] = {}
    for work, piece, _ in block.pieces:
        documents.setdefault((work.row["id"], work.kind), (work, []))[1].append(piece.number)
    return [work_text(work, numbers) for work, numbers in documents.values()]


def dot_label(subject_color: int) -> QLabel:
    """The subject's small round dot, before its name."""
    dot = QLabel()
    size = theme.size("icon-size-small")
    dot.setPixmap(subject_dot(subject_color).pixmap(QSize(size, size), dot.devicePixelRatioF()))
    return dot


class BlockTile(QFrame):
    """One study block: its time, its subject and what to study, on a faint tint of the
    subject's colour; what the block is for is in its tooltip. A click shows its details (H4:
    TodayPage.show_block)."""

    clicked = Signal()

    def __init__(self, block: planner.Block, parent=None):
        super().__init__(parent)
        self.block = block
        self.color = block.work.row["subject_color"]
        hand(self)
        # Qt then draws it again when the mouse comes over it or leaves it.
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setToolTip(i18n.lines(t("block_tip"), aim_text(block.work)))
        self.setMinimumWidth(theme.size("block-width"))
        layout = QVBoxLayout(self)
        space = theme.size("space-md")
        layout.setContentsMargins(space, space, space, space)
        layout.setSpacing(theme.size("space-xs"))
        top = QHBoxLayout()
        top.addWidget(label(f"{planner.clock(block.start)} – {planner.clock(block.end)}", "block_time", wrap=False))
        top.addStretch()
        if block.late:
            top.addWidget(chip(t("state_late"), "late"))
        layout.addLayout(top)
        subject = QHBoxLayout()
        subject.setSpacing(theme.size("space-sm"))
        subject.addWidget(dot_label(self.color))
        name = ElidedLabel(block.work.row["subject"])   # O24: a long name never makes the page scroll sideways
        name.setProperty("role", "strong")
        subject.addWidget(name, stretch=1)
        layout.addLayout(subject)
        for line in block_lines(block):
            layout.addWidget(label(line, "small"))

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(max(hint.width(), theme.size("block-width")), hint.height())

    def paintEvent(self, _event) -> None:
        current = theme.current()
        share = current.fraction("block-tint-hover" if self.underMouse() else "block-tint")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.mix(current.color("surface"), current.subject_color(self.color), share))
        radius = current.size("radius-control")
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        painter.end()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)
