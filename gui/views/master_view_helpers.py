"""Hàm phụ trợ dựng bảng, thẻ KPI, lịch sử thay đổi và xem trước đồng bộ cho Tab 3 (Nhân sự gốc)."""

from __future__ import annotations

from typing import Any, Sequence

from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QMessageBox, QPushButton, QWidget

from gui.i18n import t, t_button
from gui.widgets.accounting_table import KIND_CENTER, KIND_STATUS, KIND_TEXT, ColumnSpec
from gui.widgets.kpi_strip import KpiSpec, KpiStrip
from workflows.master_workflow import (
    DirectorySummary,
    FieldChange,
    HistoryRecord,
    MasterImportPreview,
    display_employee_name,
)

DIRECTORY_KPI_SPECS: tuple[KpiSpec, ...] = (
    KpiSpec("total", "directory.kpi.total"),
    KpiSpec("active", "directory.kpi.active", show_dot=True),
    KpiSpec("hidden", "directory.kpi.hidden", show_dot=True),
    KpiSpec("missing", "directory.kpi.missing_account", show_dot=True),
)

SYNC_KPI_SPECS: tuple[KpiSpec, ...] = (
    KpiSpec("new", "directory.sync.kpi_new", show_dot=True),
    KpiSpec("changed", "directory.sync.kpi_changed", show_dot=True),
    KpiSpec("unchanged", "directory.sync.kpi_unchanged"),
    KpiSpec("blocked", "directory.sync.kpi_blocked", show_dot=True),
)

STATUS_FILTERS: tuple[tuple[str, str], ...] = (
    ("ALL", "directory.filter.all"),
    ("ACTIVE", "directory.filter.active"),
    ("HIDDEN", "directory.filter.hidden"),
)

DIRECTORY_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("stt", "directory.col.stt", KIND_CENTER, min_width=54, max_width=70),
    ColumnSpec("employee_id", "directory.col.employee_id", KIND_TEXT, min_width=96, max_width=140),
    ColumnSpec("full_name", "directory.col.full_name", KIND_TEXT, min_width=175, max_width=260),
    ColumnSpec("transfer_name", "directory.col.transfer_name", KIND_TEXT, min_width=165, max_width=240),
    ColumnSpec("bank_account", "directory.col.bank_account", KIND_TEXT, min_width=130, max_width=190),
    ColumnSpec("bank_type", "directory.col.bank_type", KIND_TEXT, min_width=118, max_width=180),
    ColumnSpec("bank_code", "directory.col.bank_code", KIND_TEXT, min_width=95, max_width=155),
    ColumnSpec("department", "directory.col.department", KIND_TEXT, min_width=110, max_width=200),
    ColumnSpec("status", "directory.col.status", KIND_STATUS, min_width=124, max_width=180),
)

HISTORY_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("stt", "directory.col.stt", KIND_CENTER, min_width=54, max_width=70),
    ColumnSpec("timestamp", "directory.history.col.time", KIND_TEXT, min_width=142, max_width=175),
    ColumnSpec("action", "directory.history.col.action", KIND_STATUS, min_width=128, max_width=195),
    ColumnSpec("employee", "directory.history.col.employee", KIND_TEXT, min_width=170, max_width=260),
    ColumnSpec("detail", "directory.history.col.detail", KIND_TEXT, min_width=260, max_width=480),
    ColumnSpec("reason", "directory.history.col.reason", KIND_TEXT, min_width=170, max_width=280),
)

SYNC_CHANGE_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("stt", "directory.col.stt", KIND_CENTER, min_width=54, max_width=70),
    ColumnSpec("change", "directory.sync.col_change", KIND_STATUS, min_width=108, max_width=140),
    ColumnSpec("employee_id", "directory.col.employee_id", KIND_TEXT, min_width=96, max_width=140),
    ColumnSpec("full_name", "directory.col.full_name", KIND_TEXT, min_width=170, max_width=250),
    ColumnSpec("bank_account", "directory.col.bank_account", KIND_TEXT, min_width=125, max_width=185),
    ColumnSpec("bank_type", "directory.col.bank_type", KIND_TEXT, min_width=128, max_width=180),
    ColumnSpec("bank_code", "directory.col.bank_code", KIND_TEXT, min_width=92, max_width=155),
)

SYNC_ISSUE_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("stt", "directory.col.stt", KIND_CENTER, min_width=54, max_width=70),
    ColumnSpec("severity", "directory.sync.col_severity", KIND_STATUS, min_width=105, max_width=140),
    ColumnSpec("row_ref", "directory.sync.col_ref", KIND_TEXT, min_width=110, max_width=180),
    ColumnSpec("target", "directory.sync.col_target", KIND_TEXT, min_width=115, max_width=185),
    ColumnSpec("message", "directory.sync.col_message", KIND_TEXT, min_width=260, max_width=520),
)

_ACTION_TONES: dict[str, str] = {
    "INSERT": "success",
    "UPDATE": "accent",
    "SET_ACTIVE": "warning",
    "BACKUP": "neutral",
}

_KNOWN_ISSUES = frozenset({
    "DUPLICATE_EMPLOYEE_ID",
    "DUPLICATE_BANK_ACCOUNT",
    "BANK_TYPE_CONFLICT",
    "INVALID_VALUE",
    "MISSING_NAME",
    "MISSING_ACCOUNT",
    "NAME_ENCODING_AMBIGUOUS",
    "VNI_UNICODE_MISMATCH",
    "AMBIGUOUS_COLUMN",
    "BANK_ACCOUNT_NOT_IN_MASTER",
    "NAME_MISMATCH",
})


def bank_type_label(bank_type: Any) -> str:
    if bank_type is None:
        return t("directory.bank_type.none")
    code = getattr(bank_type, "value", str(bank_type))
    if code in ("ACB", "THONG_THUONG"):
        return t(f"directory.bank_type.{code}")
    return t("directory.bank_type.none")


def update_directory_kpi(kpi: KpiStrip, summary: DirectorySummary) -> None:
    kpi.set_value("total", str(summary.total))
    kpi.set_value("active", str(summary.active), tone="success" if summary.active else "neutral")
    kpi.set_value("hidden", str(summary.hidden), tone="neutral")
    kpi.set_value(
        "missing",
        str(summary.missing_account),
        tone="warning" if summary.missing_account else "success",
    )


def build_directory_rows(employees: Sequence[Any], vni_preview: bool) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, emp in enumerate(employees, start=1):
        active = bool(emp.is_active)
        rows.append({
            "stt": idx,
            "employee_id": emp.employee_id,
            "full_name": display_employee_name(emp, vni_preview),
            "transfer_name": emp.transfer_name_ascii,
            "bank_account": emp.bank_account,
            "bank_type": bank_type_label(emp.target_bank_type),
            "bank_code": emp.bank_code,
            "department": emp.department,
            "status": t("directory.status.active" if active else "directory.status.hidden"),
            "status_tone": "success" if active else "neutral",
        })
    return rows


def _format_field_value(field: str, raw: str) -> str:
    if not raw:
        return t("directory.history.empty_val")
    if field == "is_active":
        return t("directory.status.active" if raw == "ACTIVE" else "directory.status.hidden")
    if field == "target_bank_type":
        return bank_type_label(raw)
    return raw


def _format_change_list(action: str, changes: Sequence[FieldChange], backup_rows: int | None) -> str:
    if action == "BACKUP":
        return t("directory.history.backup_detail", rows=backup_rows or 0)
    parts: list[str] = []
    for ch in changes:
        field_label = t(f"directory.field.{ch.field}")
        new_text = _format_field_value(ch.field, ch.new_value)
        if action == "INSERT":
            parts.append(t("directory.history.insert_pair", field=field_label, new=new_text))
        else:
            old_text = _format_field_value(ch.field, ch.old_value)
            parts.append(t("directory.history.change_pair", field=field_label, old=old_text, new=new_text))
    return "; ".join(parts)


def build_history_rows(records: Sequence[HistoryRecord], query: str = "") -> list[dict[str, Any]]:
    needle = query.strip().lower()
    rows: list[dict[str, Any]] = []
    for rec in records:
        action_key = f"directory.history.action.{rec.action}"
        action_text = t(action_key)
        emp_text = (
            f"{rec.employee_id} — {rec.employee_name}"
            if rec.employee_id and rec.employee_name
            else (rec.employee_id or t("directory.history.system_row"))
        )
        detail = _format_change_list(rec.action, rec.changes, rec.backup_rows)
        if rec.reason_key:
            reason = t(rec.reason_key)
            if rec.reason_text:
                reason = f"{reason} ({rec.reason_text})"
        else:
            reason = rec.reason_text
        if needle and needle not in f"{emp_text} {detail} {reason} {action_text}".lower():
            continue
        rows.append({
            "stt": len(rows) + 1,
            "timestamp": rec.timestamp,
            "action": action_text,
            "action_tone": _ACTION_TONES.get(rec.action, "neutral"),
            "employee": emp_text,
            "detail": detail,
            "reason": reason,
            "_tooltip": detail,
        })
    return rows


def build_sync_change_rows(preview: MasterImportPreview, vni_preview: bool) -> list[dict[str, Any]]:
    new_set = set(preview.new_ids)
    rows: list[dict[str, Any]] = []
    for idx, emp in enumerate(preview.to_write, start=1):
        is_new = emp.employee_id in new_set
        rows.append({
            "stt": idx,
            "change": t("directory.sync.change_new" if is_new else "directory.sync.change_updated"),
            "change_tone": "success" if is_new else "accent",
            "employee_id": emp.employee_id,
            "full_name": display_employee_name(emp, vni_preview),
            "bank_account": emp.bank_account,
            "bank_type": bank_type_label(emp.target_bank_type),
            "bank_code": emp.bank_code,
        })
    return rows


def _sanitize_detail(detail: str) -> str:
    return detail.replace("≠", "/").replace("<=", "").replace(">=", "").replace("≤", "").replace("≥", "").strip()


def build_sync_issue_rows(preview: MasterImportPreview) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, issue in enumerate(preview.issues, start=1):
        is_blocked = issue.severity.value == "BLOCKER"
        msg_key = f"directory.sync.issue.{issue.code}" if issue.code in _KNOWN_ISSUES else "directory.sync.issue.generic"
        msg = t(msg_key)
        clean_detail = _sanitize_detail(issue.detail)
        if clean_detail:
            msg = f"{msg} ({clean_detail})"
        target = issue.employee_id or issue.bank_account
        ref_clean = t("directory.tab.list") if issue.row_ref.upper() == "MASTER" else issue.row_ref
        rows.append({
            "stt": idx,
            "severity": t("directory.sync.sev_blocked" if is_blocked else "directory.sync.sev_warning"),
            "severity_tone": "error" if is_blocked else "warning",
            "row_ref": ref_clean,
            "target": target,
            "message": msg,
            "_row_tone": "error" if is_blocked else "",
            "_tooltip": msg,
        })
    return rows


def update_sync_kpi(kpi: KpiStrip, preview: MasterImportPreview | None) -> int:
    """Cập nhật 4 thẻ KPI của hộp thoại đồng bộ và trả số mục bị Chặn."""
    if preview is None:
        for key in ("new", "changed", "unchanged", "blocked"):
            kpi.set_value(key, t("bank.kpi.empty"))
        return 0
    blocked = len(preview.blocking_issues())
    kpi.set_value("new", str(len(preview.new_ids)), tone="success" if preview.new_ids else "neutral")
    kpi.set_value("changed", str(len(preview.changed_ids)), tone="accent" if preview.changed_ids else "neutral")
    kpi.set_value("unchanged", str(len(preview.unchanged_ids)))
    kpi.set_value("blocked", str(blocked), tone="error" if blocked else "success")
    return blocked


def preview_has_zero_accounts(preview: MasterImportPreview) -> bool:
    """True nếu nguồn có nhân sự nhưng 0 người có Số tài khoản."""
    if preview.source_row_count > 0:
        return preview.source_account_count == 0
    return bool(preview.to_write) and all(not emp.bank_account for emp in preview.to_write)


def sync_banner_state(preview: MasterImportPreview) -> tuple[str, int | None]:
    """Trả ``(nội_dung_banner, tab_cần_chuyển_hoặc_None)`` cho kết quả xem trước đồng bộ."""
    blocked = len(preview.blocking_issues())
    if blocked > 0:
        return t("directory.sync.banner_blocked", count=blocked), 1
    if preview_has_zero_accounts(preview):
        count = preview.source_row_count or (len(preview.to_write) + len(preview.unchanged_ids))
        return t("directory.sync.banner_zero_accounts", count=count), 0 if preview.to_write else None
    if not preview.to_write:
        return t("directory.sync.banner_empty"), None
    return t("directory.sync.banner_ready", added=len(preview.new_ids), updated=len(preview.changed_ids)), 0


def confirm_directory_action(parent: QWidget, title: str, text: str, confirm_label: str) -> bool:
    """Hộp thoại xác nhận thao tác nhân sự với nút mặc định luôn là Hủy."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(title)
    box.setText(text)
    ok_btn: QPushButton = box.addButton(confirm_label, QMessageBox.ButtonRole.AcceptRole)
    cancel_btn = box.addButton(t_button("common.cancel"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel_btn)
    box.exec()
    return box.clickedButton() is ok_btn


def make_file_picker_row(
    parent: QWidget, browse_cb: Any, clear_cb: Any | None = None,
) -> tuple[QWidget, QLineEdit, QPushButton, QPushButton | None]:
    """Hàng chọn tệp đọc-chỉ + nút Chọn file + tùy chọn nút Xóa."""
    box = QWidget(parent)
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    edit = QLineEdit(box)
    edit.setReadOnly(True)
    browse = QPushButton(box)
    browse.setAutoDefault(False)
    browse.clicked.connect(browse_cb)
    row.addWidget(edit, 1)
    row.addWidget(browse)
    clear_btn: QPushButton | None = None
    if clear_cb is not None:
        clear_btn = QPushButton(box)
        clear_btn.setAutoDefault(False)
        clear_btn.clicked.connect(lambda: (edit.clear(), clear_cb()))
        row.addWidget(clear_btn)
    return box, edit, browse, clear_btn
