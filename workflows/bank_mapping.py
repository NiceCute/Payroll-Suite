"""Facade ghép cột 3 tầng cho ``MappingDialog`` (Tầng 1 Mẫu đã lưu · Tầng 2 Gợi ý · Tầng 3 Thủ công).

GUI chỉ gọi module này — không import trực tiếp ``core/excel_reader``, ``core/layout_detector`` hay
``core/template_store``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.excel_reader import read_sheet_grid
from core.header_matching import BANK_FORBIDDEN_HEADERS
from core.layout_detector import (
    KIND_BANK,
    KIND_SOURCE,
    SOURCE_SHARED_IDENTITY_FIELDS,
    FieldMatch,
    LayoutDetectionError,
    LayoutDetectionResult,
    TIER_MANUAL,
    detect_bank_target_layout,
    detect_source_layout,
    row_fingerprint,
)
from core.models import BankType, DisbursementMode, SheetGrid
from core.normalize import clean_text, header_key
from core.sheet_selector import SheetCandidate, rank_bank_sheets, rank_source_sheets
from core.template_store import LayoutProfile, TemplateStore

__all__ = [
    "BANK_FIELD_SPECS",
    "ColumnChoice",
    "FieldMappingInfo",
    "KIND_BANK",
    "KIND_SOURCE",
    "MappingInspection",
    "SOURCE_FIELD_SPECS",
    "SOURCE_SHARED_IDENTITY_FIELDS",
    "col_letter",
    "inspect_file_mapping",
    "save_mapping_profile",
    "suggest_bank_sheets",
]

SOURCE_FIELD_SPECS: tuple[tuple[str, bool], ...] = (
    ("employee_id", False),
    ("raw_name", True),
    ("amount", True),
    ("bank_account", False),
    ("transfer_name_ascii", False),
)
BANK_FIELD_SPECS: tuple[tuple[str, bool], ...] = (
    ("bank_account", True),
    ("amount", True),
    ("beneficiary_name", False),
    ("bank_code", False),
    ("description", False),
)
MAX_SAMPLE_CHARS = 36
MAX_SAMPLE_ROWS = 3


@dataclass(frozen=True, slots=True)
class ColumnChoice:
    col_index: int
    col_letter: str
    header_text: str
    samples: tuple[str, ...]
    forbidden_on_bank: bool = False


@dataclass(frozen=True, slots=True)
class FieldMappingInfo:
    field: str
    required: bool
    selected_col: int | None
    tier: str
    confidence: float
    header_text: str = ""


@dataclass(slots=True)
class MappingInspection:
    file_path: Path
    kind: str  # "SOURCE" | "BANK"
    sheet_name: str
    sheet_candidates: list[SheetCandidate]
    header_row: int
    header_depth: int
    fingerprint: str
    overall_confidence: float
    fields: list[FieldMappingInfo]
    columns: list[ColumnChoice]
    warnings: list[str] = field(default_factory=list)
    saved_profile_label: str | None = None
    bank_type: BankType | None = None


def col_letter(col: int) -> str:
    """1 → ``'A'``, 26 → ``'Z'``, 27 → ``'AA'``."""
    letters: list[str] = []
    n = max(1, int(col))
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(65 + rem))
    return "".join(reversed(letters))


def _format_sample(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        text = str(int(value))
    else:
        text = clean_text(value)
    return text if len(text) <= MAX_SAMPLE_CHARS else text[: MAX_SAMPLE_CHARS - 1] + "…"


def _header_label(grid: SheetGrid, header_row: int, depth: int, col: int) -> str:
    if header_row < 1:
        return ""
    parts: list[str] = []
    for row in range(header_row, min(grid.n_rows + 1, header_row + max(1, depth))):
        text = clean_text(grid.value(row, col))
        if text and text not in parts:
            parts.append(text)
    return " / ".join(parts)


def _sample_rows(grid: SheetGrid, header_row: int, depth: int, data_rows: list[int]) -> list[int]:
    if data_rows:
        return data_rows[:MAX_SAMPLE_ROWS]
    start = max(1, header_row + max(1, depth)) if header_row >= 1 else 1
    picked: list[int] = []
    for row in range(start, min(grid.n_rows + 1, start + 30)):
        if any(clean_text(grid.value(row, c)) for c in range(1, grid.n_cols + 1)):
            picked.append(row)
            if len(picked) >= MAX_SAMPLE_ROWS:
                break
    return picked


def _build_columns(grid: SheetGrid, header_row: int, depth: int, sample_indices: list[int]) -> list[ColumnChoice]:
    choices: list[ColumnChoice] = []
    hdr_end = min(grid.n_rows + 1, header_row + max(1, depth)) if header_row >= 1 else 1
    for col in range(1, grid.n_cols + 1):
        header = _header_label(grid, header_row, depth, col)
        samples = tuple(_format_sample(grid.value(r, col)) for r in sample_indices)
        if header or any(samples):
            forbidden = header_row >= 1 and any(
                header_key(grid.value(r, col)) in BANK_FORBIDDEN_HEADERS for r in range(header_row, hdr_end)
            )
            choices.append(ColumnChoice(col, col_letter(col), header, samples, forbidden))
    return choices


def suggest_bank_sheets(path: Path, store: TemplateStore | None = None) -> list[SheetCandidate]:
    return rank_bank_sheets(Path(path), store or TemplateStore())


def inspect_file_mapping(
    path: Path,
    kind: str,
    mode: DisbursementMode | None = None,
    sheet_name: str | None = None,
    overrides: dict[str, int] | None = None,
    bank_type: BankType | None = None,
    store: TemplateStore | None = None,
) -> MappingInspection:
    """Đọc cấu trúc file và trả đầy đủ gợi ý 3 tầng + 3 dòng mẫu cho từng cột (không fail khi thiếu cột)."""
    file_path = Path(path)
    profile_store = store or TemplateStore()
    if kind == KIND_SOURCE:
        candidates = rank_source_sheets(file_path, mode or DisbursementMode.MONTHLY_SALARY, profile_store)
        specs = SOURCE_FIELD_SPECS
    else:
        candidates = rank_bank_sheets(file_path, profile_store)
        specs = BANK_FIELD_SPECS
    chosen = sheet_name or next((c.sheet_name for c in candidates if c.usable), None)
    if chosen is None and candidates:
        chosen = candidates[0].sheet_name
    if chosen is None:
        raise ValueError(f"Không tìm thấy sheet nào trong '{file_path.name}'")
    grid = read_sheet_grid(file_path, chosen)
    result: LayoutDetectionResult | None = None
    warnings: list[str] = []
    try:
        if kind == KIND_SOURCE:
            result = detect_source_layout(grid, profile_store, overrides)
        else:
            result = detect_bank_target_layout(grid, profile_store, overrides, bank_type)
    except LayoutDetectionError as exc:
        result = exc.partial
        warnings.append(str(exc))

    header_row = result.header_row if result and result.header_row >= 1 else 1
    header_depth = result.header_depth if result and result.header_depth >= 1 else 1
    data_rows = result.data_rows if result else []
    fingerprint = (result.fingerprint if result and result.fingerprint else row_fingerprint(grid, header_row, kind))
    detected_fields = dict(result.fields) if result else {}
    ovr = overrides or {}
    for field_name, col in ovr.items():
        if col <= 0:
            detected_fields.pop(field_name, None)
        elif field_name not in detected_fields:
            detected_fields[field_name] = FieldMatch(
                field_name, col, TIER_MANUAL, 1.0, _header_label(grid, header_row, header_depth, col),
            )

    saved = profile_store.get(kind, fingerprint) if fingerprint else None
    field_infos: list[FieldMappingInfo] = []
    for name, required in specs:
        match = detected_fields.get(name)
        if match is not None:
            field_infos.append(FieldMappingInfo(name, required, match.col, match.tier, match.confidence, match.header_text))
        elif name in ovr and ovr[name] <= 0:
            field_infos.append(FieldMappingInfo(name, required, None, TIER_MANUAL, 1.0, ""))
        elif saved is not None and name in saved.column_map and saved.column_map[name] <= 0:
            field_infos.append(FieldMappingInfo(name, required, None, "PROFILE", 1.0, ""))
        else:
            field_infos.append(FieldMappingInfo(name, required, None, "MISSING", 0.0, ""))

    sample_indices = _sample_rows(grid, header_row, header_depth, data_rows)
    columns = _build_columns(grid, header_row, header_depth, sample_indices)
    all_warnings = (list(result.warnings) if result else []) + warnings
    confidence = result.confidence if result else 0.0
    detected_bank = result.bank_type if result else bank_type
    return MappingInspection(
        file_path, kind, grid.sheet_name, candidates, header_row, header_depth, fingerprint, confidence,
        field_infos, columns, all_warnings, saved.label if saved else None, detected_bank,
    )


def save_mapping_profile(
    inspection: MappingInspection,
    column_map: dict[str, int],
    label: str = "",
    store: TemplateStore | None = None,
) -> LayoutProfile:
    """Lưu cấu hình ghép cột vào ``TemplateStore`` để các kỳ sau tự nhận diện ở Tầng 1."""
    profile_store = store or TemplateStore()
    min_col = 0 if inspection.kind == KIND_SOURCE else 1
    profile = LayoutProfile(
        fingerprint=inspection.fingerprint,
        kind=inspection.kind,
        header_row=max(1, inspection.header_row),
        column_map={k: int(v) for k, v in column_map.items() if int(v) >= min_col},
        label=(label or inspection.file_path.stem).strip(),
    )
    return profile_store.save(profile)
