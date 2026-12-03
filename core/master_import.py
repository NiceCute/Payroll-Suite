"""Phân tích dữ liệu nguồn để nạp Master Dataset (CHỈ đọc lưới, không ghi DB).

Nguồn hỗ trợ:
1. Sheet ``DANH SÁCH CÔNG NHÂN VIÊN`` (Số thẻ, Tên VNI, Tên Unicode, Tên chuyển khoản, STK, NH, CN).
2. Bảng lương HLCK (Số thẻ, Họ tên + 2 cột KHÔNG tiêu đề: Tên không dấu & STK — dò heuristic).
3. File NH đích (ACB / Thông thường) → định tuyến ``target_bank_type`` + ``bank_code`` theo STK.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from core.account_heuristics import (
    headerless_column_scores,
    looks_like_account,
    looks_like_ascii_name,
)
from core.header_matching import (
    BANK_TARGET_RULES,
    EMPLOYEE_LIST_RULES,
    PAYROLL_RULES,
    find_header_row,
)
from core.models import BankType, Employee, ExceptionSeverity, SheetGrid
from core.normalize import (
    NormalizationError,
    clean_text,
    is_encoding_ambiguous,
    is_section_or_total_label,
    normalize_bank_account,
    normalize_bank_code_or_account,
    normalize_employee_id,
    to_unicode_name,
    unicode_to_ascii_upper,
)

ISSUE_DUPLICATE_EMPLOYEE_ID = "DUPLICATE_EMPLOYEE_ID"  # X8 — BLOCKER
ISSUE_DUPLICATE_BANK_ACCOUNT = "DUPLICATE_BANK_ACCOUNT"  # X8 — BLOCKER
ISSUE_BANK_TYPE_CONFLICT = "BANK_TYPE_CONFLICT"  # 1 STK nằm ở cả file ACB lẫn Thông thường — BLOCKER
ISSUE_INVALID_VALUE = "INVALID_VALUE"
ISSUE_MISSING_NAME = "MISSING_NAME"
ISSUE_MISSING_ACCOUNT = "MISSING_ACCOUNT"  # X3 (nhận tiền mặt)
ISSUE_NAME_ENCODING_AMBIGUOUS = "NAME_ENCODING_AMBIGUOUS"
ISSUE_VNI_UNICODE_MISMATCH = "VNI_UNICODE_MISMATCH"
ISSUE_AMBIGUOUS_COLUMN = "AMBIGUOUS_COLUMN"
ISSUE_AMBIGUOUS_NAME_FOR_BANK_ACCOUNT = "AMBIGUOUS_NAME_FOR_BANK_ACCOUNT"
ISSUE_ACCOUNT_NOT_IN_MASTER = "BANK_ACCOUNT_NOT_IN_MASTER"
ISSUE_NAME_MISMATCH = "NAME_MISMATCH"  # X6

_ID_TOKEN = re.compile(r"^[0-9A-Za-z][0-9A-Za-z/\-._]*$")
_INDEX_TEXT = re.compile(r"^\(?(\d{1,3})\)?$")
_MAX_COLUMN_INDEX = 200


class MasterImportError(Exception):
    """Không nhận diện được cấu trúc nguồn (thiếu dòng tiêu đề / cột bắt buộc)."""


@dataclass(slots=True)
class ImportIssue:
    code: str
    severity: ExceptionSeverity
    row_ref: str
    employee_id: str = ""
    bank_account: str = ""
    detail: str = ""


@dataclass(slots=True)
class ParsedEmployee:
    row_index: int
    employee: Employee


@dataclass(slots=True)
class EmployeeParseResult:
    sheet_name: str
    header_row: int
    column_map: dict[str, int]
    rows: list[ParsedEmployee] = field(default_factory=list)
    issues: list[ImportIssue] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class BankRoutingRow:
    bank_type: BankType
    sheet_name: str
    row_index: int
    bank_account: str
    bank_code: str
    beneficiary_name: str


def is_valid_employee_id(employee_id: str) -> bool:
    """R1: Số thẻ khác rỗng, có chữ số, là 1 "token" (không khoảng trắng / dấu ``:``), không phải dòng Tổ.

    Loại được dòng nhóm dạng ``"BTO2B : TỔ T.KÊ"``, ``"H1TCN7 : TỔ 8"`` (có chữ số nhưng không phải mã NV).
    """
    return (bool(employee_id) and any(ch.isdigit() for ch in employee_id)
            and bool(_ID_TOKEN.match(employee_id)) and not is_section_or_total_label(employee_id))


def _ref(grid: SheetGrid, row: int) -> str:
    return f"{grid.sheet_name}!R{row}"


def _text(grid: SheetGrid, row: int, col: int | None) -> str:
    return clean_text(grid.value(row, col)) if col else ""


def _identifier(grid: SheetGrid, row: int, col: int | None, normalizer: Callable[[Any], str],
                issues: list[ImportIssue], label: str) -> str | None:
    if not col:
        return ""
    try:
        return normalizer(grid.value(row, col))
    except NormalizationError as exc:
        issues.append(ImportIssue(ISSUE_INVALID_VALUE, ExceptionSeverity.ERROR, _ref(grid, row), detail=f"{label}: {exc}"))
        return None


def _is_zero_account_placeholder(raw: Any) -> bool:
    if isinstance(raw, bool):
        return False
    if isinstance(raw, (int, float, Decimal)):
        return raw == 0
    return isinstance(raw, str) and clean_text(raw) in {"0", "0.0"}


def _master_account(grid: SheetGrid, row: int, col: int | None, issues: list[ImportIssue]) -> str | None:
    if not col:
        return ""
    raw = grid.value(row, col)
    if _is_zero_account_placeholder(raw):
        return ""
    return _identifier(grid, row, col, normalize_bank_account, issues, "STK")


def _employee_rows(grid: SheetGrid, header_row: int, id_col: int, issues: list[ImportIssue]) -> list[tuple[int, str]]:
    rows: list[tuple[int, str]] = []
    for row in range(header_row + 1, grid.n_rows + 1):
        if is_column_index_row(grid, row):
            continue
        employee_id = _identifier(grid, row, id_col, normalize_employee_id, issues, "employee_id")
        if employee_id and is_valid_employee_id(employee_id):
            rows.append((row, employee_id))
    return rows


def _index_token(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and float(value).is_integer():
        return int(value)
    match = _INDEX_TEXT.match(clean_text(value)) if isinstance(value, str) else None
    return int(match.group(1)) if match else None


def is_column_index_row(grid: SheetGrid, row: int) -> bool:
    """Dòng đánh số cột dưới tiêu đề (``1, 2, 3...`` hoặc ``(1), (2)...``) — không phải nhân viên."""
    numbers: list[int] = []
    for col in range(1, grid.n_cols + 1):
        value = grid.value(row, col)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        token = _index_token(value)
        if token is None or not 0 < token <= _MAX_COLUMN_INDEX:
            return False
        numbers.append(token)
    return len(numbers) >= 3 and all(right > left for left, right in zip(numbers, numbers[1:]))


def duplicate_issues(rows: list[ParsedEmployee]) -> list[ImportIssue]:
    """X8: trùng Số thẻ hoặc trùng Số TK trong cùng nguồn — CHẶN CỨNG, không tự chọn dòng nào."""
    id_counts = Counter(item.employee.employee_id for item in rows)
    account_counts = Counter(item.employee.bank_account for item in rows if item.employee.bank_account)
    issues: list[ImportIssue] = []
    for item in rows:
        emp, ref = item.employee, f"R{item.row_index}"
        if id_counts[emp.employee_id] > 1:
            issues.append(ImportIssue(ISSUE_DUPLICATE_EMPLOYEE_ID, ExceptionSeverity.BLOCKER, ref, emp.employee_id,
                                      emp.bank_account))
        if emp.bank_account and account_counts[emp.bank_account] > 1:
            issues.append(ImportIssue(ISSUE_DUPLICATE_BANK_ACCOUNT, ExceptionSeverity.BLOCKER, ref, emp.employee_id,
                                      emp.bank_account))
    return issues


def _common_row_checks(grid: SheetGrid, row: int, emp: Employee, issues: list[ImportIssue]) -> None:
    if not emp.full_name_unicode and not emp.transfer_name_ascii:
        issues.append(ImportIssue(ISSUE_MISSING_NAME, ExceptionSeverity.WARNING, _ref(grid, row), emp.employee_id))
    if not emp.bank_account:
        issues.append(ImportIssue(ISSUE_MISSING_ACCOUNT, ExceptionSeverity.WARNING, _ref(grid, row), emp.employee_id))


# ----------------------------------------------------------------------------- DS CNV
def parse_employee_list(grid: SheetGrid) -> EmployeeParseResult:
    found = find_header_row(grid, EMPLOYEE_LIST_RULES, frozenset({"employee_id"}))
    if found is None:
        raise MasterImportError(f"Sheet '{grid.sheet_name}': không tìm thấy dòng tiêu đề có cột 'Số thẻ'")
    header_row, cmap = found[0], dict(found[1])
    if not {"full_name_vni", "full_name_unicode", "transfer_name_ascii"} & cmap.keys():
        raise MasterImportError(f"Sheet '{grid.sheet_name}': không tìm thấy cột Họ tên")
    result = EmployeeParseResult(grid.sheet_name, header_row, cmap)
    id_rows = _employee_rows(grid, header_row, cmap["employee_id"], result.issues)
    if "bank_account" not in cmap:
        _fill_headerless_identities(grid, header_row, [r for r, _ in id_rows], cmap, result.issues)
    for row, employee_id in id_rows:
        account = _master_account(grid, row, cmap.get("bank_account"), result.issues)
        code = _identifier(grid, row, cmap.get("bank_code"), normalize_bank_code_or_account, result.issues, "Mã NH")
        if account is None or code is None:
            continue
        vni_raw = _text(grid, row, cmap.get("full_name_vni"))
        unicode_raw = _text(grid, row, cmap.get("full_name_unicode"))
        name = to_unicode_name(unicode_raw) if unicode_raw else to_unicode_name(vni_raw, prefer_vni=True)
        if vni_raw and unicode_raw:
            from_vni = unicode_to_ascii_upper(to_unicode_name(vni_raw, prefer_vni=True))
            if from_vni != unicode_to_ascii_upper(name):
                result.issues.append(ImportIssue(ISSUE_VNI_UNICODE_MISMATCH, ExceptionSeverity.WARNING,
                                                 _ref(grid, row), employee_id, detail=f"{vni_raw} / {name}"))
        emp = Employee(
            employee_id=employee_id,
            full_name_unicode=name,
            full_name_vni=vni_raw,
            transfer_name_ascii=unicode_to_ascii_upper(_text(grid, row, cmap.get("transfer_name_ascii")))
            or unicode_to_ascii_upper(name),
            bank_account=account,
            bank_code=code,
            bank_name=_text(grid, row, cmap.get("bank_name")),
            branch_name=_text(grid, row, cmap.get("branch_name")),
            department=_text(grid, row, cmap.get("department")),
        )
        _common_row_checks(grid, row, emp, result.issues)
        result.rows.append(ParsedEmployee(row, emp))
    result.issues.extend(duplicate_issues(result.rows))
    return result


# ----------------------------------------------------------------------------- Bảng lương
_looks_like_account = looks_like_account
_looks_like_ascii_name = looks_like_ascii_name


def _detect_headerless_column(grid: SheetGrid, header_row: int, data_rows: list[int], used: set[int],
                              predicate: Callable[[Any], bool]) -> tuple[int | None, list[int]]:
    """Cột không tiêu đề có tỷ lệ ô khớp mẫu ≥ 60%. Trả ``(cột, [])`` hoặc ``(None, ứng_viên_mơ_hồ)``."""
    scores = headerless_column_scores(grid, header_row, data_rows, used, predicate)
    if len(scores) == 1:
        return scores[0][1], []
    return None, [col for _, col in scores]


def _fill_headerless_identities(grid: SheetGrid, header_row: int, data_rows: list[int],
                                cmap: dict[str, int], issues: list[ImportIssue]) -> None:
    for field_name, predicate in (("bank_account", _looks_like_account), ("transfer_name_ascii", _looks_like_ascii_name)):
        if field_name in cmap:
            continue
        col, ambiguous = _detect_headerless_column(grid, header_row, data_rows, set(cmap.values()), predicate)
        if col is not None:
            cmap[field_name] = col
        elif ambiguous:
            issues.append(ImportIssue(ISSUE_AMBIGUOUS_COLUMN, ExceptionSeverity.ERROR, grid.sheet_name,
                                      detail=f"{field_name}: nhiều cột ứng viên {ambiguous}"))


def parse_payroll_identities(grid: SheetGrid, column_overrides: dict[str, int] | None = None) -> EmployeeParseResult:
    """Đọc định danh từ bảng lương HLCK; ``column_overrides`` cho phép người dùng chỉ định cột tay."""
    found = find_header_row(grid, PAYROLL_RULES, frozenset({"employee_id", "raw_name"}))
    if found is None:
        raise MasterImportError(f"Sheet '{grid.sheet_name}': không tìm thấy tiêu đề 'Số thẻ' + 'Họ và tên'")
    header_row, cmap = found[0], {**found[1], **(column_overrides or {})}
    result = EmployeeParseResult(grid.sheet_name, header_row, cmap)
    id_rows = _employee_rows(grid, header_row, cmap["employee_id"], result.issues)
    _fill_headerless_identities(grid, header_row, [row for row, _ in id_rows], cmap, result.issues)
    for row, employee_id in id_rows:
        account = _master_account(grid, row, cmap.get("bank_account"), result.issues)
        if account is None:
            continue
        raw_name = _text(grid, row, cmap.get("raw_name"))
        if is_encoding_ambiguous(raw_name):
            result.issues.append(ImportIssue(ISSUE_NAME_ENCODING_AMBIGUOUS, ExceptionSeverity.WARNING,
                                             _ref(grid, row), employee_id, detail=raw_name))
        name = to_unicode_name(raw_name)
        emp = Employee(
            employee_id=employee_id,
            full_name_unicode=name,
            full_name_vni=raw_name if raw_name != name else "",
            transfer_name_ascii=unicode_to_ascii_upper(_text(grid, row, cmap.get("transfer_name_ascii")))
            or unicode_to_ascii_upper(name),
            bank_account=account,
        )
        _common_row_checks(grid, row, emp, result.issues)
        result.rows.append(ParsedEmployee(row, emp))
    result.issues.extend(duplicate_issues(result.rows))
    return result


# ----------------------------------------------------------------------------- File NH
def parse_bank_routing(grid: SheetGrid, bank_type: BankType) -> tuple[list[BankRoutingRow], list[ImportIssue]]:
    """Đọc (STK, Mã NH, Tên thụ hưởng) từ file NH đích. Định vị CHỈ bằng Số tài khoản."""
    found = find_header_row(grid, BANK_TARGET_RULES, frozenset({"bank_account"}))
    if found is None:
        raise MasterImportError(f"Sheet '{grid.sheet_name}': không tìm thấy cột 'Số tài khoản'")
    header_row, cmap = found
    rows: list[BankRoutingRow] = []
    issues: list[ImportIssue] = []
    for row in range(header_row + 1, grid.n_rows + 1):
        account = _identifier(grid, row, cmap["bank_account"], normalize_bank_account, issues, "STK")
        if not account:
            continue
        if not account.isdigit():
            issues.append(ImportIssue(ISSUE_INVALID_VALUE, ExceptionSeverity.WARNING, _ref(grid, row),
                                      bank_account=account, detail="STK chứa ký tự không phải số"))
            continue
        code = _identifier(grid, row, cmap.get("bank_code"), normalize_bank_code_or_account, issues, "Mã NH")
        if code is None:
            continue
        rows.append(BankRoutingRow(bank_type, grid.sheet_name, row, account,
                                   "" if bank_type is BankType.ACB else code,
                                   _text(grid, row, cmap.get("beneficiary_name"))))
    counts = Counter(item.bank_account for item in rows)
    issues.extend(
        ImportIssue(ISSUE_DUPLICATE_BANK_ACCOUNT, ExceptionSeverity.BLOCKER, _ref(grid, item.row_index),
                    bank_account=item.bank_account, detail=bank_type.value)
        for item in rows if counts[item.bank_account] > 1
    )
    return rows, issues
