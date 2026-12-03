"""Chấm điểm & gợi ý sheet (Quyết định nghiệp vụ M1 #1): tự chọn sheet sạch nhất, người dùng đổi tay được.

Nguồn: ưu tiên 0 lỗi ``#REF!``, số tiền nguyên dương, có cột STK + Tên không dấu (``'HLCK05.26 (2)'``
thắng bản nháp ``'HLCK05.26'`` chứa ``#REF!`` và số lẻ). NH đích: loại sheet hướng dẫn / khóa / ẩn /
``'Soạn lệnh'``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from core.excel_reader import ExcelReadError, read_sheet_grid, read_workbook_sheets
from core.layout_detector import (
    LayoutDetectionError,
    LayoutDetectionResult,
    detect_bank_target_layout,
    detect_source_layout,
)
from core.models import DisbursementMode, SheetGrid, SheetMeta
from core.normalize import header_key
from core.template_store import TemplateStore

FORBIDDEN_BANK_SHEET_KEYWORDS = ("SOAN LENH",)
REASON_REF_ERRORS = "HAS_EXCEL_ERRORS"
REASON_UNCACHED = "UNCACHED_FORMULAS"
REASON_FRACTIONAL = "NON_INTEGER_AMOUNTS"
REASON_NO_ACCOUNT = "NO_ACCOUNT_COLUMN"
REASON_NO_ASCII = "NO_ASCII_NAME_COLUMN"
REASON_UNDETECTED = "LAYOUT_NOT_DETECTED"


@dataclass(slots=True)
class SheetCandidate:
    sheet_name: str
    score: float
    layout: LayoutDetectionResult | None
    error_count: int = 0
    reasons: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return self.layout is not None


def score_source_layout(layout: LayoutDetectionResult, grid: SheetGrid,
                        mode: DisbursementMode) -> tuple[float, list[str]]:
    """Điểm 0..100: tin cậy ánh xạ 40 + số tiền hợp lệ 35 + cột phụ 15 + quy mô 10 − phạt lỗi."""
    reasons: list[str] = []
    score = 40 * layout.confidence + 35 * layout.amount_valid_ratio + 10 * min(len(layout.data_rows) / 50, 1.0)
    if layout.amount_valid_ratio < 0.95:
        reasons.append(REASON_FRACTIONAL)
    if mode is DisbursementMode.MONTHLY_SALARY:
        if layout.col("bank_account"):
            score += 10
        else:
            reasons.append(REASON_NO_ACCOUNT)
        if layout.col("transfer_name_ascii"):
            score += 5
        else:
            reasons.append(REASON_NO_ASCII)
    else:
        score += 15
    if grid.error_cells:
        score -= 25
        reasons.append(REASON_REF_ERRORS)
    if grid.uncached_formula_cells:
        score -= 40
        reasons.append(REASON_UNCACHED)
    return round(max(score, 0.0), 2), reasons


def _eligible_source(meta: SheetMeta) -> bool:
    return not meta.is_instruction and not meta.is_very_hidden and meta.n_rows > 0


def _eligible_bank(meta: SheetMeta) -> bool:
    key = header_key(meta.name)
    return (not meta.is_instruction and not meta.is_protected and not meta.is_hidden and meta.n_rows > 0
            and not any(word in key for word in FORBIDDEN_BANK_SHEET_KEYWORDS))


def rank_source_sheets(path: Path, mode: DisbursementMode,
                       store: TemplateStore | None = None) -> list[SheetCandidate]:
    """Mọi sheet hợp lệ, sắp theo điểm giảm dần (phần tử đầu = gợi ý mặc định)."""
    candidates: list[SheetCandidate] = []
    for meta in read_workbook_sheets(path):
        if not _eligible_source(meta):
            continue
        try:
            grid = read_sheet_grid(path, meta.name, strict_formula_cache=False)
            layout = detect_source_layout(grid, store)
        except (LayoutDetectionError, ExcelReadError):
            candidates.append(SheetCandidate(meta.name, 0.0, None, reasons=[REASON_UNDETECTED]))
            continue
        score, reasons = score_source_layout(layout, grid, mode)
        candidates.append(SheetCandidate(meta.name, score, layout, len(grid.error_cells), reasons))
    candidates.sort(key=lambda c: (-c.score, c.sheet_name))
    return candidates


def rank_bank_sheets(path: Path, store: TemplateStore | None = None) -> list[SheetCandidate]:
    candidates: list[SheetCandidate] = []
    for meta in read_workbook_sheets(path):
        if not _eligible_bank(meta):
            continue
        try:
            grid = read_sheet_grid(path, meta.name, strict_formula_cache=False)
            layout = detect_bank_target_layout(grid, store)
        except (LayoutDetectionError, ExcelReadError):
            candidates.append(SheetCandidate(meta.name, 0.0, None, reasons=[REASON_UNDETECTED]))
            continue
        score = 80 * layout.confidence + 20 * min(len(layout.data_rows) / 20, 1.0) - (25 if grid.error_cells else 0)
        candidates.append(SheetCandidate(meta.name, round(score, 2), layout, len(grid.error_cells)))
    candidates.sort(key=lambda c: (-c.score, c.sheet_name))
    return candidates


def protected_sheet_names(path: Path) -> list[str]:
    """Sheet bị khóa / ẩn / hướng dẫn / 'Soạn lệnh' — tuyệt đối không được nằm trong WritePlan."""
    return [meta.name for meta in read_workbook_sheets(path) if not _eligible_bank(meta)]
