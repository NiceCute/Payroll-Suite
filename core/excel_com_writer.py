"""MODULE DUY NHẤT được phép ghi file Excel (luật kiến trúc AGENTS.md §3).

- ``WritePolicy.NEW_FILE`` (Chi hộ lương): kiểm SHA mẫu + khóa → backup → sao chép (gỡ Read-only trên bản sao)
  → kiểm ReadOnly + neo STK từng dòng + giá trị cũ từng ô → ghi & lưu; lỗi bất kỳ → xóa file mới có retry.
- ``WritePolicy.IN_PLACE_ATOMIC`` (Chấm công ``B_CC+OT``): bắt buộc ``expected_source_sha256`` + whitelist →
  backup → chụp baseline → kiểm lại khóa/chỉ đọc/SHA → ghi dấu ``.inprogress.json`` → ghi & đối chiếu;
  lỗi sau khi chạm đĩa → khôi phục nguyên tử bằng ``os.replace`` (không chép đè nếu SHA chưa đổi trước Save).
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from core.com_session import excel_application, open_workbook
from core.file_guard import backup_file, ensure_writable_copy, file_sha256
from core.formula_snapshot import inspect_formulas_via_com
from core.i18n_catalog import tr
from core.logger import get_logger
from core.models import WriteCellOp, WritePlan, WritePolicy
from core.write_guards import (
    DANGEROUS_TEXT_PREFIXES,
    check_in_place_preconditions,
    check_new_file_preconditions,
    clear_inprogress_marker,
    ensure_workbook_writable,
    guard_before_open_for_write,
    require_in_place_sha,
    unlink_with_retry,
    verify_row_anchor,
    write_inprogress_marker,
)
from core.write_models import (
    ExcelWriteError,
    InPlaceExecutionResult,
    InPlaceRollbackError,
    PostVerify,
    StageCallback,
    WriteExecutionResult,
)
from core.write_plan_utils import contiguous_runs, group_by_sheet, values_equal

__all__ = ["ExcelWriteError", "InPlaceRollbackError", "WriteExecutionResult", "InPlaceExecutionResult",
           "values_equal", "execute_write_plan", "execute_in_place_plan", "create_report_workbook"]

_log = get_logger(__name__)


def _write_ops(excel: Any, output: Path, ops: Sequence[WriteCellOp]) -> int:
    workbook: Any = None
    sheets: dict[str, Any] = {}
    sheet: Any = None
    cell: Any = None
    try:
        workbook = open_workbook(excel, output, read_only=False)
        ensure_workbook_writable(workbook, output, ExcelWriteError)
        for op in ops:
            sheet = sheets.get(op.sheet_name)
            if sheet is None:
                sheet = sheets[op.sheet_name] = workbook.Worksheets(op.sheet_name)
                if sheet.ProtectContents:
                    raise ExcelWriteError(tr("writer.err.sheet_locked", sheet=op.sheet_name))
            verify_row_anchor(sheet, op, ExcelWriteError)
            cell = sheet.Cells(op.row, op.col)
            if cell.HasFormula:
                raise ExcelWriteError(tr("writer.err.cell_has_formula", where=f"{op.sheet_name}!R{op.row}C{op.col}"))
            current = cell.Value2
            cell = None
            if not values_equal(current, op.expected_old_value):
                raise ExcelWriteError(tr(
                    "writer.err.cell_changed",
                    where=f"{op.sheet_name}!R{op.row}C{op.col}",
                    actual=repr(current),
                    expected=repr(op.expected_old_value),
                ))
        for op in ops:
            sheet = sheets[op.sheet_name]
            cell = sheet.Cells(op.row, op.col)
            if op.number_format:
                cell.NumberFormat = op.number_format
            if op.new_value is None:
                cell.ClearContents()
            else:
                cell.Value2 = op.new_value
            cell = None
        try:
            workbook.CheckCompatibility = False
        except Exception:  # noqa: BLE001
            pass
        workbook.Save()
        return len(ops)
    finally:
        sheets.clear()
        sheet = cell = None
        if workbook is not None:
            workbook.Close(SaveChanges=False)
            workbook = None


def execute_write_plan(plan: WritePlan, backup_dir: Path,
                       post_verify: PostVerify | None = None,
                       on_stage: StageCallback | None = None) -> WriteExecutionResult | InPlaceExecutionResult:
    """Thực thi ``WritePlan``: ``NEW_FILE`` (mọi lỗi → xóa file xuất) hoặc ``IN_PLACE_ATOMIC`` (lỗi → rollback)."""
    if plan.policy is WritePolicy.IN_PLACE_ATOMIC:
        if post_verify is None:
            raise ExcelWriteError(tr("writer.err.missing_post_verify"))
        return execute_in_place_plan(plan, backup_dir, post_verify, on_stage=on_stage)
    started = time.perf_counter()
    template, output, sha_before = check_new_file_preconditions(plan, ExcelWriteError)
    if on_stage is not None:
        on_stage("backup")
    backup = backup_file(template, backup_dir, tag="mau")
    plan.backup_path = backup
    output.parent.mkdir(parents=True, exist_ok=True)
    failure: str | None = None
    written = 0
    try:
        guard_before_open_for_write(template, sha_before, ExcelWriteError, require_writable=False)
        shutil.copy2(template, output)
        ensure_writable_copy(output)
        if file_sha256(output) != sha_before:
            raise ExcelWriteError(tr("writer.err.copy_mismatch"))
        if on_stage is not None:
            on_stage("write")
        with excel_application() as excel:
            written = _write_ops(excel, output, plan.ops)
    except Exception as exc:  # noqa: BLE001
        failure = str(exc) if isinstance(exc, ExcelWriteError) else tr("writer.err.write_failed", detail=exc)
    if failure is not None:
        unlink_with_retry(output)
        _log.error("Ghi %s thất bại → đã xóa file xuất: %s", output.name, failure)
        raise ExcelWriteError(failure)
    if file_sha256(template) != sha_before:
        unlink_with_retry(output)
        raise ExcelWriteError(tr("writer.err.template_modified_during_write", path=template.name))
    seconds = round(time.perf_counter() - started, 3)
    _log.info("Ghi %d ô → %s (%.2fs), backup %s", written, output.name, seconds, backup.name)
    return WriteExecutionResult(output, backup, sha_before, written, seconds)


def _verify_old_values(workbook: Any, grouped: dict[str, list[WriteCellOp]]) -> None:
    """Đọc 1 lần mảng ``Formula`` vùng bao các ô; lệch bất kỳ ô nào → hủy TRƯỚC khi ghi ô đầu tiên."""
    sheet = c1_ref = c2_ref = rng = None
    try:
        for name, ops in grouped.items():
            sheet = workbook.Worksheets(name)
            if sheet.ProtectContents:
                raise ExcelWriteError(tr("writer.err.sheet_locked", sheet=name))
            r1, r2 = min(op.row for op in ops), max(op.row for op in ops)
            c1, c2 = min(op.col for op in ops), max(op.col for op in ops)
            c1_ref, c2_ref = sheet.Cells(r1, c1), sheet.Cells(r2, c2)
            rng = sheet.Range(c1_ref, c2_ref)
            c1_ref = c2_ref = None
            data = rng.Formula
            rng = None
            grid = data if isinstance(data, tuple) else ((data,),)
            for op in ops:
                current = grid[op.row - r1][op.col - c1]
                if not values_equal(current, op.expected_old_value):
                    raise ExcelWriteError(tr(
                        "writer.err.cell_changed",
                        where=f"{name}!R{op.row}C{op.col}",
                        actual=repr(current),
                        expected=repr(op.expected_old_value),
                    ))
            sheet = None
    finally:
        c1_ref = c2_ref = rng = sheet = None


def _apply_in_place_ops(workbook: Any, grouped: dict[str, list[WriteCellOp]]) -> int:
    written = 0
    sheet = c1_ref = c2_ref = target = None
    try:
        for name, ops in grouped.items():
            sheet = workbook.Worksheets(name)
            for row, col, kind, values in contiguous_runs(ops):
                c1_ref, c2_ref = sheet.Cells(row, col), sheet.Cells(row, col + len(values) - 1)
                target = sheet.Range(c1_ref, c2_ref)
                c1_ref = c2_ref = None
                payload = values[0] if len(values) == 1 else (tuple(values),)
                if kind == "clear":
                    target.ClearContents()
                elif kind == "formula":
                    target.Formula = payload
                else:
                    target.Value2 = payload
                written += len(values)
                target = None
            sheet = None
        return written
    finally:
        c1_ref = c2_ref = target = sheet = None


def _write_in_place(excel: Any, target: Path, ops: Sequence[WriteCellOp],
                    on_mutation_start: Callable[[], None] | None = None) -> int:
    workbook: Any = None
    try:
        workbook = open_workbook(excel, target, read_only=False)
        ensure_workbook_writable(workbook, target, ExcelWriteError)
        grouped = group_by_sheet(ops)
        _verify_old_values(workbook, grouped)
        if on_mutation_start is not None:
            on_mutation_start()
        written = _apply_in_place_ops(workbook, grouped)
        excel.CalculateFull()
        try:
            workbook.CheckCompatibility = False
        except Exception:  # noqa: BLE001
            pass
        workbook.Save()
        return written
    finally:
        if workbook is not None:
            workbook.Close(SaveChanges=False)
            workbook = None


def _restore_from_backup(backup: Path, target: Path, sha_original: str) -> bool:
    """A-26: Không chép đè nếu SHA chưa đổi trước Save; nếu đã đổi → khôi phục nguyên tử qua ``os.replace``."""
    if target.is_file():
        try:
            if file_sha256(target) == sha_original:
                _log.info("ROLLBACK: file %s chưa thay đổi trên đĩa (SHA-256 nguyên vẹn), bỏ qua chép đè", target.name)
                return True
        except OSError:
            pass
    for attempt in range(5):
        tmp_path: Path | None = None
        try:
            fd, tmp_name = tempfile.mkstemp(prefix=".rollback_", suffix=target.suffix, dir=target.parent)
            os.close(fd)
            tmp_path = Path(tmp_name)
            shutil.copy2(backup, tmp_path)
            if file_sha256(tmp_path) != sha_original:
                raise OSError("SHA bản tạm khôi phục không khớp")
            os.replace(tmp_path, target)
            tmp_path = None
            if file_sha256(target) == sha_original:
                _log.warning("ROLLBACK nguyên tử: đã khôi phục %s từ %s", target.name, backup.name)
                return True
        except OSError as exc:
            _log.warning("ROLLBACK lần %d lỗi: %s", attempt + 1, exc)
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
        time.sleep(0.5)
    _log.critical("ROLLBACK THẤT BẠI cho %s — backup còn tại %s", target, backup)
    return False


def execute_in_place_plan(plan: WritePlan, backup_dir: Path, post_verify: PostVerify,
                          on_stage: StageCallback | None = None) -> InPlaceExecutionResult:
    """BACKUP → VERIFY BACKUP → GUARD → MARKER → WRITE → VERIFY; lỗi sau ghi → ROLLBACK nguyên tử."""
    started = time.perf_counter()
    bdir = Path(backup_dir)
    target = check_in_place_preconditions(plan, ExcelWriteError)
    sha_before = require_in_place_sha(target, plan.expected_source_sha256, ExcelWriteError)
    if on_stage is not None:
        on_stage("backup")
    backup = backup_file(target, bdir, precise=False)
    plan.backup_path = backup
    try:
        baseline = inspect_formulas_via_com(backup)
    except Exception as exc:  # noqa: BLE001
        raise ExcelWriteError(tr("writer.err.backup_unreadable", backup=backup.name, detail=exc))
    missing = {op.sheet_name for op in plan.ops} - set(baseline.sheets)
    if missing or baseline.sha256 != sha_before:
        raise ExcelWriteError(tr("writer.err.backup_mismatch", missing=", ".join(sorted(missing))))
    guard_before_open_for_write(target, sha_before, ExcelWriteError, require_writable=True)
    write_inprogress_marker(bdir, target, backup, sha_before)
    failure: str | None = None
    report: Any = None
    written = 0
    mutated = False

    def _mark_mutated() -> None:
        nonlocal mutated
        mutated = True

    try:
        if on_stage is not None:
            on_stage("write")
        with excel_application() as excel:
            written = _write_in_place(excel, target, plan.ops, on_mutation_start=_mark_mutated)
        if on_stage is not None:
            on_stage("verify")
        report = post_verify(baseline, target)
        if not getattr(report, "ok", False):
            problems = list(getattr(report, "problems", []))
            failure = tr("writer.err.verify_failed", count=len(problems), details="; ".join(problems[:5]))
    except Exception as exc:  # noqa: BLE001
        if not mutated and isinstance(exc, ExcelWriteError):
            clear_inprogress_marker(bdir)
            raise
        failure = str(exc) if isinstance(exc, ExcelWriteError) else tr("writer.err.in_place_failed", detail=exc)
    if failure is not None:
        if not mutated:
            clear_inprogress_marker(bdir)
            raise ExcelWriteError(failure)
        restored = _restore_from_backup(backup, target, sha_before)
        if restored:
            clear_inprogress_marker(bdir)
        _log.error("IN_PLACE %s thất bại: %s (khôi phục: %s)", target.name, failure, restored)
        raise InPlaceRollbackError(failure, backup, restored, report)
    clear_inprogress_marker(bdir)
    seconds = round(time.perf_counter() - started, 3)
    _log.info("IN_PLACE ghi %d ô → %s (%.2fs), backup %s", written, target.name, seconds, backup.name)
    return InPlaceExecutionResult(target, backup, sha_before, file_sha256(target), written, seconds, report)


def create_report_workbook(path: Path, sheets: Sequence[tuple[str, list[list[Any]], list[int]]]) -> Path:
    """Tạo file báo cáo .xlsx MỚI từ dữ liệu bảng (``(tên_sheet, các_dòng, độ_rộng_cột)``)."""
    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    target = Path(path)
    if target.exists():
        raise ExcelWriteError(tr("writer.err.report_exists", path=str(target)))
    target.parent.mkdir(parents=True, exist_ok=True)
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for title, rows, widths in sheets:
        sheet = workbook.create_sheet(title[:31])
        for row in rows:
            sheet.append([
                "'" + value if isinstance(value, str) and value.startswith(DANGEROUS_TEXT_PREFIXES) else value
                for value in row
            ])
        if rows:
            for cell in sheet[1]:
                cell.font = Font(bold=True)
        for index, width in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        sheet.freeze_panes = "A2"
    workbook.save(target)
    return target
