"""Nhận diện bố cục linh hoạt 3 tầng cho sheet NGUỒN (Lương/Tạm ứng) và sheet NGÂN HÀNG đích.

Tầng 1 — Hồ sơ đã lưu (``TemplateStore``, khóa theo dấu vân tay dòng tiêu đề).
Tầng 2 — Từ điển đồng nghĩa (1.0 / 0.9) + khớp gần đúng (fuzzy) + dò heuristic cột KHÔNG tiêu đề
         (``W`` = Tên không dấu, ``X`` = STK trên HLCK).
Tầng 3 — Người dùng chỉ định tay (``overrides``) — luôn thắng.
Kết quả kèm điểm tin cậy từng cột, tỷ lệ số tiền hợp lệ và 3 dòng mẫu để người dùng kiểm tra.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from core.header_matching import (
    BANK_FORBIDDEN_HEADERS,
    BANK_TARGET_RULES,
    SOURCE_RULES,
    HeaderRule,
    fuzzy_match_header,
    rule_match_header,
)
from core.layout_rows import (
    SAMPLE_SIZE,
    amount_valid_ratio,
    bank_data_rows,
    collect_samples,
    source_data_rows,
    source_data_rows_by_account,
)
from core.account_heuristics import (
    headerless_column_scores,
    is_approx_amount_column,
    looks_like_account,
    looks_like_ascii_name,
)
from core.models import BankType, SheetGrid
from core.normalize import clean_text, header_key, normalize_nfc
from core.template_store import LayoutProfile, TemplateStore

KIND_SOURCE = "SOURCE"
KIND_BANK = "BANK"
TIER_PROFILE = "PROFILE"
TIER_SYNONYM = "SYNONYM"
TIER_FUZZY = "FUZZY"
TIER_HEURISTIC = "HEURISTIC"
TIER_MANUAL = "MANUAL"
SOURCE_REQUIRED: tuple[str, ...] = ("employee_id", "raw_name", "amount")
SOURCE_SHARED_IDENTITY_FIELDS: frozenset[str] = frozenset({"employee_id", "bank_account"})
BANK_REQUIRED: tuple[str, ...] = ("bank_account", "amount")
MAX_HEADER_SCAN = 30
MAX_HEADER_DEPTH = 3
HEURISTIC_WEIGHT = 0.8
_ID_LIKE = re.compile(r"^[0-9][0-9/\-.]{3,}$")


class LayoutDetectionError(Exception):
    """Không nhận diện đủ cột bắt buộc. ``partial`` chứa kết quả dở dang để người dùng chỉ định tay."""

    def __init__(self, message: str, missing: Sequence[str], partial: LayoutDetectionResult | None = None) -> None:
        super().__init__(message)
        self.missing = list(missing)
        self.partial = partial


@dataclass(slots=True)
class FieldMatch:
    field: str
    col: int
    tier: str
    confidence: float
    header_text: str = ""


@dataclass(slots=True)
class LayoutDetectionResult:
    kind: str
    sheet_name: str
    header_row: int
    header_depth: int
    data_rows: list[int]
    fields: dict[str, FieldMatch]
    confidence: float
    amount_valid_ratio: float
    samples: list[dict[str, Any]]
    fingerprint: str
    warnings: list[str] = field(default_factory=list)
    bank_type: BankType | None = None
    title_cell: tuple[int, int] | None = None
    title_text: str = ""

    @property
    def column_map(self) -> dict[str, int]:
        return {name: match.col for name, match in self.fields.items()}

    def col(self, field_name: str) -> int | None:
        match = self.fields.get(field_name)
        return match.col if match else None


# ----------------------------------------------------------------------------- Dòng tiêu đề
def _row_is_header_continuation(grid: SheetGrid, row: int) -> bool:
    values = [grid.value(row, col) for col in range(1, grid.n_cols + 1)]
    texts = [v for v in values if v is not None and not (isinstance(v, str) and not v.strip())]
    return bool(texts) and all(isinstance(v, str) and not _ID_LIKE.match(clean_text(v)) for v in texts)


def _header_depth(grid: SheetGrid, row: int) -> int:
    depth = 1
    while depth < MAX_HEADER_DEPTH and row + depth <= grid.n_rows and _row_is_header_continuation(grid, row + depth):
        depth += 1
    return depth


def row_fingerprint(grid: SheetGrid, row: int, kind: str) -> str:
    parts = [f"{col}={header_key(grid.value(row, col))}" for col in range(1, grid.n_cols + 1)
             if header_key(grid.value(row, col))]
    return hashlib.sha1(f"{kind}|{'|'.join(parts)}".encode()).hexdigest()[:16] if parts else ""


def _column_candidates(grid: SheetGrid, row: int, depth: int, col: int) -> list[tuple[str, str]]:
    raw = [clean_text(grid.value(r, col)) for r in range(row, row + depth)]
    keys = [(header_key(text), text) for text in raw if header_key(text)]
    if len(keys) > 1:
        keys.append((" ".join(k for k, _ in keys), " / ".join(t for _, t in keys)))
    return keys


def _auto_fields(grid: SheetGrid, row: int, depth: int, rules: Sequence[HeaderRule], forbidden: frozenset[str],
                 warnings: list[str]) -> dict[str, FieldMatch]:
    candidates: dict[str, list[FieldMatch]] = {}
    for col in range(1, grid.n_cols + 1):
        best: FieldMatch | None = None
        for key, text in _column_candidates(grid, row, depth, col):
            if key in forbidden:
                best = None
                break
            hit, tier = rule_match_header(key, rules), TIER_SYNONYM
            if hit is None:
                hit, tier = fuzzy_match_header(key, rules), TIER_FUZZY
            if hit and (best is None or hit[1] > best.confidence):
                best = FieldMatch(hit[0], col, tier, hit[1], text)
        if best:
            candidates.setdefault(best.field, []).append(best)
    fields: dict[str, FieldMatch] = {}
    for name, items in candidates.items():
        items.sort(key=lambda m: (-m.confidence, m.col))
        fields[name] = items[0]
        if len(items) > 1 and items[1].confidence >= items[0].confidence:
            warnings.append(f"AMBIGUOUS_COLUMN:{name}:{[m.col for m in items]}")
    return fields


def _profile_fields(grid: SheetGrid, row: int, profile: LayoutProfile) -> dict[str, FieldMatch]:
    return {name: FieldMatch(name, col, TIER_PROFILE, 1.0, clean_text(grid.value(row, col)))
            for name, col in profile.column_map.items() if col > 0}


def _find_profile(grid: SheetGrid, kind: str, store: TemplateStore | None) -> tuple[int, LayoutProfile] | None:
    if store is None:
        return None
    for row in range(1, min(grid.n_rows, MAX_HEADER_SCAN) + 1):
        fingerprint = row_fingerprint(grid, row, kind)
        profile = store.get(kind, fingerprint) if fingerprint else None
        if profile is not None:
            return row, profile
    return None


def _apply_overrides(fields: dict[str, FieldMatch], grid: SheetGrid, row: int,
                     overrides: dict[str, int] | None, kind: str = KIND_SOURCE) -> None:
    for name, col in (overrides or {}).items():
        if col <= 0:
            fields.pop(name, None)
            continue
        for other in [k for k, m in fields.items() if m.col == col and k != name]:
            if kind == KIND_SOURCE and {name, other} <= SOURCE_SHARED_IDENTITY_FIELDS:
                continue
            del fields[other]
        fields[name] = FieldMatch(name, col, TIER_MANUAL, 1.0, clean_text(grid.value(row, col)) if row >= 1 else "")


def _has_required_fields(kind: str, fields: dict[str, FieldMatch], required: Sequence[str]) -> bool:
    if kind == KIND_SOURCE:
        return "raw_name" in fields and "amount" in fields and bool(SOURCE_SHARED_IDENTITY_FIELDS & fields.keys())
    return set(required) <= fields.keys()


def _locate_header(grid: SheetGrid, kind: str, rules: Sequence[HeaderRule], required: Sequence[str],
                   forbidden: frozenset[str], store: TemplateStore | None, header_row: int | None,
                   overrides: dict[str, int] | None,
                   warnings: list[str]) -> tuple[int, int, dict[str, FieldMatch], bool]:
    hit = _find_profile(grid, kind, store) if header_row is None else None
    if hit is not None:
        row, profile = hit
        fields = _profile_fields(grid, row, profile)
        _apply_overrides(fields, grid, row, overrides, kind)
        return row, _header_depth(grid, row), fields, True
    rows = [header_row] if header_row else range(1, min(grid.n_rows, MAX_HEADER_SCAN) + 1)
    best: tuple[int, int, dict[str, FieldMatch]] | None = None
    for row in rows:
        if header_row is None and not _auto_fields(grid, row, 1, rules, forbidden, []):
            continue
        depth = _header_depth(grid, row)
        row_warnings: list[str] = []
        fields = _auto_fields(grid, row, depth, rules, forbidden, row_warnings)
        _apply_overrides(fields, grid, row, overrides, kind)
        if _has_required_fields(kind, fields, required):
            warnings.extend(row_warnings)
            return row, depth, fields, False
        if best is None or len(fields) > len(best[2]):
            best = (row, depth, fields)
    if best is None:
        if overrides and grid.n_rows >= 1:
            fallback: dict[str, FieldMatch] = {}
            _apply_overrides(fallback, grid, 1, overrides, kind)
            return 1, 1, fallback, False
        return 0, 0, {}, False
    return best[0], best[1], best[2], False


# ----------------------------------------------------------------------------- Dòng dữ liệu
def _confidence(fields: dict[str, FieldMatch], required: Sequence[str]) -> float:
    return round(min((fields[name].confidence for name in required if name in fields), default=0.0), 4)


def _add_headerless(grid: SheetGrid, row: int, depth: int, data_rows: list[int], fields: dict[str, FieldMatch],
                    warnings: list[str], disabled: set[str] | None = None) -> None:
    extra_rows = list(range(row + 1, row + depth))
    amount_col = fields["amount"].col if "amount" in fields else None
    for name, predicate in (("bank_account", looks_like_account), ("transfer_name_ascii", looks_like_ascii_name)):
        if name in fields or (disabled and name in disabled):
            continue
        used = {m.col for m in fields.values()}
        scores = headerless_column_scores(grid, row, data_rows, used, predicate, extra_rows)
        if name == "bank_account" and amount_col is not None:
            scores = [(r, c) for r, c in scores if not is_approx_amount_column(grid, data_rows, c, amount_col)]
        if len(scores) == 1:
            ratio, col = scores[0]
            fields[name] = FieldMatch(name, col, TIER_HEURISTIC, round(ratio * HEURISTIC_WEIGHT, 4), "")
        elif scores:
            warnings.append(f"AMBIGUOUS_COLUMN:{name}:{[c for _, c in scores]}")


# ----------------------------------------------------------------------------- API công khai
def detect_source_layout(grid: SheetGrid, store: TemplateStore | None = None,
                         overrides: dict[str, int] | None = None,
                         header_row: int | None = None) -> LayoutDetectionResult:
    """Nhận diện sheet nguồn (HLCK / Tạm ứng): Họ tên, Số tiền + (Số thẻ hoặc STK)."""
    warnings: list[str] = []
    row, depth, fields, from_profile = _locate_header(
        grid, KIND_SOURCE, SOURCE_RULES, SOURCE_REQUIRED, frozenset(), store, header_row, overrides, warnings,
    )
    data_rows: list[int] = []
    if {"employee_id", "raw_name"} <= fields.keys():
        data_rows = source_data_rows(grid, row + depth, fields["employee_id"].col, fields["raw_name"].col)
    elif {"bank_account", "raw_name"} <= fields.keys():
        data_rows = source_data_rows_by_account(grid, row + depth, fields["bank_account"].col, fields["raw_name"].col)
    if data_rows:
        if not from_profile:
            disabled = {k for k, v in (overrides or {}).items() if v <= 0}
            _add_headerless(grid, row, depth, data_rows, fields, warnings, disabled)
        _apply_overrides(fields, grid, row, overrides, KIND_SOURCE)
    req_conf = ("employee_id" if "employee_id" in fields else "bank_account", "raw_name", "amount")
    cmap = {name: m.col for name, m in fields.items()}
    result = LayoutDetectionResult(
        KIND_SOURCE, grid.sheet_name, row, depth, data_rows, fields, _confidence(fields, req_conf),
        amount_valid_ratio(grid, data_rows, fields["amount"].col if "amount" in fields else None),
        collect_samples(grid, data_rows, cmap), row_fingerprint(grid, row, KIND_SOURCE) if row else "", warnings,
    )
    missing = ([] if (SOURCE_SHARED_IDENTITY_FIELDS & fields.keys()) else ["employee_id"]) + [
        name for name in ("raw_name", "amount") if name not in fields
    ]
    if missing or not data_rows:
        raise LayoutDetectionError(
            f"Sheet '{grid.sheet_name}': không nhận diện được {missing or ['dòng dữ liệu nhân viên']}",
            missing or ["data_rows"], result)
    return result


def detect_bank_target_layout(grid: SheetGrid, store: TemplateStore | None = None,
                              overrides: dict[str, int] | None = None,
                              expected_type: BankType | None = None) -> LayoutDetectionResult:
    """Nhận diện sheet NH đích. ACB ↔ không có cột Mã NH; Thông thường ↔ có cột Mã NH."""
    if overrides and "employee_id" in overrides:
        raise LayoutDetectionError("File NH đích không được ánh xạ cột mã nhân viên/Số thẻ", ["employee_id"])
    warnings: list[str] = []
    row, depth, fields, _ = _locate_header(
        grid, KIND_BANK, BANK_TARGET_RULES, BANK_REQUIRED, BANK_FORBIDDEN_HEADERS, store, None, overrides, warnings,
    )
    if row >= 1:
        for fname, match in fields.items():
            if any(k in BANK_FORBIDDEN_HEADERS for k, _ in _column_candidates(grid, row, max(1, depth), match.col)):
                raise LayoutDetectionError("File NH đích không được ánh xạ cột 'Số thẻ' (số thẻ ATM)", [fname])
    data_rows: list[int] = []
    if "bank_account" in fields:
        name_col = fields["beneficiary_name"].col if "beneficiary_name" in fields else None
        data_rows = bank_data_rows(grid, row + depth, fields["bank_account"].col, name_col, warnings)
    bank_type = BankType.THONG_THUONG if "bank_code" in fields else BankType.ACB
    if expected_type is not None and expected_type is not bank_type:
        warnings.append(f"BANK_TYPE_MISMATCH:expected={expected_type.value}:detected={bank_type.value}")
    title_raw = grid.value(1, 1) if row > 1 else None
    title = normalize_nfc(title_raw) if title_raw is not None else ""
    cmap = {name: m.col for name, m in fields.items()}
    result = LayoutDetectionResult(
        KIND_BANK, grid.sheet_name, row, depth, data_rows, fields, _confidence(fields, BANK_REQUIRED),
        amount_valid_ratio(grid, data_rows, fields["amount"].col if "amount" in fields else None),
        collect_samples(grid, data_rows, cmap), row_fingerprint(grid, row, KIND_BANK) if row else "", warnings,
        bank_type=bank_type, title_cell=(1, 1) if row > 1 else None, title_text=title,
    )
    missing = [name for name in BANK_REQUIRED if name not in fields]
    if missing:
        raise LayoutDetectionError(f"Sheet '{grid.sheet_name}': thiếu cột {missing}", missing, result)
    return result


def profile_from_result(result: LayoutDetectionResult, label: str = "") -> LayoutProfile:
    """Tạo hồ sơ để lưu sau khi người dùng xác nhận ánh xạ (Tầng 1 cho lần sau)."""
    return LayoutProfile(result.fingerprint, result.kind, result.header_row, result.column_map, label)
