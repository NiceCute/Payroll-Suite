"""Trích dữ liệu theo bố cục đã nhận diện: ``SourceRecord`` (nguồn) và ``TargetBankRow`` (file NH).

Không suy diễn, không làm tròn: mã/STK lỗi được ghi thành ``RowIssue`` để reconciler đưa vào
Exception List; số tiền lỗi giữ ``amount=None`` (→ X7); quét độc lập tổng cột tiền nguồn (A-07).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.i18n_catalog import tr
from core.layout_detector import LayoutDetectionResult
from core.master_import import is_column_index_row
from core.models import BankType, SheetGrid, SourceRecord, TargetBankRow
from core.normalize import (
    NormalizationError,
    clean_text,
    header_key,
    normalize_bank_account,
    normalize_bank_code_or_account,
    normalize_employee_id,
    normalize_nfc,
    parse_strict_amount,
    to_unicode_name,
    unicode_to_ascii_upper,
)
from core.vni import vni_to_unicode
from core.source_totals import (
    SourceTotalScan,
    cell_value as _cell,
    is_team_header as _is_team_header,
    is_total_label,
    numeric_decimal as _numeric_decimal,
    scan_source_totals,
)

__all__ = [
    "ISSUE_INVALID_ACCOUNT",
    "ISSUE_INVALID_BANK_CODE",
    "ISSUE_INVALID_EMPLOYEE_ID",
    "RowIssue",
    "SourceTotalScan",
    "detect_period",
    "detect_period_text",
    "extract_bank_rows",
    "extract_source_records",
    "is_total_label",
    "scan_source_totals",
]

ISSUE_INVALID_EMPLOYEE_ID = "INVALID_EMPLOYEE_ID"
ISSUE_INVALID_ACCOUNT = "INVALID_ACCOUNT"
ISSUE_INVALID_BANK_CODE = "INVALID_BANK_CODE"
_PERIOD = re.compile(r"THANG (\d{1,2}) (?:NAM )?(\d{4})")
_is_total_label = is_total_label


@dataclass(frozen=True, slots=True)
class RowIssue:
    row_index: int
    code: str
    detail: str
    employee_id: str = ""
    display_name: str = ""


def _has_value(raw: Any) -> bool:
    return raw is not None and not (isinstance(raw, str) and not raw.strip())


def extract_source_records(grid: SheetGrid, layout: LayoutDetectionResult) -> tuple[list[SourceRecord], list[RowIssue]]:
    records: list[SourceRecord] = []
    issues: list[RowIssue] = []
    id_col, name_col = layout.col("employee_id"), layout.col("raw_name")
    amount_col, account_col = layout.col("amount"), layout.col("bank_account")
    ascii_col = layout.col("transfer_name_ascii")
    for row in layout.data_rows:
        raw_name = clean_text(_cell(grid, row, name_col))
        if id_col is None and account_col is not None:
            try:
                account = normalize_bank_account(_cell(grid, row, account_col))
            except NormalizationError as exc:
                issues.append(RowIssue(row, ISSUE_INVALID_ACCOUNT, str(exc), display_name=raw_name))
                continue
            if not account:
                if raw_name:
                    issues.append(RowIssue(row, ISSUE_INVALID_ACCOUNT, tr("reconcile.err.empty_account"), display_name=raw_name))
                continue
            employee_id = account
        else:
            try:
                employee_id = normalize_employee_id(_cell(grid, row, id_col))
            except NormalizationError as exc:
                issues.append(RowIssue(row, ISSUE_INVALID_EMPLOYEE_ID, str(exc), display_name=raw_name))
                continue
            try:
                account = normalize_bank_account(_cell(grid, row, account_col))
            except NormalizationError as exc:
                issues.append(RowIssue(row, ISSUE_INVALID_ACCOUNT, str(exc), employee_id, raw_name))
                account = ""
        raw_amount = _cell(grid, row, amount_col)
        amount, amount_error = parse_strict_amount(raw_amount)
        records.append(SourceRecord(
            row_index=row,
            employee_id=employee_id,
            raw_name=raw_name,
            normalized_name_unicode=to_unicode_name(raw_name),
            raw_amount=raw_amount,
            amount=amount,
            source_bank_account=account,
            source_ascii_name=unicode_to_ascii_upper(_cell(grid, row, ascii_col)) if ascii_col else "",
            amount_error=amount_error,
        ))
    return records, issues


def extract_bank_rows(grid: SheetGrid, layout: LayoutDetectionResult, bank_type: BankType,
                      file_path: Path) -> tuple[list[TargetBankRow], list[RowIssue]]:
    """Trích dòng file NH đích; dòng có tên/tiền nhưng STK trống/hỏng/khoa học → ``RowIssue`` (→ X8)."""
    rows: list[TargetBankRow] = []
    issues: list[RowIssue] = []
    account_col, code_col = layout.col("bank_account"), layout.col("bank_code")
    name_col, amount_col, desc_col = layout.col("beneficiary_name"), layout.col("amount"), layout.col("description")
    first_row = (
        layout.header_row + max(1, layout.header_depth)
        if layout.header_row > 0
        else (min(layout.data_rows) if layout.data_rows else 1)
    )
    scan_rows = range(first_row, grid.n_rows + 1) if layout.header_row > 0 else layout.data_rows
    for row in scan_rows:
        if is_column_index_row(grid, row):
            continue
        raw_name = _cell(grid, row, name_col)
        name = normalize_nfc(raw_name) if raw_name is not None else ""
        clean_name = clean_text(raw_name)
        raw_amount = _cell(grid, row, amount_col)
        has_name = bool(clean_name)
        has_amount = _has_value(raw_amount)
        if not _has_value(_cell(grid, row, account_col)) and _is_total_label(clean_name):
            continue
        try:
            account = normalize_bank_account(_cell(grid, row, account_col))
        except NormalizationError as exc:
            issues.append(RowIssue(row, ISSUE_INVALID_ACCOUNT, str(exc), display_name=clean_name))
            continue
        if not account:
            if has_name or has_amount:
                issues.append(RowIssue(row, ISSUE_INVALID_ACCOUNT, tr("reconcile.err.empty_account"), display_name=clean_name))
            continue
        if not (account.isdigit() and 6 <= len(account) <= 20):
            issues.append(RowIssue(row, ISSUE_INVALID_ACCOUNT, account, display_name=clean_name))
            continue
        try:
            code = normalize_bank_code_or_account(_cell(grid, row, code_col)) if code_col else ""
        except NormalizationError as exc:
            issues.append(RowIssue(row, ISSUE_INVALID_BANK_CODE, str(exc), display_name=clean_name))
            code = ""
        description = _cell(grid, row, desc_col)
        rows.append(TargetBankRow(
            bank_type=bank_type,
            file_path=Path(file_path),
            sheet_name=grid.sheet_name,
            row_index=row,
            beneficiary_name=name,
            bank_account=account,
            bank_code=code,
            current_amount=raw_amount,
            current_description=normalize_nfc(description) if description is not None else "",
        ))
    return rows, issues


def detect_period_text(text: Any) -> tuple[int, int] | None:
    """``"... THÁNG 11 NĂM 2026"`` / ``"THÁNG 05/2026"`` / VNI pha trộn → ``(11, 2026)``; không thấy → ``None``."""
    match = _PERIOD.search(header_key(text))
    if not match and text is not None and str(text).strip():
        raw_str = str(text)
        for converted in (
            to_unicode_name(raw_str),
            " ".join(to_unicode_name(tok, prefer_vni=True) for tok in raw_str.split()),
            vni_to_unicode(raw_str),
        ):
            match = _PERIOD.search(header_key(converted))
            if match:
                break
    if not match:
        return None
    month, year = int(match.group(1)), int(match.group(2))
    return (month, year) if 1 <= month <= 12 else None


def detect_period(grid: SheetGrid, max_rows: int = 6) -> tuple[int, int] | None:
    """Kỳ lương ghi trong vùng tiêu đề (vài dòng đầu) của sheet."""
    for row in range(1, min(grid.n_rows, max_rows) + 1):
        for col in range(1, grid.n_cols + 1):
            period = detect_period_text(grid.value(row, col))
            if period:
                return period
    return None
