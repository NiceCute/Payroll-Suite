"""Tiện ích THUẦN cho kế hoạch ghi (không mở/ghi Excel): so sánh giá trị ô, gom ô theo sheet/dải liền kề."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from core.formula_snapshot import is_formula
from core.models import WriteCellOp

#: Một dải ghi: (dòng, cột bắt đầu, loại "clear"/"formula"/"value", các giá trị liên tiếp).
CellRun = tuple[int, int, str, list[Any]]
_PLAIN_NUMERIC_STR = re.compile(r"^-?\d+(\.\d+)?$")
_NUMERIC_TYPES = (int, float, Decimal)


def values_equal(actual: Any, expected: Any) -> bool:
    """So sánh giá trị ô giữa xlrd/openpyxl/COM: số so theo giá trị, chuỗi theo NFC, rỗng ≡ None.

    A-12: Chuỗi chỉ được ép sang số khi khớp số thập phân thông thường ``^-?\\d+(\\.\\d+)?$``
    (tuyệt đối không ép dạng khoa học như ``"1e3"``).
    """
    if actual in (None, "") and expected in (None, ""):
        return True
    if isinstance(actual, bool) or isinstance(expected, bool):
        return actual == expected
    if isinstance(actual, _NUMERIC_TYPES) and isinstance(expected, _NUMERIC_TYPES):
        return float(actual) == float(expected)
    if isinstance(actual, str) and isinstance(expected, str):
        return unicodedata.normalize("NFC", actual) == unicodedata.normalize("NFC", expected)
    if isinstance(actual, str) and isinstance(expected, _NUMERIC_TYPES):
        return bool(_PLAIN_NUMERIC_STR.match(actual)) and float(actual) == float(expected)
    if isinstance(actual, _NUMERIC_TYPES) and isinstance(expected, str):
        return bool(_PLAIN_NUMERIC_STR.match(expected)) and float(actual) == float(expected)
    return actual == expected


def group_by_sheet(ops: Sequence[WriteCellOp]) -> dict[str, list[WriteCellOp]]:
    grouped: dict[str, list[WriteCellOp]] = {}
    for op in ops:
        grouped.setdefault(op.sheet_name, []).append(op)
    return grouped


def contiguous_runs(ops: Sequence[WriteCellOp]) -> list[CellRun]:
    """Gom ô liền kề cùng dòng, cùng loại để ghi theo dải (nhanh hơn ghi từng ô qua COM)."""
    runs: list[CellRun] = []
    for op in sorted(ops, key=lambda item: (item.row, item.col)):
        kind = "clear" if op.new_value is None else "formula" if is_formula(op.new_value) else "value"
        last = runs[-1] if runs else None
        if last and last[0] == op.row and last[2] == kind and last[1] + len(last[3]) == op.col:
            last[3].append(op.new_value)
        else:
            runs.append((op.row, op.col, kind, [op.new_value]))
    return runs
