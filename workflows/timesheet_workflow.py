"""Điều phối Chấm công ``B_CC+OT``: Analyze → Preview (đối chiếu + quyết định NV ngoài bảng lương) → Execute.

- ``analyze``: đọc file qua Excel COM CHỈ ĐỌC, dựng lịch tháng, sinh lưới chấm công + ``WritePlan``.
- ``preview_month_change``: dựng lại cho kỳ/tùy chọn khác (đặt lại lựa chọn NV ngoài bảng lương khi đổi kỳ).
- ``resolve_missing_ref`` / ``bulk_resolve_missing_ref``: ghi nhận lựa chọn tường minh (``KEEP`` / ``CLEAR``)
  cho NV ``NOT_IN_REFERENCE`` khi đổi kỳ ``C2/C3`` (A-14 — chặn ghi tới khi xác nhận).
- ``apply_manual_edit``: chỉnh 1 ô trên Preview → kiểm tra hợp lệ (A-21) → dựng lại kế hoạch & chênh lệch.
- ``execute``: BẮT BUỘC ``confirmed=True``; ghi ``IN_PLACE_ATOMIC`` (backup → verify → ghi → đối chiếu → rollback).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.excel_com_writer import InPlaceExecutionResult, execute_write_plan
from core.formula_snapshot import FormulaSnapshot
from core.i18n_catalog import tr
from core.logger import get_logger
from core.models import WritePlan
from core.paths import BACKUP_DIR
from core.timesheet.bccot_generator import (
    BccotGenerationError,
    FlagMap,
    apply_manual_edit as _apply_edit,
    build_bccot_write_plan,
    generate_day_grids,
)
from core.timesheet.bccot_layout import DATE_ROW, FIRST_EMP_ROW, MAX_DAYS, MONTH_CELL, YEAR_CELL, col_day
from core.timesheet.bccot_models import (
    FLAG_CA4_ON_WORKDAY,
    FLAG_NOT_IN_REFERENCE,
    KEEP,
    MISSING_REF_ALLOWED_ACTIONS,
    MISSING_REF_CLEAR,
    MISSING_REF_KEEP,
    BccotExpectation,
    BccotOptions,
    BccotPreviewRow,
    BccotWorkbookState,
    DayGrid,
    EmployeeBlock,
    OtMode,
)
from core.timesheet.bccot_parser import parse_bccot_snapshot, parse_bccot_workbook
from core.timesheet.vn_calendar import (
    WARN_YEAR_NOT_CONFIGURED,
    CalendarConfigError,
    MonthCalendar,
    get_month_calendar,
)
from core.timesheet.vn_calendar_store import (
    KIND_EXTRA,
    KIND_FIXED_SOLAR,
    KIND_LUNAR,
    KIND_WORKDAY_OVERRIDE,
    HolidayConfigSnapshot,
    HolidayEntry,
    delete_entry as _delete_holiday,
    list_entries as _list_holidays,
    restore_defaults as _restore_holidays,
    set_compensate_rest_day as _set_holiday_compensation,
    toggle_entry as _toggle_holiday,
    upsert_entry as _upsert_holiday,
)
from core.verifier import BccotVerificationReport, verify_bccot_in_place

_log = get_logger(__name__)
BLOCK_NOTHING_TO_WRITE = "NOTHING_TO_WRITE"
BLOCK_NOT_CONFIRMED = "NOT_CONFIRMED"
BLOCK_UNRESOLVED_MISSING_REF = "UNRESOLVED_MISSING_REF"


class TimesheetWorkflowError(Exception):
    """Không thể thực thi (chưa xác nhận, còn NV chưa chọn phương án, không có gì để ghi...)."""


@dataclass(slots=True)
class BccotSession:
    state: BccotWorkbookState
    target_year: int
    target_month: int
    calendar: MonthCalendar
    options: BccotOptions
    grids: dict[int, DayGrid]
    flags: FlagMap
    plan: WritePlan
    preview: list[BccotPreviewRow]
    expectation: BccotExpectation
    holidays_path: Path | None = None
    missing_ref_actions: dict[int, str] = field(default_factory=dict)

    @property
    def period_changed(self) -> bool:
        return (self.target_year, self.target_month) != (self.state.year, self.state.month)

    def missing_ref_employees(self) -> list[EmployeeBlock]:
        """Danh sách NV không có trong sheet đối chiếu (``AN`` trống/lỗi)."""
        return [emp for emp in self.state.employees if emp.shifts[0].an_value is None]

    def unresolved_missing_ref(self) -> list[EmployeeBlock]:
        """A-14: Khi đổi kỳ ``C2/C3``, mọi NV ``NOT_IN_REFERENCE`` phải có lựa chọn tường minh."""
        if not self.period_changed:
            return []
        return [
            emp for emp in self.missing_ref_employees()
            if self.missing_ref_actions.get(emp.index) not in MISSING_REF_ALLOWED_ACTIONS
        ]

    def highlighted_rows(self) -> list[BccotPreviewRow]:
        """Dòng tô vàng (có chênh lệch hoặc không có trong bảng lương)."""
        return [row for row in self.preview if row.highlight]

    def can_execute(self) -> tuple[bool, list[str]]:
        reasons: list[str] = []
        if self.unresolved_missing_ref():
            reasons.append(BLOCK_UNRESOLVED_MISSING_REF)
        if not self.plan.ops:
            reasons.append(BLOCK_NOTHING_TO_WRITE)
        return not reasons, reasons

    def change_summary(self) -> dict[str, int]:
        """Phân loại ô sẽ ghi (đưa vào Báo cáo): kỳ C2/C3, hàng ngày E5:AI5, cột tràn tháng, Ca 1, tăng ca."""
        summary = {"period_cells": 0, "row5_formulas": 0, "overflow_cleared": 0, "ca1_cells": 0, "ot_cells": 0}
        for op in self.plan.ops:
            if (op.row, op.col) in (YEAR_CELL, MONTH_CELL):
                summary["period_cells"] += 1
            elif op.row == DATE_ROW:
                summary["row5_formulas"] += 1
            elif (col_day(op.col) or 0) > self.calendar.days_in_month:
                summary["overflow_cleared"] += 1
            elif (op.row - FIRST_EMP_ROW) % 4 == 0:
                summary["ca1_cells"] += 1
            else:
                summary["ot_cells"] += 1
        summary["total_ops"] = len(self.plan.ops)
        summary["highlighted_rows"] = len(self.highlighted_rows())
        return summary


@dataclass(slots=True)
class TimesheetResult:
    target_path: Path
    backup_path: Path
    cells_written: int
    seconds: float
    verification: BccotVerificationReport
    change_summary: dict[str, int] = field(default_factory=dict)


def _build_session(
    state: BccotWorkbookState,
    year: int,
    month: int,
    options: BccotOptions,
    holidays_path: Path | None,
    grids: dict[int, DayGrid] | None = None,
    flags: FlagMap | None = None,
    missing_ref_actions: Mapping[int, str] | None = None,
) -> BccotSession:
    calendar = get_month_calendar(year, month, holidays_path)
    actions = dict(missing_ref_actions or {})
    if grids is None:
        grids, flags = generate_day_grids(state, calendar, options, actions)
    plan, preview, expectation = build_bccot_write_plan(state, year, month, calendar, options, grids, flags, actions)
    _log.info("Phân tích B_CC+OT %s → kỳ %02d/%d: %d NV, %d ô sẽ ghi, %d dòng cảnh báo", state.path.name, month,
              year, len(state.employees), len(plan.ops), sum(1 for row in preview if row.highlight))
    return BccotSession(
        state, year, month, calendar, options, grids, flags or {}, plan, preview, expectation,
        holidays_path, actions,
    )


def analyze(path: Path, target_year: int | None = None, target_month: int | None = None,
            options: BccotOptions | None = None, holidays_path: Path | None = None,
            sheet_name: str | None = None, snapshot: FormulaSnapshot | None = None) -> BccotSession:
    """Phân tích (CHỈ ĐỌC). Mặc định kỳ đích = ``C2``/``C3`` hiện tại của file."""
    state = parse_bccot_snapshot(snapshot, sheet_name) if snapshot is not None \
        else parse_bccot_workbook(Path(path), sheet_name)
    return _build_session(state, target_year or state.year, target_month or state.month,
                          options or BccotOptions(), holidays_path)


def preview_month_change(session: BccotSession, target_year: int, target_month: int,
                         options: BccotOptions | None = None) -> BccotSession:
    same_period = (target_year, target_month) == (session.target_year, session.target_month)
    actions = session.missing_ref_actions if same_period else {}
    return _build_session(session.state, target_year, target_month, options or session.options,
                          session.holidays_path, missing_ref_actions=actions)


def resolve_missing_ref(session: BccotSession, emp_index: int, action: str | None) -> BccotSession:
    """A-14: Chọn tường minh ``KEEP`` (Giữ nguyên) hoặc ``CLEAR`` (Xóa trắng công) cho 1 NV ngoài bảng lương."""
    missing_indices = {emp.index for emp in session.missing_ref_employees()}
    if emp_index not in missing_indices:
        raise TimesheetWorkflowError(tr("timesheet.err.missing_ref_unknown", index=emp_index))
    normalized = (action or "").strip().upper()
    if normalized and normalized not in MISSING_REF_ALLOWED_ACTIONS:
        raise TimesheetWorkflowError(tr("timesheet.err.missing_ref_action", action=normalized))
    actions = dict(session.missing_ref_actions)
    if normalized:
        actions[emp_index] = normalized
    else:
        actions.pop(emp_index, None)
    grids = {idx: [list(r) for r in grid] for idx, grid in session.grids.items()}
    grids[emp_index] = (
        [[None] * MAX_DAYS for _ in range(4)]
        if normalized == MISSING_REF_CLEAR
        else [[KEEP] * MAX_DAYS for _ in range(4)]
    )
    return _build_session(
        session.state, session.target_year, session.target_month, session.options,
        session.holidays_path, grids, session.flags, actions,
    )


def bulk_resolve_missing_ref(session: BccotSession, action: str, *, confirmed: bool) -> BccotSession:
    """A-14: Áp dụng cùng phương án (``KEEP`` / ``CLEAR``) cho toàn bộ NV ngoài bảng lương khi đã xác nhận."""
    if not confirmed:
        raise TimesheetWorkflowError(tr("timesheet.err.missing_ref_confirm"))
    normalized = (action or "").strip().upper()
    if normalized not in MISSING_REF_ALLOWED_ACTIONS:
        raise TimesheetWorkflowError(tr("timesheet.err.missing_ref_action", action=normalized))
    actions = dict(session.missing_ref_actions)
    grids = {idx: [list(r) for r in grid] for idx, grid in session.grids.items()}
    for emp in session.missing_ref_employees():
        actions[emp.index] = normalized
        grids[emp.index] = (
            [[None] * MAX_DAYS for _ in range(4)]
            if normalized == MISSING_REF_CLEAR
            else [[KEEP] * MAX_DAYS for _ in range(4)]
        )
    return _build_session(
        session.state, session.target_year, session.target_month, session.options,
        session.holidays_path, grids, session.flags, actions,
    )


def apply_manual_edit(session: BccotSession, emp_index: int, ca: int, day: int, value: Any) -> BccotSession:
    """Chỉnh tay 1 ô trên Preview (giá trị sai → ``BccotGenerationError``, lưới không đổi)."""
    _apply_edit(session.grids, session.flags, emp_index, ca, day, value, session.calendar, session.options)
    return _build_session(session.state, session.target_year, session.target_month, session.options,
                          session.holidays_path, session.grids, session.flags, session.missing_ref_actions)


def preview_table(session: BccotSession, lang: str = "vi") -> list[list[Any]]:
    """Bảng đối chiếu chênh lệch cho Preview/Báo cáo (nhãn qua i18n; cột cuối = cờ tô vàng)."""
    header = [tr(f"timesheet.col.{key}", lang) for key in
              ("stt", "employee_id", "name", "ca", "target", "planned", "diff", "money", "flags")]
    rows: list[list[Any]] = [header]
    for row in session.preview:
        rows.append([row.emp_index + 1, row.employee_id, row.name, tr(f"timesheet.ca.{row.ca}", lang),
                     None if row.target is None else float(row.target),
                     None if row.planned is None else float(row.planned),
                     None if row.diff is None else float(row.diff),
                     None if row.money_reference is None else float(row.money_reference),
                     "; ".join(tr(f"timesheet.flag.{flag}", lang) for flag in row.flags)])
    return rows


def execute(session: BccotSession, backup_dir: Path = BACKUP_DIR, confirmed: bool = False,
            on_stage: Callable[[str], None] | None = None) -> TimesheetResult:
    """Ghi ``IN_PLACE_ATOMIC``. Lỗi bất kỳ → ``InPlaceRollbackError`` (file đã được khôi phục từ backup)."""
    if not confirmed:
        raise TimesheetWorkflowError(tr("timesheet.block.NOT_CONFIRMED"))
    ok, reasons = session.can_execute()
    if not ok:
        raise TimesheetWorkflowError("; ".join(tr(f"timesheet.block.{code}") for code in reasons))

    def post_verify(baseline: FormulaSnapshot, working: Path) -> BccotVerificationReport:
        return verify_bccot_in_place(working, baseline, session.expectation)

    result = execute_write_plan(session.plan, Path(backup_dir), post_verify, on_stage=on_stage)
    if not isinstance(result, InPlaceExecutionResult):
        raise TimesheetWorkflowError(tr("timesheet.err.must_be_in_place"))
    return TimesheetResult(result.target_path, result.backup_path, result.cells_written, result.seconds,
                           result.verification, session.change_summary())


# ------------------------------------------------------------------ Quản lý Ngày lễ tùy chỉnh (CRUD)
def list_holidays(year: int | None = None, path: Path | None = None) -> HolidayConfigSnapshot:
    return _list_holidays(path=path, year=year)


def save_holiday_entry(entry: HolidayEntry, original_id: str | None = None,
                       path: Path | None = None) -> HolidayConfigSnapshot:
    return _upsert_holiday(entry, original_id=original_id, path=path)


def delete_holiday_entry(entry_id: str, path: Path | None = None) -> HolidayConfigSnapshot:
    return _delete_holiday(entry_id, path=path)


def toggle_holiday_entry(entry_id: str, enabled: bool, path: Path | None = None) -> HolidayConfigSnapshot:
    return _toggle_holiday(entry_id, enabled=enabled, path=path)


def set_holiday_compensation(enabled: bool, path: Path | None = None) -> HolidayConfigSnapshot:
    return _set_holiday_compensation(enabled=enabled, path=path)


def restore_default_holidays(path: Path | None = None) -> HolidayConfigSnapshot:
    return _restore_holidays(path=path)


def reload_session_holidays(session: BccotSession) -> BccotSession:
    """Dựng lại phiên Preview hiện hành theo cấu hình ngày lễ vừa chỉnh sửa (không mở lại Excel)."""
    return _build_session(session.state, session.target_year, session.target_month, session.options,
                          session.holidays_path, missing_ref_actions=session.missing_ref_actions)
