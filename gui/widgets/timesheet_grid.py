"""Lưới chấm công 31 ngày tương tác cho Tab 2 (hỗ trợ chỉnh tay trực tiếp từng ô + cố định 4 cột định danh).

Tuân thủ chuẩn M5.1:
- Giữ đủ đệm ngang 14px (``AccountingItemDelegate``) và căn lề Tiêu đề = Ô dữ liệu (STT/Ngày 1..31 căn Giữa;
  Mã NV/Họ tên/Ca căn Trái; BL main/Tool điền/Chênh lệch căn Phải tabular).
- Hiện cột số dòng Qt song song cột STT; cố định 4 cột đầu khi bật ``freeze_columns``.
- Tô màu dịu theo bảng màu Light/Dark hiện hành: Chủ nhật, Ngày lễ, Chênh lệch ≠ 0.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics
from PySide6.QtWidgets import QAbstractItemView, QApplication, QWidget

from gui.formatting import DENSITY_COMFORTABLE, TablePreferences, format_number
from gui.i18n import i18n, t
from gui.theme import active_palette
from gui.widgets.accounting_table import tabular_font
from gui.widgets.frozen_table_view import FrozenColumnTableView
from workflows.timesheet_workflow import FLAG_NOT_IN_REFERENCE, MAX_DAYS, BccotSession

COL_STT, COL_ID, COL_NAME, COL_CA = 0, 1, 2, 3
FIRST_DAY_COL = 4
COL_TARGET = FIRST_DAY_COL + MAX_DAYS
COL_PLANNED = COL_TARGET + 1
COL_DIFF = COL_TARGET + 2
TOTAL_COLS = COL_DIFF + 1
FROZEN_IDENTITY_COLS = 4

DAY_COL_WIDTH = 64  # 64 - 28 (2 × 14px đệm ngang) = 36px: đủ hiển thị "0,63", "Wed", "CN", "3,75" không cắt chữ
FIXED_WIDTHS: dict[int, int] = {
    COL_STT: 58,
    COL_ID: 96,
    COL_NAME: 185,
    COL_CA: 138,
    COL_TARGET: 108,
    COL_PLANNED: 96,
    COL_DIFF: 96,
}

_Index = QModelIndex | QPersistentModelIndex
EditCallback = Callable[[int, int, int, Any], bool]


def _col_alignment(col: int) -> int:
    if col in (COL_STT,) or FIRST_DAY_COL <= col < COL_TARGET:
        return int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
    if col >= COL_TARGET:
        return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)


def _format_day_cell(value: Any, prefs: TablePreferences) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (Decimal, int, float)):
        if Decimal(str(value)) == 0:
            return ""
        return format_number(value, prefs.number_style, None)
    return str(value)


class TimesheetGridModel(QAbstractTableModel):
    """Model cho lưới 31 ngày (mỗi nhân viên 4 dòng Ca 1..Ca 4), cho phép chỉnh tay trực tiếp ô ngày."""

    def __init__(self, on_edit: EditCallback | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session: BccotSession | None = None
        self._on_edit = on_edit
        self._prefs = TablePreferences()
        self._number_font = tabular_font(QApplication.font())

    def set_session(self, session: BccotSession | None) -> None:
        self.beginResetModel()
        self._session = session
        self.endResetModel()
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, FIRST_DAY_COL, COL_TARGET - 1)

    def set_preferences(self, prefs: TablePreferences) -> None:
        self._prefs = prefs
        self._emit_all()

    def refresh_fonts(self, base_font) -> None:
        self._number_font = tabular_font(base_font)
        self._emit_all()

    def retranslate(self) -> None:
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, TOTAL_COLS - 1)
        self._emit_all()

    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: N802, B008
        if parent.isValid() or self._session is None:
            return 0
        return len(self._session.preview)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else TOTAL_COLS

    def flags(self, index: _Index) -> Qt.ItemFlag:  # noqa: N802
        base = super().flags(index)
        if not index.isValid() or self._session is None:
            return base
        col = index.column()
        if FIRST_DAY_COL <= col < COL_TARGET:
            day = col - FIRST_DAY_COL + 1
            row = self._session.preview[index.row()]
            if day <= self._session.calendar.days_in_month and FLAG_NOT_IN_REFERENCE not in row.flags:
                return base | Qt.ItemFlag.ItemIsEditable
        return base

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or self._session is None:
            return None
        row = self._session.preview[index.row()]
        cal = self._session.calendar
        col = index.column()
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _col_alignment(col)
        if role == Qt.ItemDataRole.FontRole and (col == COL_STT or col >= FIRST_DAY_COL):
            return self._number_font
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return self._cell_text(row, col, for_edit=(role == Qt.ItemDataRole.EditRole))
        if role == Qt.ItemDataRole.BackgroundRole:
            return self._cell_bg(row, col, cal)
        if role == Qt.ItemDataRole.ForegroundRole:
            return self._cell_fg(row, col, cal)
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._cell_tooltip(row, col, cal)
        return None

    def setData(self, index: _Index, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:  # noqa: N802
        if role != Qt.ItemDataRole.EditRole or not index.isValid() or self._session is None or self._on_edit is None:
            return False
        col = index.column()
        if not (FIRST_DAY_COL <= col < COL_TARGET):
            return False
        row = self._session.preview[index.row()]
        day = col - FIRST_DAY_COL + 1
        return bool(self._on_edit(row.emp_index, row.ca, day, value))

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:  # noqa: N802
        if orientation == Qt.Orientation.Vertical:
            if role == Qt.ItemDataRole.DisplayRole:
                return str(section + 1)
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignCenter)
            return self._number_font if role == Qt.ItemDataRole.FontRole else None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _col_alignment(section)
        if role == Qt.ItemDataRole.DisplayRole:
            if section == COL_STT:
                return t("timesheet.col.stt")
            if section == COL_ID:
                return t("timesheet.col.employee_id")
            if section == COL_NAME:
                return t("timesheet.col.name")
            if section == COL_CA:
                return t("timesheet.col.ca")
            if FIRST_DAY_COL <= section < COL_TARGET:
                day = section - FIRST_DAY_COL + 1
                if self._session is not None and day <= self._session.calendar.days_in_month:
                    cal = self._session.calendar
                    wd = date(cal.year, cal.month, day).weekday()
                    return f"{day}\n{t(f'timesheet_ui.weekday.{wd}')}"
                return str(day)
            if section == COL_TARGET:
                return t("timesheet.col.target")
            if section == COL_PLANNED:
                return t("timesheet.col.planned")
            if section == COL_DIFF:
                return t("timesheet.col.diff")
        if role == Qt.ItemDataRole.ToolTipRole and FIRST_DAY_COL <= section < COL_TARGET and self._session is not None:
            day = section - FIRST_DAY_COL + 1
            cal = self._session.calendar
            if day <= cal.days_in_month:
                if day in cal.holidays:
                    return t("timesheet_ui.tip.holiday", day=day, name=cal.holidays[day])
                if day in cal.workday_overrides:
                    return t("timesheet_ui.tip.workday_override", day=day, name=cal.workday_overrides[day])
                if cal.is_rest_day(day):
                    return t("timesheet_ui.tip.sunday", day=day)
        return None

    # --------------------------------------------------------------- helpers
    def _cell_text(self, row: Any, col: int, *, for_edit: bool) -> str:
        if col == COL_STT:
            return str(row.emp_index + 1) if row.ca == 1 else ""
        if col == COL_ID:
            return row.employee_id if row.ca == 1 else ""
        if col == COL_NAME:
            shown = row.name if self._prefs.vni_preview else (row.raw_name or row.name)
            return shown if row.ca == 1 else ""
        if col == COL_CA:
            return t(f"timesheet.ca.{row.ca}")
        if FIRST_DAY_COL <= col < COL_TARGET:
            val = row.days[col - FIRST_DAY_COL]
            return _format_day_cell(val, self._prefs)
        if col == COL_TARGET:
            return format_number(row.target, self._prefs.number_style, None)
        if col == COL_PLANNED:
            return format_number(row.planned, self._prefs.number_style, None)
        if col == COL_DIFF:
            return format_number(row.diff, self._prefs.number_style, None)
        return ""

    def _cell_bg(self, row: Any, col: int, cal: Any) -> QBrush | None:
        pal = active_palette()
        if col >= COL_TARGET and row.highlight:
            return QBrush(QColor(pal.warn_bg))
        if FIRST_DAY_COL <= col < COL_TARGET:
            day = col - FIRST_DAY_COL + 1
            if day > cal.days_in_month:
                return QBrush(QColor(pal.surface_alt))
            if cal.is_holiday(day):
                return QBrush(QColor(pal.accent_soft))
            if day in cal.workday_overrides:
                return QBrush(QColor(pal.override_bg))
            if cal.is_rest_day(day):
                return QBrush(QColor(pal.sunday_bg))
        return None

    def _cell_fg(self, row: Any, col: int, cal: Any) -> QColor | None:
        pal = active_palette()
        if FIRST_DAY_COL <= col < COL_TARGET and (col - FIRST_DAY_COL + 1) > cal.days_in_month:
            return QColor(pal.text_disabled)
        if col == COL_DIFF and row.diff is not None and row.diff != 0:
            return QColor(pal.warning)
        if col >= COL_TARGET and self._prefs.number_style.zero_as_dash:
            val = {COL_TARGET: row.target, COL_PLANNED: row.planned, COL_DIFF: row.diff}.get(col)
            if val == 0:
                return QColor(pal.text_disabled)
        return None

    def _cell_tooltip(self, row: Any, col: int, cal: Any) -> str | None:
        if FIRST_DAY_COL <= col < COL_TARGET:
            day = col - FIRST_DAY_COL + 1
            if day > cal.days_in_month:
                return None
            if day in cal.holidays:
                return t("timesheet_ui.tip.holiday", day=day, name=cal.holidays[day])
            if day in cal.workday_overrides:
                return t("timesheet_ui.tip.workday_override", day=day, name=cal.workday_overrides[day])
            if cal.is_rest_day(day):
                return t("timesheet_ui.tip.sunday", day=day)
        if col >= COL_TARGET and row.flags:
            return "; ".join(t(f"timesheet.flag.{flag}") for flag in row.flags)
        return None

    def _emit_all(self) -> None:
        rows = self.rowCount()
        if rows > 0:
            self.dataChanged.emit(self.index(0, 0), self.index(rows - 1, TOTAL_COLS - 1))


class TimesheetGridView(FrozenColumnTableView):
    """Bảng lưới chấm công 31 ngày (giữ nguyên đệm 14px & căn lề Header = Cell chuẩn M5.1)."""

    def __init__(self, on_edit: EditCallback | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._preferences = TablePreferences()
        self._grid_model = TimesheetGridModel(on_edit, self)
        self.setModel(self._grid_model)
        self.verticalHeader().setVisible(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self._apply_initial_widths()
        self.apply_preferences(self._preferences)
        i18n.language_changed.connect(self._grid_model.retranslate)

    @property
    def grid_model(self) -> TimesheetGridModel:
        return self._grid_model

    def set_session(self, session: BccotSession | None) -> None:
        self._grid_model.set_session(session)
        self._sync_header_height()
        self._apply_freeze()

    def apply_preferences(self, prefs: TablePreferences) -> None:
        self._preferences = prefs
        self._grid_model.set_preferences(prefs)
        self.set_zebra(prefs.zebra)
        extra = 16 if prefs.density == DENSITY_COMFORTABLE else 10
        self.set_row_height(QFontMetrics(self.font()).height() + extra)
        self._sync_header_height()
        self._apply_freeze()

    def select_row(self, row_index: int) -> None:
        if 0 <= row_index < self._grid_model.rowCount():
            idx = self._grid_model.index(row_index, FIRST_DAY_COL)
            self.setCurrentIndex(idx)
            self.scrollTo(idx)

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._grid_model.refresh_fonts(self.font())
            self.apply_preferences(self._preferences)

    def _sync_header_height(self) -> None:
        header_font = QFont(self.font())
        header_font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(header_font)
        # Đủ 2 dòng (Ngày + Thứ) + 12px đệm dọc QSS + 4px thoáng trên mọi mức Font Scale 90%–140%
        self.set_header_height(metrics.lineSpacing() * 2 + 16)

    def _apply_initial_widths(self) -> None:
        for col in range(TOTAL_COLS):
            width = FIXED_WIDTHS.get(col, DAY_COL_WIDTH)
            self.setColumnWidth(col, width)

    def _apply_freeze(self) -> None:
        self.set_frozen_count(FROZEN_IDENTITY_COLS if self._preferences.freeze_columns else 0)
