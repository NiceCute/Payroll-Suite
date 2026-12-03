"""Hàm phụ trợ dựng bảng Báo cáo đối chiếu, bảng Bản sao lưu và dải KPI cho Tab 4."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from gui.formatting import NumberStyle, format_number
from gui.i18n import t, t_button
from gui.widgets.accounting_table import KIND_CENTER, KIND_STATUS, KIND_TEXT, ColumnSpec
from gui.widgets.kpi_strip import KpiSpec, KpiStrip
from workflows.reports_backup_workflow import (
    CATEGORY_BANK,
    CATEGORY_DIRECTORY_DB,
    CATEGORY_OTHER,
    CATEGORY_TIMESHEET,
    BackupFileItem,
    CleanupPlan,
    ReportFileItem,
)

REPORTS_KPI_SPECS: tuple[KpiSpec, ...] = (
    KpiSpec("reports", "reports.kpi.reports"),
    KpiSpec("backups", "reports.kpi.backups"),
    KpiSpec("retention", "reports.kpi.retention"),
    KpiSpec("cleanable", "reports.kpi.cleanable", show_dot=True),
)

BACKUP_FILTERS: tuple[tuple[str, str], ...] = (
    ("ALL", "reports.filter.all"),
    (CATEGORY_DIRECTORY_DB, "reports.cat.directory_db"),
    (CATEGORY_BANK, "reports.cat.bank"),
    (CATEGORY_TIMESHEET, "reports.cat.timesheet"),
)

REPORT_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("stt", "reports.col.stt", KIND_CENTER, min_width=54, max_width=70),
    ColumnSpec("name", "reports.col.report_name", KIND_TEXT, min_width=240, max_width=420),
    ColumnSpec("folder", "reports.col.folder", KIND_TEXT, min_width=120, max_width=220),
    ColumnSpec("modified", "reports.col.modified", KIND_TEXT, min_width=148, max_width=180),
    ColumnSpec("size", "reports.col.size", KIND_TEXT, min_width=95, max_width=130, align="right"),
)

BACKUP_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("stt", "reports.col.stt", KIND_CENTER, min_width=54, max_width=70),
    ColumnSpec("source_name", "reports.col.source_file", KIND_TEXT, min_width=185, max_width=290),
    ColumnSpec("category", "reports.col.category", KIND_STATUS, min_width=125, max_width=200),
    ColumnSpec("backup_time", "reports.col.backup_time", KIND_TEXT, min_width=148, max_width=180),
    ColumnSpec("size", "reports.col.size", KIND_TEXT, min_width=95, max_width=130, align="right"),
    ColumnSpec("name", "reports.col.backup_name", KIND_TEXT, min_width=220, max_width=380),
)

_CATEGORY_TONES: dict[str, str] = {
    CATEGORY_DIRECTORY_DB: "accent",
    CATEGORY_BANK: "success",
    CATEGORY_TIMESHEET: "warning",
    CATEGORY_OTHER: "neutral",
}


def format_timestamp(dt: datetime) -> str:
    return dt.strftime("%d/%m/%Y %H:%M:%S")


def format_size(size_bytes: int, style: NumberStyle) -> str:
    size = max(0, int(size_bytes))
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        kb = (Decimal(size) / Decimal(1024)).quantize(Decimal("0.1"))
        return f"{format_number(kb, style, 1)} KB"
    mb = (Decimal(size) / Decimal(1024 * 1024)).quantize(Decimal("0.01"))
    return f"{format_number(mb, style, 2)} MB"


def display_backup_source(item: BackupFileItem) -> str:
    if item.category == CATEGORY_DIRECTORY_DB:
        return t("reports.source.directory_db")
    return item.source_name


def category_label(category: str) -> str:
    key = f"reports.cat.{category}"
    if category in (CATEGORY_DIRECTORY_DB, CATEGORY_BANK, CATEGORY_TIMESHEET, CATEGORY_OTHER):
        return t(key)
    return t("reports.cat.other")


def build_report_rows(reports: Sequence[ReportFileItem], style: NumberStyle) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, item in enumerate(reports, start=1):
        rows.append({
            "stt": idx,
            "name": item.name,
            "folder": item.relative_dir or t("reports.root_folder"),
            "modified": format_timestamp(item.modified_at),
            "size": format_size(item.size_bytes, style),
            "_tooltip": str(item.path),
        })
    return rows


def filter_backups(backups: Sequence[BackupFileItem], category_filter: str) -> list[BackupFileItem]:
    if category_filter == "ALL":
        return list(backups)
    return [item for item in backups if item.category == category_filter]


def build_backup_rows(backups: Sequence[BackupFileItem], style: NumberStyle) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, item in enumerate(backups, start=1):
        rows.append({
            "stt": idx,
            "source_name": display_backup_source(item),
            "category": category_label(item.category),
            "category_tone": _CATEGORY_TONES.get(item.category, "neutral"),
            "backup_time": format_timestamp(item.backup_time),
            "size": format_size(item.size_bytes, style),
            "name": item.name,
            "_tooltip": str(item.path),
        })
    return rows


def update_reports_kpi(
    kpi: KpiStrip,
    reports: Sequence[ReportFileItem],
    backups: Sequence[BackupFileItem],
    plan: CleanupPlan,
    style: NumberStyle,
) -> None:
    kpi.set_value("reports", str(len(reports)))
    total_backup_size = sum(item.size_bytes for item in backups)
    kpi.set_value("backups", str(len(backups)), format_size(total_backup_size, style) if backups else "")
    kpi.set_value(
        "retention",
        t("reports.kpi.retention_val", days=plan.effective_days),
        t("reports.kpi.retention_sub"),
    )
    clean_count = len(plan.deletable)
    if clean_count:
        kpi.set_value(
            "cleanable",
            t("reports.kpi.cleanable_val", count=clean_count),
            format_size(plan.total_bytes_to_free, style),
            tone="warning",
        )
    else:
        kpi.set_value("cleanable", t("reports.kpi.cleanable_zero"), tone="success")


def make_restore_confirm_box(
    parent: QWidget, item: BackupFileItem, destination: Path,
) -> tuple[QMessageBox, QPushButton]:
    """Hộp thoại xác nhận khôi phục bản sao lưu (nút mặc định bắt buộc là Hủy)."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(t("reports.restore.confirm_title"))
    dest_label = display_backup_source(item) if item.category == CATEGORY_DIRECTORY_DB else str(destination)
    box.setText(t(
        "reports.restore.confirm_text",
        backup=item.name,
        time=format_timestamp(item.backup_time),
        dest=dest_label,
    ))
    ok_btn: QPushButton = box.addButton(t_button("reports.restore.btn_confirm"), QMessageBox.ButtonRole.AcceptRole)
    cancel_btn = box.addButton(t_button("common.cancel"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel_btn)
    return box, ok_btn


def make_cleanup_confirm_box(
    parent: QWidget, plan: CleanupPlan, style: NumberStyle,
) -> tuple[QMessageBox, QPushButton]:
    """Hộp thoại xác nhận dọn bản sao lưu cũ (nút mặc định bắt buộc là Hủy)."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(t("reports.cleanup.confirm_title"))
    box.setText(t(
        "reports.cleanup.confirm_text",
        days=plan.effective_days,
        count=len(plan.deletable),
        size=format_size(plan.total_bytes_to_free, style),
        kept_latest=plan.kept_latest_guard_count,
    ))
    ok_btn: QPushButton = box.addButton(t_button("reports.cleanup.btn_confirm"), QMessageBox.ButtonRole.AcceptRole)
    cancel_btn = box.addButton(t_button("common.cancel"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel_btn)
    return box, ok_btn


def make_section_card(parent: QWidget) -> tuple[QFrame, QVBoxLayout, QHBoxLayout, QLabel]:
    """Khung thẻ khu vực chuẩn M5.1 (tiêu đề + thanh nút + vùng bảng)."""
    card = QFrame(parent)
    card.setObjectName("ConfigCard")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(8)
    header = QHBoxLayout()
    header.setSpacing(8)
    title = QLabel(card)
    title.setProperty("role", "section")
    header.addWidget(title)
    layout.addLayout(header)
    return card, layout, header, title


def make_backup_filter_bar(
    parent: QWidget, on_selected: Any,
) -> tuple[QWidget, QButtonGroup, dict[str, QToolButton]]:
    """Thanh lọc phân hệ bản sao lưu dùng chung kiểu ``#FilterBar``."""
    bar = QWidget(parent)
    bar.setObjectName("FilterBar")
    brow = QHBoxLayout(bar)
    brow.setContentsMargins(0, 0, 0, 0)
    brow.setSpacing(4)
    group = QButtonGroup(parent)
    buttons: dict[str, QToolButton] = {}
    for code, _key in BACKUP_FILTERS:
        btn = QToolButton(bar)
        btn.setCheckable(True)
        btn.setChecked(code == "ALL")
        btn.clicked.connect(lambda _c=False, c=code: on_selected(c))
        group.addButton(btn)
        buttons[code] = btn
        brow.addWidget(btn)
    return bar, group, buttons


def restore_file_filter(ext: str) -> str:
    """A-17: Bộ lọc hộp thoại lưu khớp đúng phần mở rộng của bản sao lưu (.xls hoặc .xlsx)."""
    low = ext.lower()
    if low == ".xls":
        return t("reports.restore.filter_xls")
    if low == ".xlsx":
        return t("reports.restore.filter_xlsx")
    return f"*{low}" if low else t("common.excel_filter")
