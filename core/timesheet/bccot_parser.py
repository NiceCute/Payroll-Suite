"""Đọc chuẩn xác sheet ``B_CC+OT`` (4 dòng/nhân viên) + sheet đối chiếu ("BL main") từ ``FormulaSnapshot``.

- ``C2`` = Năm, ``C3`` = Tháng; ``E4:AI4`` phải là 1..31 (bảo vệ); ``E5:AI5`` công thức ngày.
- Khối nhân viên liên tiếp từ dòng 6: ``D`` = "Ca 1".."Ca 4". Mã NV đọc ở ``B{r}`` (chuỗi, giữ số 0 đầu).
- Tên sheet đối chiếu + vùng tra cứu lấy ĐỘNG từ công thức ``VLOOKUP`` cột ``AN`` (không gắn cứng "BL main").
- Phát hiện công thức tổng khuyết/ngắn (``AK291 = SUM(E291:AH291)``, ``AJ355`` rỗng) để cảnh báo Preview.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from core.formula_snapshot import FormulaSnapshot, SheetSnapshot, error_text, inspect_formulas_via_com
from core.i18n_catalog import tr
from core.normalize import NormalizationError, clean_text, normalize_employee_id, to_unicode_name
from core.timesheet.bccot_layout import (
    CA_LABELS, COL_AJ, COL_AK, COL_AN, COL_AO, COL_CA, COL_ID, COL_NAME, DATE_ROW, DAY_ROW, FIRST_DAY_COL,
    FIRST_EMP_ROW, MAX_DAYS, MONTH_CELL, ROWS_PER_EMPLOYEE, SHEET_NAME_DEFAULT, YEAR_CELL, col_day, col_index,
)
from core.timesheet.bccot_models import BccotWorkbookState, EmployeeBlock, ParseWarning, ShiftRow

_AJ_CA1 = re.compile(r'^=\+?COUNTIF\(E(\d+):([A-Z]{1,3})(\d+),"X"\)\+COUNTIF\(E\1:\2\3,"L"\)'
                     r'\+COUNTIF\(E\1:\2\3,"N"\)/2$', re.IGNORECASE)
_AJ_OT = re.compile(r'^=\+?COUNTIF\(E(\d+):([A-Z]{1,3})(\d+),"X"\)$', re.IGNORECASE)
_AK = re.compile(r"^=\+?SUM\(E(\d+):([A-Z]{1,3})(\d+)\)$", re.IGNORECASE)
_AN = re.compile(r"VLOOKUP\(\s*\$?B\$?(\d+)\s*,\s*(?:'((?:[^']|'')+)'|([^'!,()]+))!\$?([A-Z]{1,3})\$?(\d+)"
                 r":\$?([A-Z]{1,3})\$?(\d+)\s*,\s*(\d+)\s*,\s*(?:0|FALSE)\s*\)", re.IGNORECASE)

WARN_ID_MISMATCH = "ID_MISMATCH_IN_BLOCK"
WARN_ID_INVALID = "EMPLOYEE_ID_INVALID"
WARN_ROW5_UNEXPECTED = "ROW5_UNEXPECTED"
WARN_REFERENCE_INCONSISTENT = "REFERENCE_INCONSISTENT"
WARN_SHORT_RANGE = "SHORT_SUM_FORMULA"
WARN_MISSING_FORMULA = "MISSING_TOTAL_FORMULA"
WARN_NONSTANDARD = "NONSTANDARD_FORMULA"


class BccotStructureError(ValueError):
    """Sheet ``B_CC+OT`` không đúng cấu trúc đã khảo sát — từ chối xử lý (không đoán)."""


def to_decimal(value: Any) -> Decimal | None:
    """Số Excel → ``Decimal`` đã khử nhiễu dấu phẩy động (23.630000000000003 → 23.63)."""
    if isinstance(value, bool) or value is None or error_text(value):
        return None
    if isinstance(value, (int, float)):
        try:
            number = Decimal(repr(round(float(value), 6)))
        except InvalidOperation:
            return None
        return number.quantize(Decimal(1)) if number == number.to_integral_value() else number.normalize()
    return None


def lookup_key(value: Any) -> tuple[str, Any] | None:
    """Khóa so khớp kiểu ``VLOOKUP(..., 0)``: chữ không phân biệt hoa/thường, số và ngày theo serial Excel."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return ("n", float((value.date() - date(1899, 12, 30)).days))
    if isinstance(value, date):
        return ("n", float((value - date(1899, 12, 30)).days))
    if isinstance(value, str):
        return ("s", unicodedata.normalize("NFC", value).casefold())
    if isinstance(value, (int, float)):
        return ("n", float(value))
    return None


def _label(value: Any) -> str:
    return " ".join(str(value).split()) if isinstance(value, str) else ""


def _int_cell(sheet: SheetSnapshot, cell: tuple[int, int], name: str, low: int, high: int) -> int:
    value = sheet.value(*cell)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) != int(value):
        raise BccotStructureError(tr("timesheet.err.int_cell", name=name, value=repr(value)))
    if not low <= int(value) <= high:
        raise BccotStructureError(tr("timesheet.err.int_cell_range", name=name, value=int(value), low=low, high=high))
    return int(value)


def _find_sheet(snapshot: FormulaSnapshot, sheet_name: str | None) -> SheetSnapshot:
    if sheet_name:
        return snapshot.sheet(sheet_name)
    if SHEET_NAME_DEFAULT in snapshot.sheets:
        return snapshot.sheets[SHEET_NAME_DEFAULT]
    for sheet in snapshot.sheets.values():
        if _label(sheet.value(FIRST_EMP_ROW, COL_CA)) == CA_LABELS[0] and sheet.value(DAY_ROW, FIRST_DAY_COL) == 1:
            return sheet
    raise BccotStructureError(tr("timesheet.err.missing_sheet", sheet=SHEET_NAME_DEFAULT, file=snapshot.path.name))


def _range_last_day(formula: str, row: int, pattern: re.Pattern[str]) -> int | None:
    match = pattern.match(formula.replace(" ", ""))
    if not match or int(match.group(1)) != row or int(match.group(3)) != row:
        return None
    day = col_day(col_index(match.group(2)))
    return day if day is not None else None


def _parse_an(formula: str) -> tuple[int, str, tuple[int, int, int, int], int] | None:
    match = _AN.search(formula)
    if not match:
        return None
    sheet = (match.group(2) or "").replace("''", "'") or (match.group(3) or "").strip()
    bounds = (int(match.group(5)), col_index(match.group(4)), int(match.group(7)), col_index(match.group(6)))
    return int(match.group(1)), sheet, bounds, int(match.group(8))


def _build_reference_index(ref: SheetSnapshot, bounds: tuple[int, int, int, int]) -> dict[tuple[str, Any], int]:
    first_row, key_col, last_row, _ = bounds
    index: dict[tuple[str, Any], int] = {}
    for row in range(first_row, last_row + 1):
        key = lookup_key(ref.value(row, key_col))
        if key is not None and key not in index:  # VLOOKUP lấy dòng khớp ĐẦU TIÊN
            index[key] = row
    return index


def _locate_reference(sheet: SheetSnapshot, first_row: int, last_row: int,
                      warnings: list[ParseWarning]) -> tuple[str, tuple[int, int, int, int]]:
    found: tuple[str, tuple[int, int, int, int]] | None = None
    for row in range(first_row, last_row + 1):
        parsed = _parse_an(sheet.formula(row, COL_AN))
        if parsed is None:
            continue
        current = (parsed[1], parsed[2])
        if found is None:
            found = current
        elif current != found:
            warnings.append(ParseWarning(WARN_REFERENCE_INCONSISTENT, row, f"AN{row}: {current} / {found}"))
    if found is None:
        raise BccotStructureError(tr("timesheet.err.no_vlookup_an"))
    return found


def _check_header(sheet: SheetSnapshot) -> None:
    for day in range(1, MAX_DAYS + 1):
        value = sheet.value(DAY_ROW, FIRST_DAY_COL + day - 1)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or float(value) != day:
            raise BccotStructureError(
                tr("timesheet.err.row4_days", col=FIRST_DAY_COL + day - 1, value=repr(value)),
            )


def _scan_blocks(sheet: SheetSnapshot) -> int:
    row = FIRST_EMP_ROW
    while _label(sheet.value(row, COL_CA)) == CA_LABELS[0]:
        for offset in range(1, ROWS_PER_EMPLOYEE):
            if _label(sheet.value(row + offset, COL_CA)) != CA_LABELS[offset]:
                raise BccotStructureError(
                    tr("timesheet.err.shift_label", row=row + offset, expected=CA_LABELS[offset]),
                )
        row += ROWS_PER_EMPLOYEE
    if row == FIRST_EMP_ROW:
        raise BccotStructureError(tr("timesheet.err.no_employee_blocks"))
    return row - 1


def _shift_row(sheet: SheetSnapshot, ref: SheetSnapshot | None, ref_row: int | None, ca: int, row: int,
               key_col: int, warnings: list[ParseWarning]) -> ShiftRow:
    aj, ak, an = sheet.formula(row, COL_AJ), sheet.formula(row, COL_AK), sheet.formula(row, COL_AN)
    aj_last = _range_last_day(aj, row, _AJ_CA1 if ca == 1 else _AJ_OT) if aj else None
    ak_last = _range_last_day(ak, row, _AK) if ak else None
    for name, text, last in (("AJ", aj, aj_last), ("AK", ak, ak_last)):
        if not text:
            if name == "AK" or ca == 1:
                warnings.append(ParseWarning(WARN_MISSING_FORMULA, row, f"{name}{row} trống công thức"))
        elif last is None:
            warnings.append(ParseWarning(WARN_NONSTANDARD, row, f"{name}{row} = {text}"))
        elif last < MAX_DAYS:
            warnings.append(ParseWarning(WARN_SHORT_RANGE, row, f"{name}{row} = {text} (chỉ tới ngày {last})"))
    parsed = _parse_an(an)
    lookup_col = parsed[3] if parsed else None
    reference_value = reference_money = None
    if ref is not None and ref_row is not None and lookup_col:
        value_col = key_col + lookup_col - 1
        reference_value = to_decimal(ref.value(ref_row, value_col))
        reference_money = to_decimal(ref.value(ref_row, value_col + (2 if ca == 1 else 1)))
    an_value = sheet.value(row, COL_AN)
    ao_text = sheet.formula(row, COL_AO).replace(" ", "").replace("=+", "=")
    return ShiftRow(ca, row, aj, aj_last, ak, ak_last, to_decimal(an_value), error_text(an_value), lookup_col,
                    reference_value, reference_money, ao_text == f"=AN{row}-AJ{row}-AK{row}",
                    sheet.value(row, COL_AO))


def _employee_id(raw: Any, row: int, warnings: list[ParseWarning]) -> str:
    try:
        return normalize_employee_id(raw)
    except NormalizationError as exc:
        warnings.append(ParseWarning(WARN_ID_INVALID, row, str(exc)))
        return str(raw)


def parse_bccot_snapshot(snapshot: FormulaSnapshot, sheet_name: str | None = None) -> BccotWorkbookState:
    """Phân tích ``B_CC+OT`` từ ảnh chụp công thức (thuần Python — kiểm thử được không cần Excel)."""
    sheet = _find_sheet(snapshot, sheet_name)
    if sheet.protected:
        raise BccotStructureError(tr("timesheet.err.sheet_protected", sheet=sheet.name))
    year = _int_cell(sheet, YEAR_CELL, "C2", 1900, 2100)
    month = _int_cell(sheet, MONTH_CELL, "C3", 1, 12)
    _check_header(sheet)
    warnings: list[ParseWarning] = []
    row5 = tuple(sheet.formula(DATE_ROW, FIRST_DAY_COL + i) for i in range(MAX_DAYS))
    for i, text in enumerate(row5):
        if not text.upper().startswith("=DATE("):
            warnings.append(ParseWarning(WARN_ROW5_UNEXPECTED, DATE_ROW, f"Cột {FIRST_DAY_COL + i}: {text!r}"))
    last_row = _scan_blocks(sheet)
    ref_name, bounds = _locate_reference(sheet, FIRST_EMP_ROW, last_row, warnings)
    ref = snapshot.sheets.get(ref_name)
    if ref is None:
        raise BccotStructureError(tr("timesheet.err.missing_ref_sheet", sheet=ref_name))
    index = _build_reference_index(ref, bounds)
    employees: list[EmployeeBlock] = []
    for k, first in enumerate(range(FIRST_EMP_ROW, last_row + 1, ROWS_PER_EMPLOYEE)):
        raw = sheet.value(first, COL_ID)
        emp_id = _employee_id(raw, first, warnings)
        for offset in range(1, ROWS_PER_EMPLOYEE):
            if lookup_key(sheet.value(first + offset, COL_ID)) != lookup_key(raw):
                warnings.append(ParseWarning(WARN_ID_MISMATCH, first + offset, f"B{first + offset} / B{first}"))
        key = lookup_key(raw)
        ref_row = index.get(key) if key is not None else None
        shifts = tuple(_shift_row(sheet, ref, ref_row, ca, first + ca - 1, bounds[1], warnings) for ca in (1, 2, 3, 4))
        raw_name = clean_text(sheet.value(first, COL_NAME))
        employees.append(EmployeeBlock(k, first, emp_id, raw, to_unicode_name(raw_name),
                                       shifts, ref_row, raw_name=raw_name))  # type: ignore[arg-type]
    return BccotWorkbookState(snapshot.path, snapshot.sha256, sheet.name, year, month, last_row, row5, ref_name,
                              bounds, employees, warnings, snapshot)


def parse_bccot_workbook(path: Path, sheet_name: str | None = None) -> BccotWorkbookState:
    """Đọc file thật qua Excel COM CHỈ ĐỌC rồi phân tích (file không bao giờ bị sửa)."""
    return parse_bccot_snapshot(inspect_formulas_via_com(Path(path)), sheet_name)
