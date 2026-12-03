"""Tầng điều phối Danh sách nhân sự gốc & Lịch sử thay đổi cho Tab 3 (không phụ thuộc PySide6).

Bọc toàn bộ đọc/thêm/sửa/ẩn-hiện nhân sự, kiểm tra trùng khóa và đọc lịch sử thay đổi để ``gui/``
tuyệt đối không gọi trực tiếp ``core/master_store.py`` hay ``core/normalize.py``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from core.excel_reader import read_workbook_sheets
from core.master_store import (
    ACTION_BACKUP,
    ACTION_INSERT,
    ACTION_SET_ACTIVE,
    ACTION_UPDATE,
    AuditEntry,
    MasterStore,
)
from core.models import BankType, Employee
from core.normalize import (
    NormalizationError,
    clean_text,
    normalize_bank_account,
    normalize_bank_code_or_account,
    normalize_employee_id,
    to_unicode_name,
    unicode_to_ascii_upper,
)
from core.paths import BACKUP_DIR, MASTER_DB_PATH

_ID_TOKEN_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z/\-._]*$")
_ACCOUNT_TOKEN_RE = re.compile(r"^[0-9A-Za-z]+$")
TRACKED_FIELDS: tuple[str, ...] = (
    "full_name_unicode", "transfer_name_ascii", "bank_account", "bank_code",
    "target_bank_type", "bank_name", "branch_name", "department", "is_active",
)
SYSTEM_REASON_KEYS: dict[str, str] = {
    "import_master_from_excel": "directory.history.reason_sync_excel",
    "sync_bank_routing_from_templates": "directory.history.reason_sync_bank",
    "sync_from_excel": "directory.history.reason_sync_excel",
    "manual_add": "directory.history.reason_manual_add",
    "manual_edit": "directory.history.reason_manual_edit",
    "manual_hide": "directory.history.reason_manual_hide",
    "manual_show": "directory.history.reason_manual_show",
}


class DirectoryValidationError(ValueError):
    """Lỗi dữ liệu đầu vào khi thêm/sửa nhân sự (mang khóa i18n để hiển thị tự nhiên)."""

    def __init__(self, field: str, message_key: str, params: dict[str, Any] | None = None) -> None:
        super().__init__(message_key)
        self.field = field
        self.message_key = message_key
        self.params = dict(params or {})


@dataclass(frozen=True, slots=True)
class DirectorySummary:
    total: int
    active: int
    hidden: int
    missing_account: int


@dataclass(frozen=True, slots=True)
class EmployeeFormData:
    employee_id: str
    full_name_unicode: str
    transfer_name_ascii: str = ""
    bank_account: str = ""
    bank_code: str = ""
    bank_name: str = ""
    branch_name: str = ""
    target_bank_type: str = ""
    department: str = ""
    is_active: bool = True
    full_name_vni: str = ""


@dataclass(frozen=True, slots=True)
class FieldChange:
    field: str
    old_value: str
    new_value: str


@dataclass(frozen=True, slots=True)
class HistoryRecord:
    entry_id: int
    timestamp: str
    action: str
    employee_id: str
    employee_name: str
    changes: tuple[FieldChange, ...]
    reason_key: str
    reason_text: str
    backup_rows: int | None = None


def display_employee_name(emp: Employee, vni_preview: bool = True) -> str:
    """Tên hiển thị trên bảng nhân sự theo tùy chọn ``vni_preview``."""
    if vni_preview:
        if emp.full_name_unicode:
            return emp.full_name_unicode
        return to_unicode_name(emp.full_name_vni, prefer_vni=True) if emp.full_name_vni else ""
    return emp.full_name_vni or emp.full_name_unicode


def suggest_transfer_name(full_name: str) -> str:
    return unicode_to_ascii_upper(full_name)


def list_directory_employees(
    db_path: Path = MASTER_DB_PATH,
    backup_dir: Path = BACKUP_DIR,
) -> tuple[list[Employee], DirectorySummary]:
    employees = MasterStore(db_path, backup_dir).list_employees(active_only=False)
    active = sum(1 for emp in employees if emp.is_active)
    missing = sum(1 for emp in employees if emp.is_active and not emp.bank_account.strip())
    return employees, DirectorySummary(len(employees), active, len(employees) - active, missing)


def filter_directory_employees(
    employees: list[Employee],
    query: str = "",
    status_filter: str = "ALL",
    vni_preview: bool = True,
) -> list[Employee]:
    needle = clean_text(query).lower()
    needle_ascii = unicode_to_ascii_upper(needle).lower() if needle else ""
    result: list[Employee] = []
    for emp in employees:
        if (status_filter == "ACTIVE" and not emp.is_active) or (status_filter == "HIDDEN" and emp.is_active):
            continue
        if needle:
            haystack = " ".join((
                emp.employee_id, display_employee_name(emp, vni_preview),
                emp.full_name_unicode, emp.transfer_name_ascii, emp.bank_account, emp.department,
            )).lower()
            if needle not in haystack and (not needle_ascii or needle_ascii not in unicode_to_ascii_upper(haystack).lower()):
                continue
        result.append(emp)
    return result


def _normalize_optional_token(raw: str, field: str, err_invalid: str, err_chars: str, *, is_account: bool = False) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        value = normalize_bank_account(text) if is_account else normalize_bank_code_or_account(text)
    except NormalizationError as exc:
        raise DirectoryValidationError(field, err_invalid) from exc
    if value and not _ACCOUNT_TOKEN_RE.match(value):
        raise DirectoryValidationError(field, err_chars)
    return value


def validate_employee_form(data: EmployeeFormData) -> Employee:
    """Chuẩn hóa & kiểm tra hợp lệ biểu mẫu nhân sự; lỗi trả về ``DirectoryValidationError``."""
    raw_id = str(data.employee_id or "").strip()
    if not raw_id:
        raise DirectoryValidationError("employee_id", "directory.err.empty_id")
    try:
        employee_id = normalize_employee_id(raw_id)
    except NormalizationError as exc:
        raise DirectoryValidationError("employee_id", "directory.err.invalid_id") from exc
    if not employee_id or not _ID_TOKEN_RE.match(employee_id):
        raise DirectoryValidationError("employee_id", "directory.err.invalid_id_chars")

    full_name = clean_text(data.full_name_unicode)
    if not full_name:
        raise DirectoryValidationError("full_name", "directory.err.empty_name")

    bank_account = _normalize_optional_token(
        data.bank_account, "bank_account", "directory.err.invalid_account", "directory.err.invalid_account_chars",
        is_account=True,
    )
    bank_code = _normalize_optional_token(
        data.bank_code, "bank_code", "directory.err.invalid_bank_code", "directory.err.invalid_bank_code",
    )
    bank_type: BankType | None = None
    if data.target_bank_type:
        try:
            bank_type = BankType(data.target_bank_type)
        except ValueError as exc:
            raise DirectoryValidationError("target_bank_type", "directory.err.invalid_bank_type") from exc

    return Employee(
        employee_id=employee_id,
        full_name_unicode=full_name,
        full_name_vni=clean_text(data.full_name_vni),
        transfer_name_ascii=unicode_to_ascii_upper(data.transfer_name_ascii) or unicode_to_ascii_upper(full_name),
        bank_account=bank_account,
        bank_code=bank_code,
        bank_name=clean_text(data.bank_name),
        branch_name=clean_text(data.branch_name),
        target_bank_type=bank_type,
        department=clean_text(data.department),
        is_active=bool(data.is_active),
    )


def save_directory_employee(
    data: EmployeeFormData,
    *,
    is_new: bool,
    reason: str = "",
    actor: str = "user",
    db_path: Path = MASTER_DB_PATH,
    backup_dir: Path = BACKUP_DIR,
) -> tuple[str, Employee]:
    """Thêm mới hoặc cập nhật 1 nhân sự, kiểm tra trùng Số thẻ / trùng Số TK trước khi lưu."""
    emp = validate_employee_form(data)
    store = MasterStore(db_path, backup_dir)
    existing = store.get_by_employee_id(emp.employee_id)
    if is_new and existing is not None:
        raise DirectoryValidationError("employee_id", "directory.err.duplicate_id", {"employee_id": emp.employee_id})
    if not is_new and existing is not None:
        emp = replace(emp, full_name_vni=emp.full_name_vni or existing.full_name_vni, is_active=existing.is_active)
    if emp.bank_account:
        for other in store.list_employees(active_only=False):
            if other.employee_id != emp.employee_id and other.bank_account == emp.bank_account:
                raise DirectoryValidationError(
                    "bank_account", "directory.err.duplicate_account",
                    {"bank_account": emp.bank_account, "other_id": other.employee_id},
                )
    effective_reason = clean_text(reason) or ("manual_add" if is_new else "manual_edit")
    return store.upsert_employee(emp, actor=actor, reason=effective_reason), emp


def set_directory_employee_active(
    employee_id: str,
    active: bool,
    *,
    reason: str = "",
    actor: str = "user",
    db_path: Path = MASTER_DB_PATH,
    backup_dir: Path = BACKUP_DIR,
) -> Path:
    effective_reason = clean_text(reason) or ("manual_show" if active else "manual_hide")
    return MasterStore(db_path, backup_dir).set_active(employee_id, active, actor=actor, reason=effective_reason)


def list_excel_sheet_names(path: Path) -> list[str]:
    metas = read_workbook_sheets(Path(path))
    eligible = [m.name for m in metas if not m.is_hidden and not m.is_instruction and not m.is_protected]
    return eligible or [m.name for m in metas if not m.is_hidden]


def _format_iso_ts(raw_ts: str) -> str:
    try:
        return datetime.fromisoformat(raw_ts).strftime("%d/%m/%Y %H:%M:%S")
    except ValueError:
        return raw_ts


def _string_val(value: Any) -> str:
    if value is None:
        return ""
    return ("ACTIVE" if value else "HIDDEN") if isinstance(value, bool) else str(value)


def _extract_changes(entry: AuditEntry) -> tuple[FieldChange, ...]:
    before, after = entry.before or {}, entry.after or {}
    if entry.action == ACTION_SET_ACTIVE:
        return (FieldChange("is_active", _string_val(before.get("is_active")), _string_val(after.get("is_active"))),)
    if entry.action == ACTION_INSERT:
        return tuple(
            FieldChange(key, "", _string_val(after.get(key)))
            for key in ("full_name_unicode", "bank_account", "target_bank_type")
            if _string_val(after.get(key))
        )
    if entry.action == ACTION_UPDATE:
        return tuple(
            FieldChange(key, _string_val(before.get(key)), _string_val(after.get(key)))
            for key in TRACKED_FIELDS
            if _string_val(before.get(key)) != _string_val(after.get(key))
        )
    return ()


def _parse_reason(raw_reason: str) -> tuple[str, str]:
    text = clean_text(raw_reason)
    if text in SYSTEM_REASON_KEYS:
        return SYSTEM_REASON_KEYS[text], ""
    if "[" in text and text.endswith("]"):
        prefix, _, bracket = text.partition("[")
        key = SYSTEM_REASON_KEYS.get(prefix.strip())
        if key:
            return key, bracket[:-1].strip()
    return "", text


def list_change_history(
    employee_id: str | None = None,
    limit: int = 500,
    db_path: Path = MASTER_DB_PATH,
    backup_dir: Path = BACKUP_DIR,
) -> list[HistoryRecord]:
    """Đọc lịch sử thay đổi mới nhất trước, chuẩn hóa sạch không lộ tên bảng/cột cơ sở dữ liệu."""
    store = MasterStore(db_path, backup_dir)
    name_by_id = {emp.employee_id: emp.full_name_unicode for emp in store.list_employees(active_only=False)}
    records: list[HistoryRecord] = []
    for entry in reversed(store.get_audit_log(employee_id=employee_id, limit=max(limit * 2, 1000))):
        emp_name = name_by_id.get(entry.employee_id, "")
        if not emp_name and isinstance(entry.after, dict):
            emp_name = str(entry.after.get("full_name_unicode") or "")
        reason_key, reason_text = _parse_reason(entry.reason)
        backup_rows = (
            int(entry.after["rows"])
            if entry.action == ACTION_BACKUP and isinstance(entry.after, dict) and "rows" in entry.after
            else None
        )
        if entry.action == ACTION_BACKUP:
            reason_key, reason_text = "directory.history.reason_auto_backup", ""
        records.append(HistoryRecord(
            entry.audit_id, _format_iso_ts(entry.ts), entry.action, entry.employee_id,
            emp_name, _extract_changes(entry), reason_key, reason_text, backup_rows,
        ))
        if len(records) >= limit:
            break
    return records
