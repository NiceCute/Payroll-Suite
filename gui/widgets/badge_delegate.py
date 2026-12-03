"""Delegate vẽ ô bảng chuẩn kế toán: đệm ngang đồng bộ với Header + 2 kiểu nhấn màu tiết chế.

- Mọi ô dữ liệu có đúng ``CELL_HPAD = 14`` px đệm trái/phải — khớp với ``QHeaderView::section { padding: 6px 14px }``
  nên tiêu đề và dữ liệu thẳng hàng tuyệt đối ở cả 3 chế độ căn Giữa / Trái / Phải.
- ``DOT_TONE_ROLE`` (cột Trạng thái của bảng chính): chấm tròn màu nhỏ + chữ trung tính (kiểu Linear).
- ``BADGE_TONE_ROLE`` (cột Mức độ / Mã trong ngăn ngoại lệ): nhãn bo góc nền tint siêu mềm.
  Tông ``neutral`` = chữ đậm đơn sắc trên nền xám rất nhẹ (dùng cho cột Mã X1–X10).
- Màu lấy theo bảng màu Sáng/Tối hiện hành (``active_palette()``), đổi theme là cập nhật tức thì.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QFontMetricsF, QIcon, QPaintDevice, QPainter
from PySide6.QtWidgets import (
    QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView, QWidget,
)

from gui.theme import active_palette, badge_colors, dot_color

BADGE_TONE_ROLE = Qt.ItemDataRole.UserRole + 2
DOT_TONE_ROLE = Qt.ItemDataRole.UserRole + 3
CELL_HPAD = 14
CELL_VPAD = 6
PILL_HPAD = 8
PILL_RADIUS = 5.0
DOT_SIZE = 7
DOT_GAP = 8
DOT_EXTRA_WIDTH = DOT_SIZE + DOT_GAP

ERROR_CODES = frozenset({"X7", "X8"})
WARNING_CODES = frozenset({"X1", "X2", "X3", "X4", "X5", "X6", "X9", "X10"})

_Index = QModelIndex | QPersistentModelIndex


def tone_for_exception(code: str = "", severity: str = "") -> str:
    """Ánh xạ mã ngoại lệ (X1–X10) / mức độ sang tông màu ngữ nghĩa."""
    sev = severity.strip().upper()
    norm_code = code.strip().upper()
    if sev in {"BLOCKER", "ERROR"} or norm_code in ERROR_CODES:
        return "error"
    if sev == "WARNING" or norm_code in WARNING_CODES:
        return "warning"
    return "neutral"


def tone_for_status(status_key: str) -> str:
    """Ánh xạ mã trạng thái dòng sang tông màu ngữ nghĩa."""
    key = status_key.strip().upper()
    if key in {"WRITE", "OK", "VALID", "READY"}:
        return "success"
    if key in {"PENDING", "WARNING", "WARN"}:
        return "warning"
    if key in {"INVALID", "ERROR", "BLOCKED", "BLOCKER"}:
        return "error"
    return "neutral"


def _tone(index: _Index, role: int) -> str:
    value = index.data(role)
    return value if isinstance(value, str) else ""


def _font_metrics(font: QFont, device: QPaintDevice | None) -> QFontMetricsF:
    return QFontMetricsF(font, device) if device is not None else QFontMetricsF(font)


def _text_width(metrics: QFontMetricsF, text: str, extra: int = 2) -> int:
    return math.ceil(max(metrics.horizontalAdvance(text), metrics.boundingRect(text).width())) + extra


def _aligned_left(rect: QRect, content_width: float, align: Qt.AlignmentFlag) -> float:
    if align & Qt.AlignmentFlag.AlignHCenter:
        return rect.left() + (rect.width() - content_width) / 2.0
    if align & Qt.AlignmentFlag.AlignRight:
        return float(rect.right() + 1 - content_width)
    return float(rect.left())


class AccountingItemDelegate(QStyledItemDelegate):
    """Vẽ ô bảng với đệm ngang chuẩn 14px, chấm trạng thái và nhãn màu dịu."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: _Index) -> None:
        bg_opt = QStyleOptionViewItem(option)
        self.initStyleOption(bg_opt, index)
        bg_opt.text = ""
        bg_opt.icon = QIcon()
        style = option.widget.style() if option.widget is not None else QApplication.style()
        style.drawPrimitive(QStyle.PrimitiveElement.PE_PanelItemViewItem, bg_opt, painter, option.widget)

        raw_text = index.data(Qt.ItemDataRole.DisplayRole)
        text = "" if raw_text is None else str(raw_text)
        if not text:
            return
        rect = option.rect.adjusted(CELL_HPAD, 0, -CELL_HPAD, 0)
        if rect.width() <= 2:
            return

        align_data = index.data(Qt.ItemDataRole.TextAlignmentRole)
        align = (
            Qt.AlignmentFlag(int(align_data))
            if align_data is not None
            else (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        )
        palette = active_palette()
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            if dot_tone := _tone(index, DOT_TONE_ROLE):
                self._paint_dot(painter, rect, text, align, dot_tone, index, option, palette)
            elif badge_tone := _tone(index, BADGE_TONE_ROLE):
                self._paint_badge(painter, rect, text, align, badge_tone, index, option, palette)
            else:
                self._paint_text(painter, rect, text, align, index, option, palette)
        finally:
            painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: _Index) -> QSize:  # noqa: N802 — API Qt
        base = super().sizeHint(option, index)
        has_badge = bool(_tone(index, BADGE_TONE_ROLE))
        has_dot = bool(_tone(index, DOT_TONE_ROLE))
        raw_text = index.data(Qt.ItemDataRole.DisplayRole)
        text = "" if raw_text is None else str(raw_text)
        font = QFont(index.data(Qt.ItemDataRole.FontRole) or option.font)
        device = option.widget if option.widget is not None else None
        if has_badge:
            font.setWeight(QFont.Weight.DemiBold)
            metrics = _font_metrics(font, device)
            text_w = _text_width(metrics, text, extra=4)
            width = text_w + CELL_HPAD * 2 + PILL_HPAD * 2 + 6
            return QSize(max(base.width(), width), max(base.height(), math.ceil(metrics.height()) + 10, 28))
        if has_dot:
            metrics = _font_metrics(font, device)
            text_w = _text_width(metrics, text, extra=2)
            width = text_w + CELL_HPAD * 2 + DOT_EXTRA_WIDTH + 2
            return QSize(max(base.width() + CELL_HPAD * 2 + DOT_EXTRA_WIDTH, width), max(base.height(), 28))
        wrap = bool(option.features & QStyleOptionViewItem.ViewItemFeature.WrapText)
        if not wrap:
            metrics = _font_metrics(font, device)
            text_w = _text_width(metrics, text, extra=2)
            return QSize(max(base.width() + CELL_HPAD * 2, text_w + CELL_HPAD * 2), max(base.height(), 28))
        col_width = (
            option.widget.columnWidth(index.column())
            if isinstance(option.widget, QTableView)
            else option.rect.width()
        )
        avail_w = max(80, col_width - CELL_HPAD * 2 - 4)
        bounds = QFontMetrics(font).boundingRect(0, 0, avail_w, 2000, int(Qt.TextFlag.TextWordWrap), text)
        return QSize(base.width() + CELL_HPAD * 2, max(34, bounds.height() + CELL_VPAD * 2 + 12))

    # --------------------------------------------------------------- internal
    @staticmethod
    def _paint_dot(painter: QPainter, rect: QRect, text: str, align: Qt.AlignmentFlag, tone: str,
                   index: _Index, option: QStyleOptionViewItem, palette) -> None:
        font = QFont(index.data(Qt.ItemDataRole.FontRole) or option.font)
        painter.setFont(font)
        metrics = _font_metrics(font, painter.device())
        text_room = max(4.0, float(rect.width() - DOT_EXTRA_WIDTH))
        text_w = _text_width(metrics, text, extra=2)
        display = (
            metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(4.0, text_room - 2.0))
            if text_w > text_room
            else text
        )
        shown_w = min(text_room, float(_text_width(metrics, display, extra=2)))
        left = _aligned_left(rect, DOT_EXTRA_WIDTH + shown_w, align)
        top = rect.top() + (rect.height() - DOT_SIZE) / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(dot_color(palette, tone)))
        painter.drawEllipse(QRectF(left, top, DOT_SIZE, DOT_SIZE))
        painter.setPen(QColor(palette.text))
        text_left = left + DOT_EXTRA_WIDTH
        text_rect = QRectF(text_left, rect.top(), max(4.0, rect.right() + 1 - text_left), rect.height())
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), display)

    @staticmethod
    def _paint_badge(painter: QPainter, rect: QRect, text: str, align: Qt.AlignmentFlag, tone: str,
                     index: _Index, option: QStyleOptionViewItem, palette) -> None:
        fg_hex, bg_hex = badge_colors(palette, tone)
        font = QFont(index.data(Qt.ItemDataRole.FontRole) or option.font)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = _font_metrics(font, painter.device())
        text_w = _text_width(metrics, text, extra=4)
        pill_w = min(float(rect.width()), float(text_w + PILL_HPAD * 2))
        pill_h = min(float(max(16, rect.height() - 8)), float(max(20, math.ceil(metrics.height()) + 2)))
        x = _aligned_left(rect, pill_w, align)
        y = rect.top() + (rect.height() - pill_h) / 2.0
        pill_rect = QRectF(x, y, pill_w, pill_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg_hex))
        painter.drawRoundedRect(pill_rect, PILL_RADIUS, PILL_RADIUS)
        painter.setPen(QColor(fg_hex))
        pad = min(float(PILL_HPAD - 2), max(0.0, (pill_w - 4.0) / 2.0))
        inner = pill_rect.adjusted(pad, 0.0, -pad, 0.0)
        display = (
            metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(4.0, inner.width() - 2.0))
            if text_w > inner.width()
            else text
        )
        painter.drawText(inner, int(Qt.AlignmentFlag.AlignCenter), display)

    @staticmethod
    def _paint_text(painter: QPainter, rect: QRect, text: str, align: Qt.AlignmentFlag,
                    index: _Index, option: QStyleOptionViewItem, palette) -> None:
        font = QFont(index.data(Qt.ItemDataRole.FontRole) or option.font)
        fg = index.data(Qt.ItemDataRole.ForegroundRole)
        color = fg if isinstance(fg, QColor) else QColor(fg) if isinstance(fg, str) else QColor(palette.text)
        painter.setFont(font)
        painter.setPen(color)
        wrap = bool(option.features & QStyleOptionViewItem.ViewItemFeature.WrapText)
        if wrap:
            wrap_rect = rect.adjusted(0, CELL_VPAD, 0, -CELL_VPAD)
            painter.drawText(wrap_rect, int(align | Qt.TextFlag.TextWordWrap), text)
        else:
            metrics = _font_metrics(font, painter.device())
            text_w = _text_width(metrics, text, extra=2)
            display = (
                metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(4.0, float(rect.width()) - 2.0))
                if text_w > rect.width()
                else text
            )
            painter.drawText(QRectF(rect), int(align), display)
