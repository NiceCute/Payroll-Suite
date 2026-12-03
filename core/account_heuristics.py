"""Nhận diện cột không tiêu đề (STK & Tên không dấu) kèm bộ lọc chống nhận nhầm cột tiền/lương."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from decimal import Decimal
from typing import Any

from core.models import SheetGrid
from core.normalize import (
    NormalizationError,
    clean_text,
    is_section_or_total_label,
    normalize_bank_account,
)

_ASCII_NAME = re.compile(r"^[A-Z]+( [A-Z]+)+$")
_PLAIN_NUM = re.compile(r"^[+-]?\d+(\.\d+)?$")
_HEADERLESS_MIN_RATIO = 0.6
_MAX_HEADER_SPAN = 4
_MIN_UNIQUE_ACCOUNT_RATIO = 0.85


def looks_like_account(value: Any) -> bool:
    try:
        text = normalize_bank_account(value)
    except NormalizationError:
        return False
    return bool(text)


def looks_like_ascii_name(value: Any) -> bool:
    return isinstance(value, str) and bool(_ASCII_NAME.match(clean_text(value)))


def _header_scan_rows(
    header_row: int,
    data_rows: Sequence[int],
    extra_header_rows: Sequence[int],
    n_rows: int,
) -> list[int]:
    if header_row < 1:
        return [r for r in extra_header_rows if 1 <= r <= n_rows and r not in data_rows]
    if data_rows:
        stop_row = min(min(data_rows), header_row + _MAX_HEADER_SPAN)
        rows = [r for r in range(header_row, max(header_row + 1, stop_row)) if r not in data_rows]
    else:
        rows = [header_row] + ([header_row + 1] if header_row + 1 <= n_rows else [])
    for r in extra_header_rows:
        if 1 <= r <= n_rows and r not in rows and r not in data_rows:
            rows.append(r)
    return rows


def _cell_has_header(
    grid: SheetGrid,
    row: int,
    col: int,
    header_row: int,
    merged_ranges: Sequence[tuple[int, int, int, int]],
) -> bool:
    if clean_text(grid.value(row, col)):
        return True
    for min_r, min_c, max_r, max_c in merged_ranges:
        if min_r <= row <= max_r and min_c <= col <= max_c and min_r >= max(1, header_row):
            origin = clean_text(grid.value(min_r, min_c))
            if origin:
                if min_r > header_row and ":" in origin and is_section_or_total_label(origin):
                    continue
                return True
    return False


def is_money_like_account_values(norm_vals: Sequence[str]) -> bool:
    """Loại ứng viên STK không tiêu đề có độ lặp cao (< 85% duy nhất) hoặc >= 50% đuôi '000'."""
    n = len(norm_vals)
    if n >= 5 and (len(set(norm_vals)) / n) < _MIN_UNIQUE_ACCOUNT_RATIO:
        return True
    if n >= 3 and (sum(1 for s in norm_vals if s.endswith("000")) / n) >= 0.5:
        return True
    return False


def _plain_decimal(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return Decimal(raw)
    if isinstance(raw, float):
        return Decimal(repr(raw)) if math.isfinite(raw) else None
    if isinstance(raw, Decimal):
        return raw if raw.is_finite() else None
    if isinstance(raw, str):
        txt = clean_text(raw)
        return Decimal(txt) if _PLAIN_NUM.match(txt) else None
    return None


def is_approx_amount_column(
    grid: SheetGrid,
    data_rows: Sequence[int],
    col: int,
    amount_col: int | None,
) -> bool:
    """True nếu >= 50% dòng dữ liệu có giá trị xấp xỉ cột ``amount`` (sai lệch <= max(10000, 1% amount))."""
    if not amount_col or not data_rows:
        return False
    near_hits = 0
    for row in data_rows:
        amt = _plain_decimal(grid.value(row, amount_col))
        cand = _plain_decimal(grid.value(row, col))
        if amt is None or cand is None:
            continue
        tol = max(Decimal(10_000), Decimal("0.01") * abs(amt))
        if abs(cand - amt) <= tol:
            near_hits += 1
    return (near_hits / len(data_rows)) >= 0.5


def headerless_column_scores(
    grid: SheetGrid,
    header_row: int,
    data_rows: list[int],
    used: set[int],
    predicate: Callable[[Any], bool],
    extra_header_rows: Sequence[int] = (),
) -> list[tuple[float, int]]:
    """``[(tỷ_lệ_khớp, cột)]`` của các cột KHÔNG tiêu đề có >= 60% ô dữ liệu khớp mẫu."""
    header_rows = _header_scan_rows(header_row, data_rows, extra_header_rows, grid.n_rows)
    raw_merged = getattr(grid, "merged_ranges", None)
    merged_ranges: Sequence[tuple[int, int, int, int]] = raw_merged if isinstance(raw_merged, Sequence) else ()
    check_money = predicate is looks_like_account
    scores: list[tuple[float, int]] = []
    for col in range(1, grid.n_cols + 1):
        if col in used or any(_cell_has_header(grid, r, col, header_row, merged_ranges) for r in header_rows):
            continue
        norm_vals: list[str] = []
        hits = 0
        for row in data_rows:
            val = grid.value(row, col)
            if predicate(val):
                hits += 1
                if check_money:
                    norm_vals.append(normalize_bank_account(val))
        ratio = hits / len(data_rows) if data_rows else 0.0
        if ratio < _HEADERLESS_MIN_RATIO:
            continue
        if check_money and is_money_like_account_values(norm_vals):
            continue
        scores.append((ratio, col))
    return scores
