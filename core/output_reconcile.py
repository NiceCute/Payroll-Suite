"""Đối soát tổng tiền thực tế & kiểu số của file ngân hàng xuất ra (M7B-1: A-08 & A-12).

Module CHỈ ĐỌC / TÍNH TOÁN (không bao giờ ghi file Excel, không import ``PySide6`` hay ``gui/``).
"""

from __future__ import annotations

import math
import re
from decimal import Decimal
from typing import Any

from core.bank_session import BankSession
from core.com_session import used_extent
from core.i18n_catalog import tr
from core.models import WritePlan
from core.normalize import clean_text, header_key
from core.record_extractor import is_total_label

DIFF_TEXT_AMOUNT = "TEXT_AMOUNT"
DIFF_OUTPUT_TOTAL_MISMATCH = "OUTPUT_TOTAL_MISMATCH"
_PLAIN_NUM = re.compile(r"^-?\d+(\.\d+)?$")
_DATE_FOOTER = re.compile(r"\bNGAY\b.*\bTHANG\b.*\bNAM\b")
_FOOTER_KEYWORDS = (
    "NGUOI LAP",
    "LAP BIEU",
    "KE TOAN",
    "GIAM DOC",
    "CHU TAI KHOAN",
    "THU QUY",
    "KIEM SOAT",
    "PHU TRACH",
    "DUYET",
    "KY TEN",
    "KY HO TEN",
    "KY GHI RO",
    "DONG DAU",
    "BANG CHU",
)


def parse_retained_cell_amount(raw: Any) -> Decimal | None:
    """Đọc giá trị số tiền cũ trên dòng X5 (``KEEP``/``SKIP``): rỗng → ``0``, chữ lỗi → ``None``."""
    if raw in (None, "", 0, 0.0) and not isinstance(raw, bool):
        return Decimal(0)
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return Decimal(raw)
    if isinstance(raw, float):
        return Decimal(repr(raw)) if math.isfinite(raw) else None
    if isinstance(raw, Decimal):
        return raw if raw.is_finite() else None
    if isinstance(raw, str):
        txt = raw.strip()
        if not txt:
            return Decimal(0)
        return Decimal(txt) if _PLAIN_NUM.match(txt) else None
    return None


def target_retained_x5_amount(bs: BankSession, target_id: str) -> Decimal:
    """Tổng số tiền cũ của các dòng X5 thuộc ``target_id`` đã được chọn tường minh ``KEEP`` hoặc ``SKIP``."""
    total = Decimal(0)
    for eid, (tid, row) in bs.x5_rows.items():
        if tid != target_id:
            continue
        item = bs.exception(eid)
        if item.is_resolved() and item.selected_action in ("KEEP", "SKIP"):
            parsed = parse_retained_cell_amount(row.current_amount)
            if parsed is not None:
                total += parsed
    return total


def target_planned_write_amount(bs: BankSession, target_id: str) -> Decimal:
    """Tổng tiền kế hoạch ghi mới (chỉ các dòng nhân viên ``WRITE``, không tính tiêu đề/X5)."""
    target = bs.targets[target_id]
    plan = bs.session.plans.get(target_id)
    amount_col = target.layout.col("amount")
    if plan is None or amount_col is None:
        return Decimal(0)
    x5_row_indices = {row.row_index for tid, row in bs.x5_rows.values() if tid == target_id}
    return sum(
        (
            Decimal(int(op.new_value))
            for op in plan.ops
            if op.col == amount_col and op.row not in x5_row_indices and isinstance(op.new_value, (int, float, Decimal))
        ),
        Decimal(0),
    )


def target_expected_output_total(bs: BankSession, target_id: str) -> Decimal:
    """Tổng tiền thực tế dự kiến nằm trong 1 file NH xuất = ``planned_target + Σ tiền cũ X5 KEEP/SKIP``."""
    return target_planned_write_amount(bs, target_id) + target_retained_x5_amount(bs, target_id)


def expected_actual_output_total(bs: BankSession) -> Decimal:
    """Tổng tiền thực tế dự kiến trên toàn bộ các file NH xuất của phiên."""
    retained = sum((target_retained_x5_amount(bs, tid) for tid in bs.targets), Decimal(0))
    return bs.session.total_planned_write_amount + retained


def verify_numeric_amount_cells(wb_after: Any, plan: WritePlan, report: Any, diff_cls: Any) -> None:
    """A-12: Mọi ô số trong kế hoạch ghi NH phải có ``Value2`` kiểu số và không định dạng chữ ``@``."""
    sheet: Any = None
    cell: Any = None
    try:
        for op in plan.ops:
            if isinstance(op.new_value, bool) or not isinstance(op.new_value, (int, float, Decimal)):
                continue
            sheet = wb_after.Worksheets(op.sheet_name)
            cell = sheet.Cells(op.row, op.col)
            val2 = cell.Value2
            num_fmt = str(getattr(cell, "NumberFormat", "") or "").strip()
            cell = sheet = None
            if isinstance(val2, bool) or not isinstance(val2, (int, float)) or num_fmt == "@":
                report.mismatches.append(
                    diff_cls(
                        op.sheet_name,
                        op.row,
                        op.col,
                        DIFF_TEXT_AMOUNT,
                        op.new_value,
                        tr("verify.err.text_amount", value=repr(val2), fmt=repr(num_fmt)),
                    )
                )
    finally:
        cell = sheet = None


def _looks_like_account(raw: Any) -> bool:
    if raw is None or isinstance(raw, bool):
        return False
    if isinstance(raw, int):
        s = str(raw)
    elif isinstance(raw, float):
        if not math.isfinite(raw) or not raw.is_integer() or raw <= 0:
            return False
        s = str(int(raw))
    elif isinstance(raw, str):
        s = raw.strip().lstrip("'").strip()
        if s.endswith(".0") and s[:-2].isdigit():
            s = s[:-2]
    else:
        return False
    return s.isdigit() and 6 <= len(s) <= 20 and int(s) > 0


def _has_footer_marker(text: str) -> bool:
    hk = header_key(text)
    if not hk:
        return False
    return bool(_DATE_FOOTER.search(hk)) or any(kw in hk for kw in _FOOTER_KEYWORDS)


def _to_2d(raw: Any, n_rows: int, n_cols: int) -> list[tuple[Any, ...]]:
    if raw is None and (n_rows > 1 or n_cols > 1):
        return [(None,) * n_cols for _ in range(n_rows)]
    if n_rows == 1 and n_cols == 1:
        return [(raw,)]
    if isinstance(raw, tuple):
        return [r if isinstance(r, tuple) else (r,) for r in raw]
    return [(raw,)]


def _sum_verified_amounts(
    val_rows: list[tuple[Any, ...]],
    fml_rows: list[tuple[Any, ...]],
    first_data_row: int,
    amount_col: int,
    target_sheet: str,
    report: Any,
    diff_cls: Any,
) -> Decimal:
    amt_idx = amount_col - 1
    last_acc_idx = -1
    for idx, v_row in enumerate(val_rows):
        if any(_looks_like_account(c) for ci, c in enumerate(v_row) if ci != amt_idx):
            last_acc_idx = idx

    actual_total = Decimal(0)
    in_footer = False
    for idx, (v_row, f_row) in enumerate(zip(val_rows, fml_rows, strict=False)):
        row_idx = first_data_row + idx
        val = v_row[amt_idx] if amt_idx < len(v_row) else None
        fml = f_row[amt_idx] if amt_idx < len(f_row) else None
        other_texts = [clean_text(c) for ci, c in enumerate(v_row) if ci != amt_idx and isinstance(c, str) and c.strip()]
        has_acc = any(_looks_like_account(c) for ci, c in enumerate(v_row) if ci != amt_idx)
        is_tot_row = (not has_acc) and any(is_total_label(t) for t in other_texts)
        if (isinstance(fml, str) and fml.startswith("=")) or is_tot_row:
            in_footer = True
            continue
        if idx > last_acc_idx and any(_has_footer_marker(t) for t in other_texts):
            in_footer = True
        if val in (None, ""):
            continue
        if not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val)):
            actual_total += Decimal(repr(val))
            continue
        if isinstance(val, str) and idx > last_acc_idx:
            val_txt = clean_text(val)
            if not val_txt:
                continue
            if _DATE_FOOTER.search(header_key(val_txt)):
                in_footer = True
                continue
            if not any(ch.isdigit() for ch in val_txt) and (
                in_footer or _has_footer_marker(val_txt) or is_total_label(val_txt)
            ):
                in_footer = True
                continue
        report.mismatches.append(
            diff_cls(
                target_sheet, row_idx, amount_col, DIFF_TEXT_AMOUNT, "number",
                tr("verify.err.text_amount_val", value=repr(val)),
            )
        )
    return actual_total


def verify_output_column_total(
    wb_after: Any,
    target_sheet: str,
    first_data_row: int,
    amount_col: int,
    expected_total: Decimal,
    report: Any,
    diff_cls: Any,
) -> Decimal:
    """A-08: Đọc ``Value2`` cột tiền mọi dòng dữ liệu trên file xuất và đối soát với ``expected_total``."""
    sheet: Any = None
    rng: Any = None
    c_start: Any = None
    c_end: Any = None
    try:
        sheet = wb_after.Worksheets(target_sheet)
        n_rows, n_cols = used_extent(sheet)
        if n_rows < first_data_row:
            actual_total = Decimal(0)
        else:
            scan_cols = max(amount_col, min(max(n_cols, 1), max(amount_col + 6, 16)))
            r_count = n_rows - first_data_row + 1
            c_start = sheet.Cells(first_data_row, 1)
            c_end = sheet.Cells(n_rows, scan_cols)
            rng = sheet.Range(c_start, c_end)
            c_start = c_end = None
            val_rows = _to_2d(rng.Value2, r_count, scan_cols)
            fml_rows = _to_2d(getattr(rng, "Formula", None), r_count, scan_cols)
            rng = None
            actual_total = _sum_verified_amounts(
                val_rows, fml_rows, first_data_row, amount_col, target_sheet, report, diff_cls,
            )
        report.actual_output_total = actual_total
        if actual_total != expected_total:
            exp_disp = int(expected_total) if expected_total == expected_total.to_integral_value() else str(expected_total)
            act_disp = int(actual_total) if actual_total == actual_total.to_integral_value() else float(actual_total)
            report.mismatches.append(
                diff_cls(target_sheet, 0, amount_col, DIFF_OUTPUT_TOTAL_MISMATCH, exp_disp, act_disp)
            )
        return actual_total
    finally:
        c_start = c_end = rng = sheet = None
