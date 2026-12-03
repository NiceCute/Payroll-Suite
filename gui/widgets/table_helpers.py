"""Tiện ích gọn cho QTableWidget / QWidget (tạm dừng vẽ khi nạp hàng loạt, đưa cuộn về đầu, vẽ lại QSS)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QTableWidget, QWidget


def repolish(widget: QWidget) -> None:
    """Áp lại kiểu QSS cho 1 widget sau khi đổi thuộc tính động (vd: ``state``)."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


@contextmanager
def paused_updates(widget: QWidget) -> Iterator[None]:
    """Tạm khóa vẽ lại khi nạp nhiều dòng/widget con rồi bật lại 1 lần để tránh giật bố cục."""
    was_enabled = widget.updatesEnabled()
    if was_enabled:
        widget.setUpdatesEnabled(False)
    try:
        yield
    finally:
        if was_enabled:
            widget.setUpdatesEnabled(True)


def reset_table_scroll(table: QTableWidget) -> None:
    """Xóa vùng chọn/ô hiện hành và đưa thanh cuộn ngang/dọc của bảng về đúng đầu (0, 0)."""
    table.clearSelection()
    table.setCurrentCell(-1, -1)
    table.horizontalScrollBar().setValue(0)
    table.verticalScrollBar().setValue(0)
    QTimer.singleShot(0, table, lambda: table.horizontalScrollBar().setValue(0))
