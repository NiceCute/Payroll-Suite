"""Chụp ảnh công thức + giá trị của workbook qua Excel COM CHỈ ĐỌC (``inspect_formulas_via_com``).

Dùng cho: (1) ``bccot_parser`` đọc cấu trúc ``B_CC+OT`` (xlrd không đọc được công thức ``.xls``);
(2) baseline trước khi ghi ``IN_PLACE_ATOMIC`` (chụp từ bản BACKUP — đồng thời chứng minh backup mở được);
(3) kiểm tra đối chiếu sau ghi. Workbook mở ``ReadOnly=True``; ``CalculateFull`` chỉ tính trong RAM, không lưu.
A-20: Đọc thêm ``.Value`` cột B (từ dòng 6) để giữ nguyên ô kiểu Ngày (``4/7/2012``) thay vì số serial ``41094``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from core.com_session import excel_application, open_workbook, used_extent
from core.file_guard import file_sha256
from core.i18n_catalog import tr
from core.logger import get_logger

_log = get_logger(__name__)

#: Mã lỗi Excel mà COM trả về trong ``Value2`` (CVErr) → chuỗi hiển thị.
ERROR_CODES: dict[int, str] = {
    -2146826288: "#NULL!", -2146826281: "#DIV/0!", -2146826273: "#VALUE!", -2146826265: "#REF!",
    -2146826259: "#NAME?", -2146826252: "#NUM!", -2146826246: "#N/A",
}
CRITICAL_ERRORS: frozenset[str] = frozenset({"#REF!", "#NAME?", "#VALUE!", "#N/A"})
CellKey = tuple[int, int]
_ID_COL_INDEX = 2
_ID_START_ROW = 6


def error_text(value: Any) -> str | None:
    """Chuỗi lỗi Excel nếu ``value`` là mã lỗi COM, ngược lại ``None``."""
    if isinstance(value, int) and not isinstance(value, bool):
        return ERROR_CODES.get(value)
    if isinstance(value, str) and value in ERROR_CODES.values():
        return value
    return None


def is_formula(text: Any) -> bool:
    return isinstance(text, str) and text.startswith("=")


@dataclass(frozen=True, slots=True)
class SheetSnapshot:
    name: str
    visible: int
    protected: bool
    formulas: tuple[tuple[Any, ...], ...]  # Mảng ``Formula`` (A1-based): công thức dạng chữ, hằng số dạng chuỗi
    values: tuple[tuple[Any, ...], ...]  # Mảng ``Value2`` (cột B dòng ≥ 6 giữ ``datetime`` nếu là ô Ngày)

    @property
    def n_rows(self) -> int:
        return len(self.formulas)

    @property
    def n_cols(self) -> int:
        return max((len(row) for row in self.formulas), default=0)

    def formula(self, row: int, col: int) -> str:
        if 1 <= row <= len(self.formulas) and 1 <= col <= len(self.formulas[row - 1]):
            value = self.formulas[row - 1][col - 1]
            return "" if value is None else str(value)
        return ""

    def value(self, row: int, col: int) -> Any:
        if 1 <= row <= len(self.values) and 1 <= col <= len(self.values[row - 1]):
            return self.values[row - 1][col - 1]
        return None

    def formula_cells(self) -> set[CellKey]:
        return {(r, c) for r, row in enumerate(self.formulas, 1) for c, text in enumerate(row, 1) if is_formula(text)}

    def formula_count(self) -> int:
        return sum(1 for row in self.formulas for text in row if is_formula(text))

    def error_cells(self) -> dict[CellKey, str]:
        """Ô CÔNG THỨC đang trả lỗi (#REF!, #N/A...). Hằng số trùng mã lỗi không bị tính."""
        result: dict[CellKey, str] = {}
        for r, c in self.formula_cells():
            err = error_text(self.value(r, c))
            if err:
                result[(r, c)] = err
        return result


@dataclass(slots=True)
class FormulaSnapshot:
    path: Path
    sha256: str
    sheets: dict[str, SheetSnapshot] = field(default_factory=dict)  # Giữ đúng thứ tự sheet

    def sheet(self, name: str) -> SheetSnapshot:
        if name not in self.sheets:
            raise KeyError(tr("snapshot.err.missing_sheet", file=self.path.name, sheet=name))
        return self.sheets[name]

    def structure(self) -> list[tuple[str, int, bool]]:
        return [(s.name, s.visible, s.protected) for s in self.sheets.values()]

    def total_formula_count(self) -> int:
        return sum(s.formula_count() for s in self.sheets.values())

    def all_errors(self) -> dict[tuple[str, int, int], str]:
        return {(name, r, c): err for name, s in self.sheets.items() for (r, c), err in s.error_cells().items()}


def _as_grid(data: Any, n_rows: int, n_cols: int) -> tuple[tuple[Any, ...], ...]:
    if n_rows < 1 or n_cols < 1:
        return ()
    if not isinstance(data, tuple):
        return ((data,),)
    return tuple(tuple(row) for row in data)


def _pure_datetime(val: Any) -> datetime | date | None:
    """Chuyển ``pywintypes.datetime`` về ``datetime`` chuẩn Python (không giữ tham chiếu COM/tzinfo)."""
    if isinstance(val, datetime):
        return datetime(val.year, val.month, val.day, val.hour, val.minute, val.second)
    if isinstance(val, date):
        return date(val.year, val.month, val.day)
    return None


def _overlay_col_b_dates(
    sheet: Any,
    values: tuple[tuple[Any, ...], ...],
    n_rows: int,
    n_cols: int,
) -> tuple[tuple[Any, ...], ...]:
    """A-20: Đọc ``.Value`` cột B từ dòng 6; ô nào kiểu Ngày thì thay thế serial ``Value2`` bằng ``datetime``."""
    if n_rows < _ID_START_ROW or n_cols < _ID_COL_INDEX:
        return values
    c1 = c2 = col_b = None
    try:
        c1 = sheet.Cells(_ID_START_ROW, _ID_COL_INDEX)
        c2 = sheet.Cells(n_rows, _ID_COL_INDEX)
        col_b = sheet.Range(c1, c2)
        c1 = c2 = None
        raw = col_b.Value
        col_b = None
    except Exception:  # noqa: BLE001
        return values
    finally:
        c1 = c2 = col_b = None
    col_cells = [row[0] for row in raw] if isinstance(raw, tuple) else [raw]
    patched: list[tuple[Any, ...]] | None = None
    for offset, cell_val in enumerate(col_cells):
        dt = _pure_datetime(cell_val)
        if dt is None:
            continue
        row_idx = _ID_START_ROW - 1 + offset
        if row_idx >= len(values):
            continue
        if patched is None:
            patched = list(values)
        row_list = list(patched[row_idx])
        if len(row_list) >= _ID_COL_INDEX:
            row_list[_ID_COL_INDEX - 1] = dt
            patched[row_idx] = tuple(row_list)
    return tuple(patched) if patched is not None else values


def _snapshot_sheet(sheet: Any) -> SheetSnapshot:
    n_rows, n_cols = used_extent(sheet)
    if n_rows < 1 or n_cols < 1:
        formulas: tuple[tuple[Any, ...], ...] = ()
        values: tuple[tuple[Any, ...], ...] = ()
    else:
        c1 = c2 = area = None
        try:
            c1, c2 = sheet.Cells(1, 1), sheet.Cells(n_rows, n_cols)
            area = sheet.Range(c1, c2)
            c1 = c2 = None
            formulas = _as_grid(area.Formula, n_rows, n_cols)
            values = _as_grid(area.Value2, n_rows, n_cols)
            area = None
        finally:
            c1 = c2 = area = None
        values = _overlay_col_b_dates(sheet, values, n_rows, n_cols)
    return SheetSnapshot(str(sheet.Name), int(sheet.Visible), bool(sheet.ProtectContents), formulas, values)


def inspect_formulas_via_com(path: Path, sheet_names: Iterable[str] | None = None,
                             recalculate: bool = True) -> FormulaSnapshot:
    """Chụp công thức + giá trị mọi sheet (hoặc ``sheet_names``) bằng Excel COM ``ReadOnly=True``.

    Không bao giờ lưu file. ``recalculate=True`` → ``CalculateFull()`` trong RAM để giá trị khớp công thức.
    """
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(tr("safety.file_missing", path=str(source)))
    snapshot = FormulaSnapshot(source, file_sha256(source))
    wanted = set(sheet_names) if sheet_names is not None else None
    with excel_application() as excel:
        workbook: Any = open_workbook(excel, source, read_only=True)
        sheet: Any = None
        try:
            if recalculate:
                excel.CalculateFull()
            for sheet in workbook.Worksheets:
                if wanted is None or sheet.Name in wanted:
                    snapshot.sheets[str(sheet.Name)] = _snapshot_sheet(sheet)
        finally:
            sheet = None
            workbook.Close(SaveChanges=False)
            workbook = None
    if wanted is not None and (missing := wanted - set(snapshot.sheets)):
        raise KeyError(tr("snapshot.err.missing_sheets", file=source.name, sheets=", ".join(sorted(missing))))
    _log.info("Chụp công thức %s: %d sheet, %d công thức", source.name, len(snapshot.sheets),
              snapshot.total_formula_count())
    return snapshot
