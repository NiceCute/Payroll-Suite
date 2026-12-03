"""Linh kiện phụ trợ dựng dòng ánh xạ cột & xem trước 3 dòng mẫu cho ``MappingDialog``."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QWidget

from gui.i18n import t
from gui.widgets.accounting_table import tabular_font
from gui.widgets.wheel_guard import guard_wheel
from workflows.bank_mapping import (
    KIND_BANK,
    KIND_SOURCE,
    SOURCE_SHARED_IDENTITY_FIELDS,
    ColumnChoice,
    FieldMappingInfo,
    MappingInspection,
)
from workflows.bank_workflow import BankType, DisbursementMode

DOT_SIZE = 8
LABEL_ALIGN = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


@dataclass
class MappingTargetSpec:
    """Mô tả 1 file cần ghép cột (file nguồn hoặc 1 trong các file NH đích)."""

    key: str
    label: str
    path: Path
    kind: str  # "SOURCE" | "BANK"
    mode: DisbursementMode | None = None
    sheet_name: str | None = None
    overrides: dict[str, int] = field(default_factory=dict)
    bank_type: BankType | None = None


@dataclass
class FieldRowWidgets:
    info: FieldMappingInfo
    label: QLabel
    combo: QComboBox
    dot: QFrame
    tier_label: QLabel
    sample_label: QLabel


def set_dot_tone(dot: QFrame, tone: str) -> None:
    if dot.property("tone") != tone:
        dot.setProperty("tone", tone)
        dot.style().unpolish(dot)
        dot.style().polish(dot)


def confidence_tone(tier: str, confidence: float, selected: int | None) -> str:
    if selected is None:
        return "neutral"
    return "success" if (tier in ("PROFILE", "MANUAL") or confidence >= 0.9) else "warning"


def tier_text(tier: str, confidence: float, selected: int | None) -> str:
    if selected is None:
        return t("mapping.tier.missing")
    pct = round(confidence * 100)
    if tier == "PROFILE":
        return t("mapping.tier.profile")
    if tier == "MANUAL":
        return t("mapping.tier.manual")
    return t("mapping.tier.auto" if confidence >= 0.9 else "mapping.tier.suggested", percent=pct)


def col_choice_label(col: ColumnChoice) -> str:
    if col.header_text:
        return t("mapping.col_option", letter=col.col_letter, header=col.header_text)
    return t("mapping.col_no_header", letter=col.col_letter)


def update_row_visual(row: FieldRowWidgets, cols_by_idx: dict[int, ColumnChoice], *, manual: bool) -> None:
    raw = row.combo.currentData()
    selected = int(raw) if isinstance(raw, int) and raw > 0 else None
    tier = "MANUAL" if (manual and selected is not None) else row.info.tier
    conf = 1.0 if (manual and selected is not None) else row.info.confidence
    set_dot_tone(row.dot, confidence_tone(tier, conf, selected))
    row.tier_label.setText(tier_text(tier, conf, selected))
    choice = cols_by_idx.get(selected) if isinstance(selected, int) else None
    if choice and any(choice.samples):
        non_empty = [s for s in choice.samples if s]
        row.sample_label.setText("  ·  ".join(non_empty))
        row.sample_label.setToolTip("\n".join(non_empty))
    else:
        row.sample_label.setText(t("mapping.no_samples"))
        row.sample_label.setToolTip("")


def extract_column_map(rows: Sequence[FieldRowWidgets]) -> dict[str, int]:
    return {
        r.info.field: int(col)
        for r in rows
        if isinstance(col := r.combo.currentData(), int) and col > 0
    }


def build_manual_overrides(rows: Sequence[FieldRowWidgets], prev_ovr: dict[str, int]) -> dict[str, int]:
    overrides: dict[str, int] = {}
    for row in rows:
        raw = row.combo.currentData()
        col = int(raw) if isinstance(raw, int) and raw > 0 else None
        fname = row.info.field
        if col is not None:
            if col != row.info.selected_col or row.info.tier == "MANUAL" or fname in prev_ovr:
                overrides[fname] = col
        elif row.info.selected_col is not None or row.info.tier in ("MANUAL", "PROFILE") or prev_ovr.get(fname, 1) <= 0:
            overrides[fname] = 0
    return overrides


def validate_mapping_selection(inspection: MappingInspection | None, rows: Sequence[FieldRowWidgets]) -> str:
    """Trả chuỗi thông báo lỗi nếu ghép cột chưa hợp lệ, hoặc ``""`` khi hợp lệ."""
    col_map = extract_column_map(rows)
    kind = inspection.kind if inspection else KIND_SOURCE
    if kind == KIND_BANK and inspection is not None:
        cols_by_idx = {c.col_index: c for c in inspection.columns}
        for fname, col in col_map.items():
            if fname == "employee_id":
                return t("mapping.err.bank_forbidden_col", header=t("mapping.field.employee_id"))
            choice = cols_by_idx.get(col)
            if choice is not None and choice.forbidden_on_bank:
                return t("mapping.err.bank_forbidden_col", header=choice.header_text or choice.col_letter)
    seen: dict[int, list[str]] = {}
    for fname, col in col_map.items():
        seen.setdefault(col, []).append(fname)
    dups = [
        ", ".join(t(f"mapping.field.{f}") for f in fnames)
        for fnames in seen.values()
        if len(fnames) > 1 and not (kind == KIND_SOURCE and set(fnames) <= SOURCE_SHARED_IDENTITY_FIELDS)
    ]
    if dups:
        return t("mapping.err.duplicate_col", fields=" / ".join(dups))
    missing: list[str] = []
    if kind == KIND_SOURCE and not (SOURCE_SHARED_IDENTITY_FIELDS & col_map.keys()):
        missing.append(t("mapping.field.identity_either"))
    missing.extend(t(f"mapping.field.{r.info.field}") for r in rows if r.info.required and r.info.field not in col_map)
    if missing:
        return t("mapping.err.missing_required", fields=", ".join(missing))
    return ""


def populate_mapping_grid(
    grid: QGridLayout,
    host: QWidget,
    inspection: MappingInspection,
    make_label: Callable[[QWidget], QLabel],
    on_changed: Callable[[int], None],
) -> list[FieldRowWidgets]:
    """Dựng toàn bộ bảng dòng ánh xạ (tiêu đề + từng trường + 3 dòng mẫu inline)."""
    for col_idx, key in enumerate(("mapping.hdr.field", "mapping.hdr.column",
                                   "mapping.hdr.confidence", "mapping.hdr.samples")):
        hdr = QLabel(t(key), host)
        hdr.setProperty("role", "section")
        grid.addWidget(hdr, 0, col_idx)

    cols_by_idx = {c.col_index: c for c in inspection.columns}
    rows: list[FieldRowWidgets] = []
    for row_idx, info in enumerate(inspection.fields, start=1):
        label = make_label(host)
        if inspection.kind == KIND_SOURCE and info.field in SOURCE_SHARED_IDENTITY_FIELDS:
            tag = t("mapping.identity_tag")
        else:
            tag = t("mapping.required_tag") if info.required else t("mapping.optional_tag")
        label.setText(t("mapping.field_row_label", name=t(f"mapping.field.{info.field}"), tag=tag))

        combo = guard_wheel(QComboBox(host))
        combo.setMinimumWidth(230)
        combo.addItem(t("mapping.unmapped"), None)
        for col in inspection.columns:
            combo.addItem(col_choice_label(col), col.col_index)
        if info.selected_col is not None and (found := combo.findData(info.selected_col)) >= 0:
            combo.setCurrentIndex(found)
        combo.currentIndexChanged.connect(lambda _i, r=row_idx - 1: on_changed(r))

        conf_wrap = QWidget(host)
        conf_row = QHBoxLayout(conf_wrap)
        conf_row.setContentsMargins(0, 0, 0, 0)
        conf_row.setSpacing(6)
        dot = QFrame(conf_wrap)
        dot.setObjectName("KpiDot")
        dot.setFixedSize(DOT_SIZE, DOT_SIZE)
        t_lbl = QLabel(conf_wrap)
        conf_row.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
        conf_row.addWidget(t_lbl, 1)

        sample = QLabel(host)
        sample.setObjectName("InlineSample")
        sample.setFont(tabular_font(host.font()))
        sample.setWordWrap(True)
        sample.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        grid.addWidget(label, row_idx, 0)
        grid.addWidget(combo, row_idx, 1)
        grid.addWidget(conf_wrap, row_idx, 2)
        grid.addWidget(sample, row_idx, 3)

        item = FieldRowWidgets(info, label, combo, dot, t_lbl, sample)
        rows.append(item)
        update_row_visual(item, cols_by_idx, manual=False)
    grid.setRowStretch(len(inspection.fields) + 1, 1)
    return rows
