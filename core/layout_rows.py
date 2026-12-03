"""Hàm quét dòng dữ liệu và trích mẫu cho ``core/layout_detector.py``."""

from __future__ import annotations

from typing import Any

from core.master_import import is_column_index_row, is_valid_employee_id
from core.models import SheetGrid
from core.normalize import (
    NormalizationError,
    clean_text,
    header_key,
    normalize_bank_account,
    normalize_employee_id,
    parse_strict_amount,
)

SAMPLE_SIZE = 3
_SKIP_TOTAL_PREFIXES = ("TONG CONG", "TONG ", "CONG ", "TOTAL", "GRAND TOTAL")


def source_data_rows(grid: SheetGrid, first_row: int, id_col: int, name_col: int) -> list[int]:
    rows: list[int] = []
    for row in range(first_row, grid.n_rows + 1):
        if is_column_index_row(grid, row):
            continue
        try:
            employee_id = normalize_employee_id(grid.value(row, id_col))
        except NormalizationError:
            if clean_text(grid.value(row, name_col)):
                rows.append(row)  # Mã lỗi nhưng có tên → đưa vào để reconciler báo X8 (không lặng lẽ bỏ)
            continue
        if is_valid_employee_id(employee_id):
            rows.append(row)
    return rows


def source_data_rows_by_account(grid: SheetGrid, first_row: int, account_col: int, name_col: int) -> list[int]:
    rows: list[int] = []
    for row in range(first_row, grid.n_rows + 1):
        if is_column_index_row(grid, row):
            continue
        raw_acc = grid.value(row, account_col)
        acc_txt, name_txt = clean_text(raw_acc), clean_text(grid.value(row, name_col))
        if acc_txt and (":" in acc_txt or header_key(acc_txt).startswith(_SKIP_TOTAL_PREFIXES)):
            continue
        try:
            account = normalize_bank_account(raw_acc)
        except NormalizationError:
            if name_txt and ":" not in name_txt and not header_key(name_txt).startswith(_SKIP_TOTAL_PREFIXES):
                rows.append(row)  # STK lỗi nhưng có tên → giữ lại để reconciler báo X8
            continue
        if account:
            rows.append(row)
    return rows


def bank_data_rows(grid: SheetGrid, first_row: int, account_col: int, name_col: int | None,
                   warnings: list[str]) -> list[int]:
    rows: list[int] = []
    for row in range(first_row, grid.n_rows + 1):
        try:
            account = normalize_bank_account(grid.value(row, account_col))
        except NormalizationError:
            account = "?"
        if account.isdigit() and 6 <= len(account) <= 20:
            rows.append(row)
        elif name_col and clean_text(grid.value(row, name_col)):
            warnings.append(f"BANK_ROW_WITHOUT_ACCOUNT:R{row}")
    return rows


def amount_valid_ratio(grid: SheetGrid, rows: list[int], col: int | None) -> float:
    if not rows or not col:
        return 0.0
    return sum(1 for r in rows if parse_strict_amount(grid.value(r, col))[1] is None) / len(rows)


def collect_samples(grid: SheetGrid, rows: list[int], col_map: dict[str, int]) -> list[dict[str, Any]]:
    return [{"row": r, **{name: grid.value(r, col) for name, col in col_map.items()}} for r in rows[:SAMPLE_SIZE]]
