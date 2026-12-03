"""Quét độc lập cột tiền nguồn (``R9_SOURCE_TOTAL``) & nhận diện khối chia tổng / ghi chú sau bảng."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from core.layout_detector import LayoutDetectionResult
from core.master_import import is_column_index_row
from core.models import ExcludedSourceRow, SheetGrid, SourceRecord
from core.normalize import clean_text, header_key, normalize_nfc, to_unicode_name

_PLAIN_DECIMAL = re.compile(r"^[+-]?\d+(\.\d+)?$")
_TEAM_NUM_KEY = re.compile(r"^TO\s+\d+\b")
_ATO_KEY = re.compile(r"^ATO\d+\b")
_TOTAL_LABELS = ("TONG CONG", "TONGCONG", "TONG", "CONG", "TOTAL", "GRAND TOTAL")
_SUBTOTAL_TOL = Decimal("0.01")
_ACCOUNTING_NOTE_PHRASES = (
    "PHAT TIEN MAT", "PHAT TM", "CON LAI", "JCO CK", "HL CK",
    "CHI LUONG", "TRU BH", "BAO HIEM", "THUC LANH", "TONG PHAT",
)
_ACCOUNTING_NOTE_EXACT = frozenset({"CK", "TM"})


@dataclass(frozen=True, slots=True)
class SourceTotalScan:
    independent_total: Decimal
    grand_total: Decimal | None
    x7_numeric_total: Decimal
    excluded_rows: list[ExcludedSourceRow]


def cell_value(grid: SheetGrid, row: int, col: int | None) -> Any:
    return grid.value(row, col) if col else None


def numeric_decimal(raw: Any) -> Decimal | None:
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
        return Decimal(txt) if _PLAIN_DECIMAL.match(txt) else None
    return None


def _non_zero_ident(raw: Any) -> bool:
    if raw is None or isinstance(raw, bool):
        return False
    if isinstance(raw, (int, float, Decimal)) and raw == 0:
        return False
    txt = clean_text(raw)
    return bool(txt) and txt not in {"0", "0.0"}


def is_total_label(text: str) -> bool:
    key = header_key(text)
    if key in _TOTAL_LABELS or key.startswith(("TONG CONG ", "TONGCONG ", "CONG ", "TOTAL ")):
        return True
    uni = normalize_nfc(to_unicode_name(text)).strip().lower()
    return uni.startswith("tổng ") or uni.startswith("tổngcộng")


def is_team_header(txt: str, *, allow_ato: bool = False) -> bool:
    """Chỉ khớp tiêu đề nhóm 'Tổ ...' thật (có dấu hỏi 'ổ', dấu ':' hoặc mã số tổ rõ ràng), không khớp họ 'Tô'."""
    if not txt:
        return False
    if ":" in txt:
        return True
    uni = normalize_nfc(to_unicode_name(txt)).strip().lower()
    if uni == "tổ" or uni.startswith("tổ "):
        return True
    key = header_key(txt)
    if _TEAM_NUM_KEY.match(key):
        return True
    return allow_ato and bool(_ATO_KEY.match(key))


def _has_accounting_note_before_amount(grid: SheetGrid, row: int, amount_col: int) -> bool:
    for col in range(1, amount_col):
        txt = clean_text(grid.value(row, col))
        if not txt:
            continue
        if "A+B" in txt.upper().replace(" ", ""):
            return True
        key = header_key(txt)
        if key in _ACCOUNTING_NOTE_EXACT or any(p in key for p in _ACCOUNTING_NOTE_PHRASES):
            return True
    return False


def _match_breakdown_entries(
    entries: list[tuple[int, Decimal]], total_val: Decimal, tol: Decimal = Decimal(0),
) -> set[int]:
    """Chọn các mục vô danh bằng ``total_val`` hoặc cụm liên tiếp ``>= 2`` dòng cộng bằng ``total_val``."""
    matched: set[int] = set()
    idx = 0
    while idx < len(entries):
        if abs(entries[idx][1] - total_val) <= tol:
            matched.add(entries[idx][0])
            idx += 1
            continue
        running = entries[idx][1]
        end_idx = -1
        for j in range(idx + 1, len(entries)):
            running += entries[j][1]
            if abs(running - total_val) <= tol:
                end_idx = j
                break
            if running > total_val + tol:
                break
        if end_idx > idx:
            for k in range(idx, end_idx + 1):
                matched.add(entries[k][0])
            idx = end_idx + 1
        else:
            idx += 1
    return matched


def _filter_post_total_breakdown(
    excluded: list[ExcludedSourceRow],
    last_data_row: int,
    target: Decimal,
    tol: Decimal,
    has_identity: Callable[[int], bool],
) -> set[int]:
    """Lọc dòng không định danh sau ``last_data_row``: bỏ dòng ``== target`` trước rồi xét tổng phần còn lại."""
    if target <= 0:
        return set()
    post_anon = [
        item for item in excluded
        if item.row_index > last_data_row and not has_identity(item.row_index) and item.amount > 0
    ]
    if not post_anon:
        return set()
    exact_rows = {item.row_index for item in post_anon if abs(item.amount - target) <= tol}
    remaining = [item for item in post_anon if item.row_index not in exact_rows]
    if not remaining:
        return exact_rows
    if len(remaining) >= 2 and abs(sum((x.amount for x in remaining), Decimal(0)) - target) <= tol:
        return exact_rows | {x.row_index for x in remaining}
    rem_entries = [(x.row_index, x.amount) for x in remaining]
    return exact_rows | _match_breakdown_entries(rem_entries, target, tol)


def scan_source_totals(
    grid: SheetGrid,
    layout: LayoutDetectionResult,
    records: Sequence[SourceRecord],
) -> SourceTotalScan:
    """A-07 / M8C / M8D: Quét độc lập cột tiền nguồn; lọc khối chia tổng & ghi chú đối chiếu hợp lệ."""
    id_col, name_col, amount_col = layout.col("employee_id"), layout.col("raw_name"), layout.col("amount")
    account_col, ascii_col = layout.col("bank_account"), layout.col("transfer_name_ascii")
    if not amount_col or layout.header_row < 1:
        return SourceTotalScan(Decimal(0), None, Decimal(0), [])
    first_row = layout.header_row + max(1, layout.header_depth)
    rec_by_row = {rec.row_index: rec for rec in records}
    ident_cols = tuple(c for c in (id_col, name_col, account_col, ascii_col) if c)

    def _has_identity(r: int) -> bool:
        return any(_non_zero_ident(cell_value(grid, r, c)) for c in ident_cols)

    def _is_total_row(r: int) -> bool:
        id_txt, name_txt = clean_text(cell_value(grid, r, id_col)), clean_text(cell_value(grid, r, name_col))
        c1_txt = clean_text(grid.value(r, 1))
        return (not id_txt and (is_total_label(name_txt) or is_total_label(c1_txt))) or (
            not name_txt and is_total_label(id_txt)
        )

    def _is_group_row(r: int) -> bool:
        if r in rec_by_row:
            return False
        id_txt, name_txt = clean_text(cell_value(grid, r, id_col)), clean_text(cell_value(grid, r, name_col))
        return is_team_header(id_txt) or (not id_txt and is_team_header(name_txt, allow_ato=True))

    def _is_unlabeled_subtotal(r: int, val: Decimal) -> bool:
        """Dòng không mang định danh NV nào nhưng bằng tổng (sai số <= 0.01) của >= 2 dòng NV liền kề."""
        if _has_identity(r):
            return False
        for step in (1, -1):
            block_sum, count, cur = Decimal(0), 0, r + step
            while cur in rec_by_row:
                rec_val = numeric_decimal(cell_value(grid, cur, amount_col))
                if rec_val is None:
                    break
                block_sum += rec_val
                count += 1
                cur += step
            if count >= 2 and abs(block_sum - val) <= _SUBTOTAL_TOL:
                return True
        return False

    total_rows = [r for r in range(first_row, grid.n_rows + 1) if _is_total_row(r)]
    breakdown_rows: set[int] = set()
    for r_tot in total_rows:
        tot_val = numeric_decimal(cell_value(grid, r_tot, amount_col))
        if tot_val is None or tot_val <= 0:
            continue
        anon_entries: list[tuple[int, Decimal]] = []
        for cur in range(r_tot + 1, grid.n_rows + 1):
            if cur in rec_by_row or _is_total_row(cur) or _is_group_row(cur) or is_column_index_row(grid, cur):
                break
            if _has_identity(cur):
                break
            cur_val = numeric_decimal(cell_value(grid, cur, amount_col))
            if cur_val is None or cur_val == 0:
                continue
            if cur_val < 0:
                break
            anon_entries.append((cur, cur_val))
        if anon_entries:
            breakdown_rows |= _match_breakdown_entries(anon_entries, tot_val)

    last_data_row = max(
        (
            r for r in range(first_row, grid.n_rows + 1)
            if not _is_total_row(r) and not _is_group_row(r) and (
                r in rec_by_row
                or _non_zero_ident(cell_value(grid, r, id_col))
                or (clean_text(cell_value(grid, r, name_col)) and numeric_decimal(cell_value(grid, r, amount_col)) not in (None, 0))
            )
        ),
        default=first_row - 1,
    )
    trailing_totals = [
        r for r in total_rows
        if r > last_data_row and (v := numeric_decimal(cell_value(grid, r, amount_col))) is not None and v > 0
    ]
    grand_row = trailing_totals[-1] if trailing_totals else None
    raw_grand = numeric_decimal(cell_value(grid, grand_row, amount_col)) if grand_row is not None else None
    grand_total = raw_grand if (raw_grand is not None and raw_grand > 0) else None

    indep_total = Decimal(0)
    x7_num = Decimal(0)
    sub_rows: list[int] = []
    excluded: list[ExcludedSourceRow] = []
    for row in range(first_row, grid.n_rows + 1):
        if is_column_index_row(grid, row) or _is_total_row(row) or _is_group_row(row) or row in breakdown_rows:
            continue
        val = numeric_decimal(cell_value(grid, row, amount_col))
        if val is None or val == 0:
            continue
        if row not in rec_by_row and _is_unlabeled_subtotal(row, val):
            sub_rows.append(row)
            continue
        indep_total += val
        rec = rec_by_row.get(row)
        if rec is None:
            excluded.append(ExcludedSourceRow(
                row, clean_text(cell_value(grid, row, id_col)), clean_text(cell_value(grid, row, name_col)), val,
            ))
        elif rec.amount is None:
            x7_num += val

    valid_sum = sum((rec.amount for rec in records if rec.amount is not None), Decimal(0))
    target = grand_total if (grand_total is not None and grand_total > 0) else (valid_sum + x7_num)
    tol = _SUBTOTAL_TOL if x7_num > 0 else Decimal(0)
    post_drop = _filter_post_total_breakdown(excluded, last_data_row, target, tol, _has_identity)

    summary_markers = [*total_rows, *sub_rows, *post_drop]
    min_summary_row = min(summary_markers) if summary_markers else None
    if min_summary_row is not None:
        for item in excluded:
            r = item.row_index
            if (
                r not in post_drop
                and r > last_data_row
                and r > min_summary_row
                and not _has_identity(r)
                and _has_accounting_note_before_amount(grid, r, amount_col)
            ):
                post_drop.add(r)

    if post_drop:
        dropped_sum = sum((item.amount for item in excluded if item.row_index in post_drop), Decimal(0))
        indep_total -= dropped_sum
        excluded = [item for item in excluded if item.row_index not in post_drop]

    return SourceTotalScan(indep_total, grand_total, x7_num, excluded)
