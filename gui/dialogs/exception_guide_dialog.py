"""Hộp thoại "Tra cứu mã ngoại lệ" (X1–X10) bằng ngôn ngữ đời thường cho kế toán.

- Bảng 4 cột: ``Mã · Mức độ · Ý nghĩa · Cách xử lý`` (không dùng thuật ngữ kỹ thuật).
- Ô tìm kiếm nhanh phía trên bảng: lọc theo mã (``X5``) hoặc từ khóa, gõ có dấu/không dấu đều được.
- Màu tiết chế: cột ``Mã`` chữ đậm đơn sắc trên nền xám rất nhẹ; chỉ cột ``Mức độ`` mang nhãn màu dịu.
- Hỗ trợ đầy đủ song ngữ VI/EN tức thì và đổi bảng màu ngữ nghĩa theo theme Sáng/Tối.
- Cung cấp ``code_quick_tooltip`` để gắn tooltip giải thích nhanh khi rê chuột vào ô mã X1..X10.
"""

from __future__ import annotations

import unicodedata

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from gui.i18n import i18n, t, t_button
from gui.widgets.badge_delegate import AccountingItemDelegate, BADGE_TONE_ROLE, tone_for_exception

GUIDE_SPECS: tuple[tuple[str, str], ...] = (
    ("X1", "WARNING"),
    ("X2", "WARNING"),
    ("X3", "WARNING"),
    ("X4", "WARNING"),
    ("X5", "WARNING"),
    ("X6", "WARNING"),
    ("X7", "ERROR"),
    ("X8", "BLOCKER"),
    ("X9", "WARNING"),
    ("X10", "WARNING"),
)
KNOWN_GUIDE_SEVERITY: dict[str, str] = dict(GUIDE_SPECS)

COL_CODE, COL_SEVERITY, COL_MEANING, COL_HOW = range(4)
GUIDE_COLUMN_WIDTHS = (80, 128, 344, 372)
GUIDE_HEADER_KEYS = ("guide.col.code", "guide.col.severity", "guide.col.meaning", "guide.col.how")
GUIDE_ALIGNMENTS: tuple[Qt.AlignmentFlag, ...] = (
    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
)
CODE_TONE = "neutral"
DIALOG_SIZE = (1000, 690)
DIALOG_MIN_SIZE = (820, 540)


def code_quick_tooltip(code: str, severity: str = "") -> str:
    """Tooltip giải thích ngắn gọn cho mã ngoại lệ ``X1..X10`` (rỗng nếu mã lạ)."""
    norm = code.strip().upper()
    if norm not in KNOWN_GUIDE_SEVERITY:
        return ""
    sev = severity.strip().upper() or KNOWN_GUIDE_SEVERITY[norm]
    return t(
        "drawer.code_tooltip",
        code=norm,
        severity=t(f"severity.{sev}"),
        meaning=t(f"guide.{norm}.meaning"),
        how=t(f"guide.{norm}.how"),
    )


def fold_text(text: str) -> str:
    """Chuẩn hóa để tìm kiếm: chữ thường, bỏ dấu tiếng Việt (``đ`` → ``d``), gọn khoảng trắng."""
    decomposed = unicodedata.normalize("NFD", text.casefold().replace("đ", "d"))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.split())


def row_matches(query: str, code: str, texts: tuple[str, ...]) -> bool:
    """``X5`` khớp đúng mã (không khớp nhầm ``X10`` khi gõ ``X1``); từ khóa khác tìm trong mọi cột."""
    needle = fold_text(query)
    if not needle:
        return True
    if needle.upper() in KNOWN_GUIDE_SEVERITY:
        return needle.upper() == code
    haystack = fold_text(" ".join((code, *texts)))
    return all(word in haystack for word in needle.split())


class ExceptionGuideDialog(QDialog):
    """Bảng tra cứu X1–X10 dễ hiểu cho người dùng cuối."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(*DIALOG_MIN_SIZE)
        self.resize(*DIALOG_SIZE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 14)
        layout.setSpacing(10)

        self.title_label = QLabel(self)
        self.title_label.setObjectName("GuideTitle")
        self.subtitle_label = QLabel(self)
        self.subtitle_label.setProperty("role", "muted")
        self.subtitle_label.setWordWrap(True)
        layout.addWidget(self.title_label)
        layout.addWidget(self.subtitle_label)

        self.search_edit = QLineEdit(self)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumHeight(32)
        self.search_edit.textChanged.connect(self.apply_filter)
        layout.addWidget(self.search_edit)

        self.table = QTableWidget(len(GUIDE_SPECS), 4, self)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.table.setItemDelegate(AccountingItemDelegate(self.table))

        hheader = self.table.horizontalHeader()
        hheader.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hheader.setStretchLastSection(True)
        hheader.setHighlightSections(False)
        for col, alignment in enumerate(GUIDE_ALIGNMENTS):
            header_item = QTableWidgetItem()
            header_item.setTextAlignment(alignment)
            self.table.setHorizontalHeaderItem(col, header_item)
            self.table.setColumnWidth(col, GUIDE_COLUMN_WIDTHS[col])

        for row, (code, severity) in enumerate(GUIDE_SPECS):
            for col, alignment in enumerate(GUIDE_ALIGNMENTS):
                cell = QTableWidgetItem()
                cell.setTextAlignment(alignment)
                if col == COL_CODE:
                    cell.setData(BADGE_TONE_ROLE, CODE_TONE)
                elif col == COL_SEVERITY:
                    cell.setData(BADGE_TONE_ROLE, tone_for_exception(code, severity))
                self.table.setItem(row, col, cell)
            code_item = self.table.item(row, COL_CODE)
            if code_item is not None:
                code_item.setText(code)
        layout.addWidget(self.table, 1)

        self.empty_label = QLabel(self)
        self.empty_label.setObjectName("GuideEmpty")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()
        layout.addWidget(self.empty_label)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.close_button = QPushButton(self)
        self.close_button.setProperty("primary", True)
        self.close_button.setDefault(True)
        self.close_button.clicked.connect(self.accept)
        footer.addWidget(self.close_button)
        layout.addLayout(footer)

        self.retranslate_ui()
        i18n.language_changed.connect(self.retranslate_ui)

    def showEvent(self, event) -> None:  # noqa: N802 — API Qt
        super().showEvent(event)
        self.table.resizeRowsToContents()

    def resizeEvent(self, event) -> None:  # noqa: N802 — API Qt
        super().resizeEvent(event)
        self.table.resizeRowsToContents()

    def visible_codes(self) -> list[str]:
        return [code for row, (code, _sev) in enumerate(GUIDE_SPECS) if not self.table.isRowHidden(row)]

    def apply_filter(self, *_args: object) -> None:
        """Ẩn các dòng không khớp ô tìm kiếm (không đổi dữ liệu, xóa ô tìm kiếm là hiện lại đủ 10 mã)."""
        query = self.search_edit.text()
        for row, (code, _severity) in enumerate(GUIDE_SPECS):
            texts = tuple(
                item.text() for col in (COL_SEVERITY, COL_MEANING, COL_HOW)
                if (item := self.table.item(row, col)) is not None
            )
            self.table.setRowHidden(row, not row_matches(query, code, texts))
        self.empty_label.setVisible(not self.visible_codes())

    def retranslate_ui(self) -> None:
        self.setWindowTitle(t("guide.title"))
        self.title_label.setText(t("guide.title"))
        self.subtitle_label.setText(t("guide.subtitle"))
        self.search_edit.setPlaceholderText(t("guide.search_placeholder"))
        self.empty_label.setText(t("guide.no_results"))
        self.close_button.setText(t_button("common.close"))
        for col, key in enumerate(GUIDE_HEADER_KEYS):
            header_item = self.table.horizontalHeaderItem(col)
            if header_item is not None:
                header_item.setText(t(key))
        for row, (code, severity) in enumerate(GUIDE_SPECS):
            sev_item = self.table.item(row, COL_SEVERITY)
            meaning_item = self.table.item(row, COL_MEANING)
            how_item = self.table.item(row, COL_HOW)
            if sev_item is not None:
                sev_item.setText(t(f"severity.{severity}"))
            if meaning_item is not None:
                meaning_item.setText(t(f"guide.{code}.meaning"))
            if how_item is not None:
                how_item.setText(t(f"guide.{code}.how"))
        self.apply_filter()
        self.table.resizeRowsToContents()
