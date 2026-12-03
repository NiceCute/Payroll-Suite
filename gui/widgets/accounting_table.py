"""DataGrid chuẩn kế toán dùng chung cho mọi tab (M6).

- Độ rộng cột gợi ý chỉ tính **1 lần** trong ``set_data`` (giới hạn ``min_width``/``max_width``);
  sau đó tôn trọng 100% thao tác kéo của người dùng — đổi theme/cỡ chữ không đụng tới độ rộng; đổi ngôn ngữ
  chỉ nới cột CHƯA từng bị kéo tay khi tiêu đề mới dài hơn (không bao giờ thu hẹp).
- Bảng chính hiện cột số dòng của Qt (``verticalHeader``) song song cột ``STT`` như thiết kế ban đầu.
- Quy chuẩn căn lề đồng bộ 100% giữa tiêu đề cột (Header) và ô dữ liệu (Cell), đệm ngang 14px:
  + Cột mã/nhãn ngắn (``STT``, ``Mã``, ``Mức độ`` / ``kind="center"``): căn **Giữa**.
  + Cột chữ/định danh/trạng thái (``Số thẻ``, ``Họ tên``, ``Số TK``, ``Trạng thái``, ``Mô tả``): căn **Trái**.
  + Cột số (``Số tiền``, ``Tool điền``, ``Chênh lệch`` / ``kind="money"`` / ``"number"``): căn **Phải**,
    chữ số thẳng cột (tabular-nums).
- Cột ``kind="status"`` hiển thị ``● Ghi``: chỉ chấm tròn mang màu ngữ nghĩa
  (Xanh ngọc / Vàng hổ phách / Xám / Đỏ san hô), chữ trung tính dịu mắt.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics
from PySide6.QtWidgets import QApplication, QWidget

from gui.formatting import DENSITY_COMFORTABLE, NumberStyle, TablePreferences, format_number, to_decimal
from gui.i18n import i18n, t
from gui.theme import active_palette, badge_colors
from gui.widgets.badge_delegate import CELL_HPAD, DOT_EXTRA_WIDTH, DOT_TONE_ROLE, tone_for_status
from gui.widgets.frozen_table_view import FrozenColumnTableView

KIND_TEXT = "text"
KIND_CENTER = "center"
KIND_STATUS = "status"
KIND_NUMBER = "number"
KIND_MONEY = "money"
NUMERIC_KINDS = frozenset({KIND_NUMBER, KIND_MONEY})
CENTER_KEYS = frozenset({"stt", "no", "code", "severity"})
STATUS_LINE_KEYS = frozenset({"WRITE", "SKIP", "PENDING", "INVALID"})

RAW_VALUE_ROLE = Qt.ItemDataRole.UserRole + 1
WIDTH_SAMPLE_ROWS = 300
CELL_PADDING = CELL_HPAD * 2 + 4
STATUS_EXTRA_PADDING = DOT_EXTRA_WIDTH + 2
DEFAULT_IDENTITY_COLUMNS = 3

_Index = QModelIndex | QPersistentModelIndex


@dataclass(frozen=True)
class ColumnSpec:
    """Mô tả 1 cột: khóa dữ liệu, khóa i18n của tiêu đề, kiểu hiển thị, căn lề và giới hạn độ rộng."""

    key: str
    header_key: str
    kind: str = KIND_TEXT
    decimals: int | None = None
    min_width: int = 56
    max_width: int = 360
    align: str | None = None  # "left" | "center" | "right" | None (tự suy theo quy chuẩn kế toán)

    @property
    def is_numeric(self) -> bool:
        return self.kind in NUMERIC_KINDS

    @property
    def is_center_code(self) -> bool:
        return self.kind == KIND_CENTER or self.key in CENTER_KEYS

    @property
    def horizontal_alignment(self) -> Qt.AlignmentFlag:
        if self.align == "center" or (self.align is None and self.is_center_code):
            return Qt.AlignmentFlag.AlignHCenter
        if self.align == "right" or (self.align is None and self.is_numeric):
            return Qt.AlignmentFlag.AlignRight
        return Qt.AlignmentFlag.AlignLeft

    @property
    def text_alignment(self) -> int:
        return int(self.horizontal_alignment | Qt.AlignmentFlag.AlignVCenter)


def tabular_font(base: QFont) -> QFont:
    """Font chữ số thẳng cột: bật OpenType ``tnum`` nếu Qt hỗ trợ, ngược lại giữ font hệ thống."""
    font = QFont(base)
    try:
        font.setFeature(QFont.Tag("tnum"), 1)
    except (AttributeError, TypeError):  # Qt < 6.7
        pass
    return font


class AccountingTableModel(QAbstractTableModel):
    """Model chỉ đọc: hàng là ``Mapping[key, value]``; giá trị gốc không bao giờ bị sửa."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._columns: tuple[ColumnSpec, ...] = ()
        self._rows: list[Mapping[str, Any]] = []
        self._style = NumberStyle()
        self._muted = QColor("#9AA3AE")
        self._number_font = tabular_font(QApplication.font())

    # ------------------------------------------------------------------ API
    @property
    def columns(self) -> tuple[ColumnSpec, ...]:
        return self._columns

    def set_data(self, columns: Sequence[ColumnSpec], rows: Sequence[Mapping[str, Any]]) -> None:
        self.beginResetModel()
        self._columns = tuple(columns)
        self._rows = list(rows)
        self.endResetModel()

    def set_number_style(self, style: NumberStyle) -> None:
        if style != self._style:
            self._style = style
            self._emit_all_changed()

    def set_muted_color(self, color: str) -> None:
        self._muted = QColor(color)
        self._emit_all_changed()

    def refresh_fonts(self, base: QFont) -> None:
        self._number_font = tabular_font(base)
        self._emit_all_changed()

    def retranslate(self) -> None:
        if self._columns:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(self._columns) - 1)
            if any(col.kind == KIND_STATUS for col in self._columns):
                self._emit_all_changed()

    def raw_value(self, row: int, key: str) -> Any:
        return self._rows[row].get(key)

    def display_text(self, row: int, column: int) -> str:
        spec = self._columns[column]
        value = self._rows[row].get(spec.key)
        if spec.kind == KIND_STATUS:
            raw = "" if value is None else str(value)
            return t(f"line.{raw}") if raw in STATUS_LINE_KEYS else raw
        if spec.is_numeric and not spec.is_center_code:
            return format_number(value, self._style, spec.decimals)
        return "" if value is None else str(value)

    # ------------------------------------------------------------- Qt model
    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else len(self._columns)

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        spec = self._columns[index.column()]
        row_data = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return self.display_text(index.row(), index.column())
        if role == RAW_VALUE_ROLE:
            return row_data.get(spec.key)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return spec.text_alignment
        if role == DOT_TONE_ROLE and spec.kind == KIND_STATUS:
            explicit_tone = row_data.get(f"{spec.key}_tone")
            raw = row_data.get(spec.key)
            return explicit_tone if isinstance(explicit_tone, str) else tone_for_status("" if raw is None else str(raw))
        if role == Qt.ItemDataRole.ToolTipRole:
            tip = row_data.get(f"{spec.key}_tooltip") or row_data.get("_tooltip")
            return str(tip) if tip else None
        if role == Qt.ItemDataRole.BackgroundRole:
            tone = row_data.get("_row_tone")
            if isinstance(tone, str) and tone:
                _fg, bg_hex = badge_colors(active_palette(), tone)
                return QBrush(QColor(bg_hex))
        if role == Qt.ItemDataRole.FontRole and (spec.is_numeric or spec.is_center_code):
            return self._number_font
        if (
            role == Qt.ItemDataRole.ForegroundRole
            and spec.is_numeric
            and not spec.is_center_code
            and self._style.zero_as_dash
        ):
            if to_decimal(row_data.get(spec.key)) == 0:
                return self._muted
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:  # noqa: N802
        if orientation == Qt.Orientation.Vertical:
            if role == Qt.ItemDataRole.DisplayRole:
                return str(section + 1)
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignCenter)
            return self._number_font if role == Qt.ItemDataRole.FontRole else None
        if not 0 <= section < len(self._columns):
            return None
        spec = self._columns[section]
        if role == Qt.ItemDataRole.DisplayRole:
            return t(spec.header_key)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return spec.text_alignment
        return None

    def _emit_all_changed(self) -> None:
        if self._rows and self._columns:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, len(self._columns) - 1))


class AccountingTable(FrozenColumnTableView):
    """Bảng kế toán hoàn chỉnh: gọi ``set_data`` để nạp, ``apply_preferences`` khi đổi Cài đặt."""

    def __init__(self, parent: QWidget | None = None, identity_columns: int = DEFAULT_IDENTITY_COLUMNS) -> None:
        super().__init__(parent)
        self._identity_columns = max(0, identity_columns)
        self._preferences = TablePreferences()
        self._auto_sizing = False
        self._user_sized: set[int] = set()  # cột người dùng đã tự kéo → không bao giờ tự đổi độ rộng
        self._table_model = AccountingTableModel(self)
        self.setModel(self._table_model)
        self.verticalHeader().setVisible(True)  # cột số dòng Qt bên trái, song song cột STT (bảng phủ vẫn ẩn)
        self.apply_preferences(self._preferences)
        i18n.language_changed.connect(self._table_model.retranslate)
        i18n.language_changed.connect(self._fit_headers_after_retranslate)
        self.horizontalHeader().sectionResized.connect(self._on_section_resized)

    @property
    def table_model(self) -> AccountingTableModel:
        return self._table_model

    @property
    def preferences(self) -> TablePreferences:
        return self._preferences

    def set_identity_columns(self, count: int) -> None:
        self._identity_columns = max(0, count)
        self._apply_freeze()

    def set_data(self, columns: Sequence[ColumnSpec], rows: Sequence[Mapping[str, Any]]) -> None:
        """Nạp bộ dữ liệu mới — nơi DUY NHẤT tính độ rộng cột gợi ý."""
        self._table_model.set_data(columns, rows)
        self._user_sized.clear()
        self._auto_fit_columns_once()
        self._apply_freeze()

    def apply_preferences(self, preferences: TablePreferences) -> None:
        """Áp tùy chọn hiển thị; KHÔNG bao giờ thay đổi độ rộng cột người dùng đã kéo."""
        self._preferences = preferences
        self._table_model.set_number_style(preferences.number_style)
        self.set_zebra(preferences.zebra)
        self._apply_row_height()
        self._apply_freeze()

    def set_muted_color(self, color: str) -> None:
        self._table_model.set_muted_color(color)

    def row_height(self) -> int:
        return self.verticalHeader().defaultSectionSize()

    # ------------------------------------------------------------- internal
    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 — API Qt
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._table_model.refresh_fonts(self.font())
            self._apply_row_height()

    def _apply_row_height(self) -> None:
        extra = 16 if self._preferences.density == DENSITY_COMFORTABLE else 10
        self.set_row_height(QFontMetrics(self.font()).height() + extra)

    def _apply_freeze(self) -> None:
        self.set_frozen_count(self._identity_columns if self._preferences.freeze_columns else 0)

    def _on_section_resized(self, index: int, _old: int, _new: int) -> None:
        if not self._auto_sizing:
            self._user_sized.add(index)

    def _header_metrics(self) -> QFontMetrics:
        header_font = QFont(self.horizontalHeader().font())
        header_font.setBold(True)
        return QFontMetrics(header_font)

    def _set_auto_width(self, column: int, width: int) -> None:
        self._auto_sizing = True
        try:
            self.setColumnWidth(column, width)
        finally:
            self._auto_sizing = False

    def _fit_headers_after_retranslate(self, *_args: object) -> None:
        """Đổi ngôn ngữ: chỉ NỚI cột chưa bị người dùng kéo để tiêu đề mới không bị cắt chữ."""
        metrics = self._header_metrics()
        for column, spec in enumerate(self._table_model.columns):
            if column in self._user_sized:
                continue
            needed = min(spec.max_width, metrics.horizontalAdvance(t(spec.header_key)) + CELL_PADDING)
            if needed > self.columnWidth(column):
                self._set_auto_width(column, needed)

    def _auto_fit_columns_once(self) -> None:
        model = self._table_model
        body_metrics = QFontMetrics(self.font())
        number_metrics = QFontMetrics(tabular_font(self.font()))
        header_metrics = self._header_metrics()
        sample = min(model.rowCount(), WIDTH_SAMPLE_ROWS)
        for column, spec in enumerate(model.columns):
            metrics = number_metrics if spec.is_numeric else body_metrics
            widest = header_metrics.horizontalAdvance(t(spec.header_key))
            extra = CELL_PADDING + (STATUS_EXTRA_PADDING if spec.kind == KIND_STATUS else 0)
            for row in range(sample):
                widest = max(widest, metrics.horizontalAdvance(model.display_text(row, column)))
            self._set_auto_width(column, max(spec.min_width, min(spec.max_width, widest + extra)))
