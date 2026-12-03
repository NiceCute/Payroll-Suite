"""Hậu kiểm bằng Excel COM CHỈ ĐỌC cho cả 2 chính sách ghi.

``WritePolicy.NEW_FILE`` — ``verify_new_bank_file``: so sánh MẢNG ``Formula`` của mọi sheet (công thức so
dạng chữ nên không bị nhiễu bởi tính lại; hằng số so theo giá trị) giữa file mẫu gốc và file mới:
- Ô trong ``plan.ops`` phải mang đúng ``new_value``.
- MỌI ô khác (kể cả ghi chú ``Q3``, sheet khóa ``'Soạn lệnh'``, sheet ẩn có sẵn ``#REF!``) giữ nguyên 100%.
- Danh sách sheet, trạng thái ẩn & khóa giữ nguyên.
Lệch bất kỳ → XÓA NGAY file mới (mặc định) và trả báo cáo chi tiết.

``WritePolicy.IN_PLACE_ATOMIC`` — ``verify_bccot_in_place`` (so baseline chụp từ BACKUP với file sau ghi):
cấu trúc sheet, công thức cấu trúc ngoài vùng nhập liệu giữ nguyên 100%, ``E5:AI5`` đúng công thức chuẩn hóa
và vẫn là kiểu ngày, 0 lỗi công thức MỚI (#REF!/#NAME?/#VALUE!/#N/A...), tổng số công thức khớp kế hoạch,
AJ/AK/AO do Excel tính khớp mô phỏng, sheet đối chiếu (giờ/tiền) không đổi. Hàm này KHÔNG khôi phục file —
``excel_com_writer.execute_in_place_plan`` tự rollback khi báo cáo ``ok == False``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from core.com_session import excel_application, open_workbook, read_formulas, used_extent
from core.excel_com_writer import values_equal
from core.formula_snapshot import FormulaSnapshot, SheetSnapshot, error_text, inspect_formulas_via_com, is_formula
from core.i18n_catalog import tr
from core.logger import get_logger
from core.models import WritePlan
from core.output_reconcile import verify_numeric_amount_cells, verify_output_column_total
from core.write_guards import unlink_with_retry
from core.timesheet.bccot_layout import (
    DATE_ROW, FIRST_DAY_COL, LAST_DAY_COL, MONTH_CELL, YEAR_CELL, cell_ref, col_letter, in_input_zone,
    normalized_date_formula,
)
from core.timesheet.bccot_models import BccotExpectation

__all__ = ["inspect_formulas_via_com", "FormulaSnapshot", "verify_new_bank_file", "verify_bccot_in_place",
           "BccotVerificationReport", "VerificationReport", "VerificationError", "CellDiff"]

_log = get_logger(__name__)

DIFF_WRONG_VALUE = "WRONG_VALUE"
DIFF_UNEXPECTED_CHANGE = "UNEXPECTED_CHANGE"
DIFF_SHEET_STRUCTURE = "SHEET_STRUCTURE"
MAX_REPORTED_DIFFS = 200


class VerificationError(Exception):
    def __init__(self, report: VerificationReport) -> None:
        super().__init__(tr(
            "verify.err.new_file_failed",
            count=len(report.mismatches),
            file=report.output_path.name,
            sample=repr(report.mismatches[:3]),
        ))
        self.report = report


@dataclass(frozen=True, slots=True)
class CellDiff:
    sheet: str
    row: int
    col: int
    kind: str
    expected: Any
    actual: Any


@dataclass(slots=True)
class VerificationReport:
    output_path: Path
    checked_cells: int = 0
    expected_changes: int = 0
    mismatches: list[CellDiff] = field(default_factory=list)
    deleted_output: bool = False
    actual_output_total: Decimal | None = None

    @property
    def ok(self) -> bool:
        return not self.mismatches


def _expected_matches(actual_formula: Any, expected: Any) -> bool:
    if isinstance(actual_formula, str) and actual_formula.startswith("="):
        return False  # Luồng NH không bao giờ ghi công thức
    return values_equal(actual_formula, expected)


def _sheet_info(workbook: Any) -> list[tuple[str, int, bool]]:
    return [(ws.Name, int(ws.Visible), bool(ws.ProtectContents)) for ws in workbook.Worksheets]


def _compare_sheet(name: str, before: Any, after: Any, expected: dict[tuple[int, int], Any],
                   report: VerificationReport) -> None:
    rows_b, cols_b = used_extent(before)
    rows_a, cols_a = used_extent(after)
    n_rows = max(rows_b, rows_a, *(r for r, _ in expected), 1) if expected else max(rows_b, rows_a)
    n_cols = max(cols_b, cols_a, *(c for _, c in expected), 1) if expected else max(cols_b, cols_a)
    grid_b, grid_a = read_formulas(before, n_rows, n_cols), read_formulas(after, n_rows, n_cols)
    for r in range(n_rows):
        for c in range(n_cols):
            report.checked_cells += 1
            old, new = grid_b[r][c], grid_a[r][c]
            key = (r + 1, c + 1)
            if key in expected:
                if not _expected_matches(new, expected[key]):
                    report.mismatches.append(CellDiff(name, *key, DIFF_WRONG_VALUE, expected[key], new))
            elif old != new and not values_equal(old, new):
                report.mismatches.append(CellDiff(name, *key, DIFF_UNEXPECTED_CHANGE, old, new))


def verify_new_bank_file(template_path: Path, output_path: Path, plan: WritePlan,
                         delete_on_failure: bool = True, *,
                         amount_col: int | None = None, header_row: int = 0,
                         target_sheet: str | None = None,
                         expected_output_total: Decimal | int | None = None) -> VerificationReport:
    """Hậu kiểm từng ô + kiểu số + tổng thực tế; lỗi → xóa ``output_path`` (khi ``delete_on_failure``)."""
    template, output = Path(template_path), Path(output_path)
    report = VerificationReport(output)
    expected: dict[str, dict[tuple[int, int], Any]] = {}
    for op in plan.ops:
        expected.setdefault(op.sheet_name, {})[(op.row, op.col)] = op.new_value
    report.expected_changes = sum(len(cells) for cells in expected.values())
    with excel_application() as excel:
        wb_before: Any = None
        wb_after: Any = None
        ws_b: Any = None
        ws_a: Any = None
        try:
            wb_before = open_workbook(excel, template, read_only=True)
            wb_after = open_workbook(excel, output, read_only=True)
            info_b, info_a = _sheet_info(wb_before), _sheet_info(wb_after)
            if info_b != info_a:
                report.mismatches.append(CellDiff("*", 0, 0, DIFF_SHEET_STRUCTURE, info_b, info_a))
            names_after = {name for name, _, _ in info_a}
            for name, _visible, _locked in info_b:
                if name not in names_after:
                    continue
                ws_b, ws_a = wb_before.Worksheets(name), wb_after.Worksheets(name)
                _compare_sheet(name, ws_b, ws_a, expected.get(name, {}), report)
                ws_b = ws_a = None
            for name in set(expected) - {n for n, _, _ in info_b}:
                report.mismatches.append(CellDiff(name, 0, 0, DIFF_SHEET_STRUCTURE, "sheet trong kế hoạch",
                                                  "không tồn tại"))
            verify_numeric_amount_cells(wb_after, plan, report, CellDiff)
            if expected_output_total is not None and amount_col is not None and target_sheet and target_sheet in names_after:
                verify_output_column_total(
                    wb_after, target_sheet, max(1, header_row + 1), amount_col,
                    Decimal(expected_output_total), report, CellDiff,
                )
        finally:
            ws_b = ws_a = None
            if wb_after is not None:
                wb_after.Close(SaveChanges=False)
            if wb_before is not None:
                wb_before.Close(SaveChanges=False)
            wb_before = wb_after = None
    del report.mismatches[MAX_REPORTED_DIFFS:]
    if not report.ok and delete_on_failure:
        unlink_with_retry(output)
        report.deleted_output = True
        _log.error("Hậu kiểm %s: %d ô lệch → đã xóa file mới. Ví dụ: %s", output.name, len(report.mismatches),
                   report.mismatches[:5])
    else:
        _log.info("Hậu kiểm %s: %s (%d ô, %d ô dự kiến đổi)", output.name, "ĐẠT" if report.ok else "LỆCH",
                  report.checked_cells, report.expected_changes)
    return report


# ============================================================================ IN_PLACE_ATOMIC (B_CC+OT)
TOTAL_TOLERANCE = 1e-6


@dataclass(slots=True)
class BccotVerificationReport:
    target_path: Path
    problems: list[str] = field(default_factory=list)
    checked_cells: int = 0
    expected_changes: int = 0
    structural_formulas_before: int = 0
    structural_formulas_after: int = 0
    total_formulas_before: int = 0
    total_formulas_after: int = 0
    expected_total_formulas: int = 0
    preexisting_errors: int = 0
    new_errors: dict[str, str] = field(default_factory=dict)  # "Sheet!A1" → "#REF!"
    totals_checked: int = 0
    reference_sums_before: dict[str, float] = field(default_factory=dict)  # cột sheet đối chiếu → tổng
    reference_sums_after: dict[str, float] = field(default_factory=dict)
    row5_dates_ok: int = 0

    @property
    def ok(self) -> bool:
        return not self.problems

    def add(self, message: str) -> None:
        if len(self.problems) < MAX_REPORTED_DIFFS:
            self.problems.append(message)


def _same_cell(before: Any, after: Any) -> bool:
    if is_formula(before) or is_formula(after):
        return before == after
    return values_equal(before, after)


def _matches_expected(after: Any, expected: Any) -> bool:
    if is_formula(expected):
        return after == expected
    return not is_formula(after) and values_equal(after, expected)


def _extent(*sheets: SheetSnapshot) -> tuple[int, int]:
    return max(s.n_rows for s in sheets), max(s.n_cols for s in sheets)


def _compare_other_sheet(before: SheetSnapshot, after: SheetSnapshot, report: BccotVerificationReport) -> None:
    n_rows, n_cols = _extent(before, after)
    for r in range(1, n_rows + 1):
        for c in range(1, n_cols + 1):
            report.checked_cells += 1
            if not _same_cell(before.formula(r, c), after.formula(r, c)):
                report.add(tr("verify.err.unexpected_cell", where=f"'{before.name}'!{cell_ref(r, c)}"))


def _compare_target_sheet(before: SheetSnapshot, after: SheetSnapshot, exp: BccotExpectation,
                          report: BccotVerificationReport) -> None:
    n_rows, n_cols = _extent(before, after)
    for r in range(1, n_rows + 1):
        for c in range(1, n_cols + 1):
            report.checked_cells += 1
            old, new = before.formula(r, c), after.formula(r, c)
            if not in_input_zone(r, c, exp.last_row):
                report.structural_formulas_before += is_formula(old)
                report.structural_formulas_after += is_formula(new)
            if (r, c) in exp.expected_cells:
                if not _matches_expected(new, exp.expected_cells[(r, c)]):
                    report.add(tr("verify.err.wrong_value", where=cell_ref(r, c),
                                  expected=repr(exp.expected_cells[(r, c)]), actual=repr(new)))
            elif not _same_cell(old, new):
                report.add(tr("verify.err.unexpected_change", where=cell_ref(r, c), old=repr(old), new=repr(new)))
    if report.structural_formulas_before != report.structural_formulas_after:
        report.add(tr("verify.err.structural_formula_count",
                      before=report.structural_formulas_before, after=report.structural_formulas_after))


def _check_period_and_row5(after: SheetSnapshot, exp: BccotExpectation, report: BccotVerificationReport) -> None:
    for (row, col), wanted, label in ((YEAR_CELL, exp.year, "C2"), (MONTH_CELL, exp.month, "C3")):
        if not values_equal(after.value(row, col), wanted):
            report.add(tr("verify.err.period_mismatch", label=label, actual=repr(after.value(row, col)), expected=wanted))
    first_serial = (date(exp.year, exp.month, 1) - date(1899, 12, 30)).days
    for col in range(FIRST_DAY_COL, LAST_DAY_COL + 1):
        formula, value = after.formula(DATE_ROW, col), after.value(DATE_ROW, col)
        if formula != normalized_date_formula(col):
            report.add(tr("verify.err.row5_formula", cell=f"{col_letter(col)}5", formula=repr(formula)))
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or error_text(value):
            report.add(tr("verify.err.row5_not_date", cell=f"{col_letter(col)}5", value=repr(value)))
        elif int(value) != first_serial + col - FIRST_DAY_COL:
            report.add(tr("verify.err.row5_date_mismatch", cell=f"{col_letter(col)}5", value=repr(value)))
        else:
            report.row5_dates_ok += 1


def _check_errors(baseline: FormulaSnapshot, after: FormulaSnapshot, report: BccotVerificationReport) -> None:
    before_errors = baseline.all_errors()
    report.preexisting_errors = len(before_errors)
    for (sheet, r, c), err in after.all_errors().items():
        if before_errors.get((sheet, r, c)) != err:
            report.new_errors[f"'{sheet}'!{cell_ref(r, c)}"] = err
    for where, err in list(report.new_errors.items())[:20]:
        report.add(tr("verify.err.new_formula_error", error=err, where=where))


def _check_totals(after: SheetSnapshot, exp: BccotExpectation, report: BccotVerificationReport) -> None:
    for (row, col), wanted in sorted(exp.expected_totals.items()):
        report.totals_checked += 1
        actual = after.value(row, col)
        if isinstance(actual, bool) or not isinstance(actual, (int, float)) or error_text(actual) \
                or abs(float(actual) - wanted) > TOTAL_TOLERANCE:
            report.add(tr("verify.err.total_mismatch", cell=cell_ref(row, col), actual=repr(actual), expected=f"{wanted:g}"))


def _check_reference(baseline: FormulaSnapshot, after: FormulaSnapshot, exp: BccotExpectation,
                     report: BccotVerificationReport) -> None:
    if exp.reference_sheet not in baseline.sheets or exp.reference_sheet not in after.sheets:
        report.add(tr("verify.err.missing_ref_sheet", sheet=exp.reference_sheet))
        return
    before, now = baseline.sheet(exp.reference_sheet), after.sheet(exp.reference_sheet)
    r1, c1, r2, c2 = exp.reference_bounds
    for c in range(c1, c2 + 1):
        sums = [0.0, 0.0]
        for r in range(r1, r2 + 1):
            old, new = before.value(r, c), now.value(r, c)
            for i, value in enumerate((old, new)):
                if isinstance(value, (int, float)) and not isinstance(value, bool) and not error_text(value):
                    sums[i] += float(value)
            numeric = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (old, new))
            if (abs(float(old) - float(new)) > TOTAL_TOLERANCE) if numeric else not values_equal(old, new):
                report.add(tr("verify.err.ref_changed", where=f"'{exp.reference_sheet}'!{cell_ref(r, c)}",
                              old=repr(old), new=repr(new)))
        report.reference_sums_before[col_letter(c)], report.reference_sums_after[col_letter(c)] = sums[0], sums[1]


def verify_bccot_in_place(working_path: Path, baseline: FormulaSnapshot, expectation: BccotExpectation,
                          after: FormulaSnapshot | None = None) -> BccotVerificationReport:
    """Kiểm tra đối chiếu ``B_CC+OT`` sau ghi tại chỗ (``after`` truyền sẵn được để kiểm thử không cần Excel)."""
    report = BccotVerificationReport(Path(working_path), expected_changes=len(expectation.expected_cells))
    after = after if after is not None else inspect_formulas_via_com(Path(working_path))
    if baseline.structure() != after.structure():
        report.add(tr("verify.err.structure_changed", before=baseline.structure(), after=after.structure()))
    for name, before_sheet in baseline.sheets.items():
        if name not in after.sheets:
            report.add(tr("verify.err.missing_sheet", sheet=name))
        elif name == expectation.sheet_name:
            _compare_target_sheet(before_sheet, after.sheet(name), expectation, report)
        else:
            _compare_other_sheet(before_sheet, after.sheet(name), report)
    if expectation.sheet_name in after.sheets:
        target_after = after.sheet(expectation.sheet_name)
        _check_period_and_row5(target_after, expectation, report)
        _check_totals(target_after, expectation, report)
    report.total_formulas_before = baseline.total_formula_count()
    report.total_formulas_after = after.total_formula_count()
    report.expected_total_formulas = (report.total_formulas_before - expectation.formulas_removed
                                      + expectation.formulas_added)
    if report.total_formulas_after != report.expected_total_formulas:
        report.add(tr("verify.err.total_formula_count",
                      actual=report.total_formulas_after, expected=report.expected_total_formulas))
    _check_errors(baseline, after, report)
    _check_reference(baseline, after, expectation, report)
    _log.info("Hậu kiểm B_CC+OT %s: %s (%d ô, %d tổng, %d công thức cấu trúc, %d lỗi mới)",
              report.target_path.name, "ĐẠT" if report.ok else "LỖI", report.checked_cells, report.totals_checked,
              report.structural_formulas_after, len(report.new_errors))
    return report
