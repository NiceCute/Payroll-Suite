"""Sinh ``WritePlan`` (``IN_PLACE_ATOMIC``) + bảng Preview đối chiếu cho ``B_CC+OT``.

Tuân thủ đặc tả Mục 4 (``docs/PLAN.md``, cập nhật M6A.1 & M7B-2):
- ``E5:AI5`` → ``=DATE($C$2,$C$3,<col>4)`` cho ĐỦ 31 ô (giữ kiểu ngày, KHÔNG BAO GIỜ gán ``""``).
- Chỉ xóa ô chấm công dòng 6..cuối tại cột ngày vượt số ngày của tháng (RISK-02).
- Ngày công Ca 1 giữ nguyên phần lẻ (KHÔNG làm tròn): ``"X"`` (gồm ngày lễ hưởng lương), ``"N"`` (0.5),
  và số thập phân ``Decimal`` chính xác vào 1 ô trong dải ``ak_last_day`` (``AJ + AK == AN``, ``AO == 0``).
- Tăng ca: ``AUTO_DISTRIBUTE`` (Ca 2/Ca 3 chỉ phân bổ trên ngày làm việc ``"X"`` KHÔNG phải ngày lễ)
  hoặc ``LEAVE_BLANK``; chỉnh tay chặn Ca 2/Ca 3 vào ngày lễ/CN và cảnh báo Ca 4 vào ngày thường (A-21).
- NV không có trong sheet đối chiếu: theo lựa chọn tường minh ``KEEP`` (giữ nguyên) hoặc ``CLEAR`` (xóa trắng, A-14).
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from core.formula_snapshot import is_formula
from core.i18n_catalog import tr
from core.models import WriteCellOp, WritePlan, WritePolicy
from core.timesheet.bccot_distribution import fill_attendance, spread_hours
from core.timesheet.bccot_layout import (
    ATTENDANCE_TOKENS, COL_AJ, COL_AK, COL_AO, DATE_ROW, FIRST_DAY_COL, MAX_DAYS, MONTH_CELL, YEAR_CELL,
    build_write_zones, day_col, normalized_date_formula,
)
from core.timesheet.bccot_models import (
    FLAG_AN_REF_MISMATCH, FLAG_CA4_ON_WORKDAY, FLAG_DAYS_SHORTFALL, FLAG_DIFF_NONZERO, FLAG_MANUAL_EDIT,
    FLAG_MISSING_TOTAL_FORMULA, FLAG_NONSTANDARD_FORMULA, FLAG_NOT_IN_REFERENCE, FLAG_OT_CAP_EXCEEDED,
    FLAG_OT_LEFT_BLANK, FLAG_SHORT_SUM_FORMULA, KEEP, MISSING_REF_CLEAR, BccotExpectation, BccotOptions,
    BccotPreviewRow, BccotWorkbookState, DayGrid, EmployeeBlock, OtMode, ShiftRow,
)
from core.timesheet.vn_calendar import MonthCalendar
from core.write_plan_utils import values_equal

FlagMap = dict[tuple[int, int], list[str]]  # (emp_index, ca) → cờ sinh dữ liệu


class BccotGenerationError(ValueError):
    """Tham số sinh bảng chấm công không hợp lệ (tháng lệch lịch, giá trị chỉnh tay sai...)."""


def _ot_pool(ca: int, x_days: list[int], calendar: MonthCalendar, last_day: int) -> list[int]:
    pool = x_days if ca in (2, 3) else calendar.overtime_rest_days()
    return [d for d in pool if d <= last_day]


def _generate_block(emp: EmployeeBlock, calendar: MonthCalendar, options: BccotOptions,
                    flags: FlagMap, missing_ref_action: str | None = None) -> DayGrid:
    ca1 = emp.shifts[0]
    if ca1.an_value is None:  # Không có trong bảng lương đối chiếu (A-14)
        for ca in (1, 2, 3, 4):
            flags[(emp.index, ca)] = [FLAG_NOT_IN_REFERENCE]
        if missing_ref_action == MISSING_REF_CLEAR:
            return [[None] * MAX_DAYS for _ in range(4)]
        return [[KEEP] * MAX_DAYS for _ in range(4)]
    grid: DayGrid = [[None] * MAX_DAYS for _ in range(4)]
    last1 = min(calendar.days_in_month, ca1.aj_last_day or MAX_DAYS)
    ak_last1 = (
        min(calendar.days_in_month, ca1.ak_last_day)
        if ca1.ak_last_day is not None
        else (0 if not ca1.ak_formula else calendar.days_in_month)
    )
    paid_holidays = [d for d in calendar.paid_holidays() if d <= last1]
    holiday_set = set(calendar.holidays)
    attendance = fill_attendance(
        ca1.an_value,
        [d for d in calendar.working_days() if d <= last1],
        paid_holidays,
        options.holiday_mark,
        ak_last_day=ak_last1,
    )
    flags[(emp.index, 1)] = [FLAG_DAYS_SHORTFALL] if attendance.shortfall > 0 else []
    for day, mark in attendance.marks.items():
        grid[0][day - 1] = mark
    # Chốt chặn tăng ca: Ca 2/Ca 3 CHỈ phân bổ trên ngày làm việc đủ "X" — loại trừ ngày lễ & ngày công lẻ.
    x_days = sorted(d for d, mark in attendance.marks.items() if mark == "X" and d not in holiday_set)
    for ca in (2, 3, 4):
        shift = emp.shifts[ca - 1]
        target = shift.an_value or Decimal(0)
        ca_flags: list[str] = []
        if options.ot_mode is OtMode.LEAVE_BLANK:
            if target != 0:
                ca_flags.append(FLAG_OT_LEFT_BLANK)
        else:
            last = min(calendar.days_in_month, shift.ak_last_day or MAX_DAYS)
            hours, unplaced = spread_hours(target, _ot_pool(ca, x_days, calendar, last), options.cap_for(ca),
                                           Decimal(options.ot_chunk_hours))
            if unplaced > 0:
                ca_flags.append(FLAG_OT_CAP_EXCEEDED)
            for day, value in hours.items():
                grid[ca - 1][day - 1] = value
        flags[(emp.index, ca)] = ca_flags
    return grid


def generate_day_grids(
    state: BccotWorkbookState,
    calendar: MonthCalendar,
    options: BccotOptions,
    missing_ref_actions: Mapping[int, str] | None = None,
) -> tuple[dict[int, DayGrid], FlagMap]:
    flags: FlagMap = {}
    actions = missing_ref_actions or {}
    grids = {
        emp.index: _generate_block(emp, calendar, options, flags, actions.get(emp.index))
        for emp in state.employees
    }
    return grids, flags


def _to_cell(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _simulate(shift: ShiftRow, cells: list[Any]) -> tuple[Decimal | None, Decimal | None]:
    """Mô phỏng chính xác AJ (COUNTIF) và AK (SUM) theo dải công thức thực tế của dòng."""
    def upto(last: int) -> list[Any]:
        return cells[:last]

    if not shift.aj_formula:
        aj: Decimal | None = Decimal(0)
    elif shift.aj_last_day is None:
        aj = None
    elif shift.ca == 1:
        aj = sum((Decimal(str(ATTENDANCE_TOKENS[v])) for v in upto(shift.aj_last_day)
                  if isinstance(v, str) and v in ATTENDANCE_TOKENS), Decimal(0))
    else:
        aj = Decimal(sum(1 for v in upto(shift.aj_last_day) if v == "X"))
    if not shift.ak_formula:
        ak: Decimal | None = Decimal(0)
    elif shift.ak_last_day is None:
        ak = None
    else:
        ak = sum((Decimal(v) for v in upto(shift.ak_last_day) if isinstance(v, Decimal)), Decimal(0))
    return aj, ak


def _structural_flags(shift: ShiftRow) -> list[str]:
    result: list[str] = []
    for text, last in ((shift.aj_formula, shift.aj_last_day), (shift.ak_formula, shift.ak_last_day)):
        if text and last is None:
            result.append(FLAG_NONSTANDARD_FORMULA)
        elif text and last is not None and last < MAX_DAYS:
            result.append(FLAG_SHORT_SUM_FORMULA)
    if (shift.ca == 1 and not shift.aj_formula) or not shift.ak_formula:
        result.append(FLAG_MISSING_TOTAL_FORMULA)
    if not shift.ao_standard:
        result.append(FLAG_NONSTANDARD_FORMULA)
    if shift.reference_value is not None and shift.an_value is not None and shift.reference_value != shift.an_value:
        result.append(FLAG_AN_REF_MISMATCH)
    return list(dict.fromkeys(result))


def _effective(grid: DayGrid, ca: int, days_in_month: int) -> list[Any]:
    return [grid[ca - 1][d] if d < days_in_month else None for d in range(MAX_DAYS)]


def _block_ops(state: BccotWorkbookState, emp: EmployeeBlock, grid: DayGrid, days_in_month: int) -> list[WriteCellOp]:
    ops: list[WriteCellOp] = []
    for ca in (1, 2, 3, 4):
        row = emp.first_row + ca - 1
        for day in range(1, MAX_DAYS + 1):
            new = grid[ca - 1][day - 1] if day <= days_in_month else None
            if new is KEEP:
                continue
            col = day_col(day)
            old = state.formula_at(row, col)
            value = _to_cell(new)
            if not values_equal(old, value):
                ops.append(WriteCellOp(state.sheet_name, row, col, old, value))
    return ops


def _header_ops(state: BccotWorkbookState, year: int, month: int) -> list[WriteCellOp]:
    ops: list[WriteCellOp] = []
    for (row, col), target, current in ((YEAR_CELL, year, state.year), (MONTH_CELL, month, state.month)):
        if current != target:
            ops.append(WriteCellOp(state.sheet_name, row, col, state.formula_at(row, col), target))
    for i, old in enumerate(state.row5_formulas):  # Luôn đủ 31 ô, luôn là công thức ngày (không bao giờ "")
        col = FIRST_DAY_COL + i
        if old != normalized_date_formula(col):
            ops.append(WriteCellOp(state.sheet_name, DATE_ROW, col, old, normalized_date_formula(col)))
    return ops


def _preview_and_totals(state: BccotWorkbookState, grids: dict[int, DayGrid], flags: FlagMap,
                        days_in_month: int) -> tuple[list[BccotPreviewRow], dict[tuple[int, int], float]]:
    rows: list[BccotPreviewRow] = []
    totals: dict[tuple[int, int], float] = {}
    for emp in state.employees:
        grid = grids[emp.index]
        keep = grid[0][0] is KEEP
        for shift in emp.shifts:
            cells = _effective(grid, shift.ca, days_in_month)
            row_flags = list(flags.get((emp.index, shift.ca), [])) + _structural_flags(shift)
            aj, ak = (None, None) if keep else _simulate(shift, cells)
            planned = aj + ak if aj is not None and ak is not None else None
            diff = shift.an_value - planned if shift.an_value is not None and planned is not None else None
            if diff is None or diff != 0:
                row_flags.append(FLAG_DIFF_NONZERO)
            if not keep:
                if shift.aj_formula and aj is not None:
                    totals[(shift.row, COL_AJ)] = float(aj)
                if shift.ak_formula and ak is not None:
                    totals[(shift.row, COL_AK)] = float(ak)
                if shift.ao_standard and diff is not None:
                    totals[(shift.row, COL_AO)] = float(diff)
            rows.append(BccotPreviewRow(
                emp.index, emp.employee_id, emp.name, shift.ca, shift.row, shift.an_value,
                planned, diff, shift.reference_money,
                tuple(None if c is KEEP else c for c in cells),
                list(dict.fromkeys(row_flags)),
                raw_name=emp.raw_name or emp.name,
            ))
    return rows, totals


def build_bccot_write_plan(
    state: BccotWorkbookState,
    target_year: int,
    target_month: int,
    calendar: MonthCalendar,
    options: BccotOptions,
    grids: dict[int, DayGrid] | None = None,
    flags: FlagMap | None = None,
    missing_ref_actions: Mapping[int, str] | None = None,
) -> tuple[WritePlan, list[BccotPreviewRow], BccotExpectation]:
    """``(WritePlan, Preview, Expectation)``. ``grids`` cho phép dựng lại sau khi kế toán chỉnh tay."""
    if (calendar.year, calendar.month) != (target_year, target_month):
        raise BccotGenerationError(tr(
            "timesheet.err.calendar_period_mismatch",
            cal_period=f"{calendar.month}/{calendar.year}",
            target_period=f"{target_month}/{target_year}",
        ))
    if grids is None:
        grids, flags = generate_day_grids(state, calendar, options, missing_ref_actions)
    flags = flags or {}
    ops = _header_ops(state, target_year, target_month)
    for emp in state.employees:
        ops.extend(_block_ops(state, emp, grids[emp.index], calendar.days_in_month))
    preview, totals = _preview_and_totals(state, grids, flags, calendar.days_in_month)
    expectation = BccotExpectation(
        state.sheet_name, target_year, target_month, state.last_row,
        {(op.row, op.col): op.new_value for op in ops}, totals, state.reference_sheet, state.reference_bounds,
        formulas_removed=sum(1 for op in ops if is_formula(op.expected_old_value) and not is_formula(op.new_value)),
        formulas_added=sum(1 for op in ops if is_formula(op.new_value) and not is_formula(op.expected_old_value)))
    plan = WritePlan(WritePolicy.IN_PLACE_ATOMIC, state.path, state.path, None, ops,
                     protected_sheets=[name for name in state.snapshot.sheets if name != state.sheet_name],
                     allowed_zones=build_write_zones(state.sheet_name, state.last_row),
                     expected_source_sha256=state.sha256)
    return plan, preview, expectation


def validate_manual_value(ca: int, day: int, value: Any, calendar: MonthCalendar, options: BccotOptions) -> Any:
    """Kiểm tra giá trị chỉnh tay: Ca 1 nhận X/N/số lẻ/trống; Ca 2-3 chặn lễ & CN; Ca 2-4 trong giới hạn ngày."""
    if not 1 <= day <= calendar.days_in_month:
        raise BccotGenerationError(tr("timesheet.err.day_out_of_month", day=day, month=calendar.month, year=calendar.year))
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if ca == 1:
        if isinstance(value, bool):
            raise BccotGenerationError(tr("timesheet.err.ca1_invalid", value=repr(value)))
        raw = str(value).strip()
        token = raw.upper()
        if token in ("X", "N"):
            return token
        if token == "L":
            raise BccotGenerationError(tr("timesheet.err.ca1_no_L"))
        try:
            dec = Decimal(raw.replace(",", "."))
        except InvalidOperation as exc:
            raise BccotGenerationError(tr("timesheet.err.ca1_invalid", value=repr(value))) from exc
        if not dec.is_finite() or dec < 0 or dec >= 1:
            raise BccotGenerationError(tr("timesheet.err.ca1_fraction_range", value=repr(value)))
        if dec == 0:
            return None
        if dec == Decimal("0.5"):
            return "N"
        return dec.normalize()
    if ca not in (2, 3, 4):
        raise BccotGenerationError(tr("timesheet.err.invalid_shift", ca=ca))
    if isinstance(value, bool):
        raise BccotGenerationError(tr("timesheet.err.ot_not_number", value=repr(value)))
    try:
        hours = Decimal(str(value).strip().replace(",", "."))
    except InvalidOperation as exc:
        raise BccotGenerationError(tr("timesheet.err.ot_not_number", value=repr(value))) from exc
    cap = options.cap_for(ca)
    if not hours.is_finite() or hours < 0 or hours > cap:
        raise BccotGenerationError(tr("timesheet.err.ot_out_of_range", ca=ca, cap=cap, value=repr(value)))
    if hours > 0 and ca in (2, 3) and (calendar.is_holiday(day) or calendar.is_rest_day(day)):
        raise BccotGenerationError(tr("timesheet.err.ot_on_rest_or_holiday", ca=ca, day=day, month=calendar.month))
    return None if hours == 0 else hours


def apply_manual_edit(grids: dict[int, DayGrid], flags: FlagMap, emp_index: int, ca: int, day: int, value: Any,
                      calendar: MonthCalendar, options: BccotOptions) -> None:
    """Ghi nhận 1 chỉnh tay của kế toán vào lưới (A-21: cảnh báo nếu Ca 4 nhập vào ngày làm việc thường)."""
    grid = grids.get(emp_index)
    if grid is None:
        raise BccotGenerationError(tr("timesheet.err.unknown_employee", index=emp_index))
    if grid[0][0] is KEEP:
        raise BccotGenerationError(tr("timesheet.err.not_in_reference_edit"))
    validated = validate_manual_value(ca, day, value, calendar, options)
    grid[ca - 1][day - 1] = validated
    target = flags.setdefault((emp_index, ca), [])
    if FLAG_MANUAL_EDIT not in target:
        target.append(FLAG_MANUAL_EDIT)
    if ca == 4:
        has_workday_ca4 = any(
            v is not None and v != 0
            for d, v in enumerate(grid[3], start=1)
            if d <= calendar.days_in_month and not calendar.is_holiday(d) and not calendar.is_rest_day(d)
        )
        if has_workday_ca4 and FLAG_CA4_ON_WORKDAY not in target:
            target.append(FLAG_CA4_ON_WORKDAY)
        elif not has_workday_ca4 and FLAG_CA4_ON_WORKDAY in target:
            target.remove(FLAG_CA4_ON_WORKDAY)
