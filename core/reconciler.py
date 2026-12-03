"""Đối chiếu Nguồn (Lương / Tạm ứng) + Master SQLite + 1..n file NH đích → ``BankSession`` (X1–X10).

Luật khóa:
- Khóa nguồn = ``employee_id`` (chuỗi); dòng NH CHỈ được định vị bằng Số tài khoản (R3), không theo tên.
- Tạm ứng không có cột STK → tra STK / Mã NH / Tên chuyển khoản từ Master theo ``employee_id``.
- X5 (có trong file NH, không có trong nguồn mới): ``selected_action=None``, ``resolved=False``,
  đúng 4 phương án ``Bỏ qua | Giữ nguyên | Đặt 0 | Xóa giá trị`` — KHÔNG tự quyết, KHÔNG tự sửa.
- X8 (trùng / hỏng khóa) là BLOCKER — không phương án nào vượt qua được.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from core.bank_rules import (
    check_sync_texts,
    validate_beneficiary_name,
    validate_description,
)
from core.bank_session import (
    ACCOUNT_FROM_MASTER,
    ACCOUNT_FROM_SOURCE,
    BankSession,
    BankTarget,
    PayLine,
    TextSyncOptions,
    rebuild_plans,
)
from core.i18n_catalog import tr
from core.logger import get_logger
from core.master_store import MasterStore
from core.models import (
    X5_ALLOWED_ACTIONS,
    BankType,
    DisbursementMode,
    Employee,
    ExceptionCode,
    ExceptionItem,
    ExceptionSeverity,
    ReconciliationSession,
    ResolutionAction,
    SourceRecord,
    TargetBankRow,
)
from core.normalize import unicode_to_ascii_upper
from core.reconcile_helpers import (
    bank_ref as _bank_ref,
    collect_key_exceptions,
    collect_period_exceptions,
    detect_id_as_account as _detect_id_as_account,
    is_account_digits as _is_account_digits,
    period_label as _period_label,
    src_ref as _src_ref,
)
from core.record_extractor import ISSUE_INVALID_ACCOUNT, RowIssue, SourceTotalScan

_log = get_logger(__name__)

SKIP, CONFIRM, FIX = ResolutionAction.SKIP.value, ResolutionAction.CONFIRM.value, ResolutionAction.FIX.value
SEVERITY: dict[ExceptionCode, ExceptionSeverity] = {
    ExceptionCode.X1_NEW_EMPLOYEE: ExceptionSeverity.WARNING,
    ExceptionCode.X2_ACCOUNT_MISMATCH: ExceptionSeverity.ERROR,
    ExceptionCode.X3_MISSING_ACCOUNT: ExceptionSeverity.WARNING,
    ExceptionCode.X4_MISSING_IN_BANK_FILE: ExceptionSeverity.ERROR,
    ExceptionCode.X5_MISSING_IN_PAYROLL: ExceptionSeverity.WARNING,
    ExceptionCode.X6_NAME_MISMATCH: ExceptionSeverity.WARNING,
    ExceptionCode.X7_INVALID_AMOUNT: ExceptionSeverity.ERROR,
    ExceptionCode.X8_DUPLICATE_KEY: ExceptionSeverity.BLOCKER,
    ExceptionCode.X9_PERIOD_CONFLICT: ExceptionSeverity.WARNING,
    ExceptionCode.X10_BANK_RULE_VIOLATION: ExceptionSeverity.ERROR,
}


class ReconcileError(Exception):
    """Thiếu dữ liệu bắt buộc để đối chiếu (ví dụ Tạm ứng nhưng không có Master)."""


class _Exceptions:
    def __init__(self) -> None:
        self.items: list[ExceptionItem] = []
        self._counter: Counter[ExceptionCode] = Counter()

    def add(self, code: ExceptionCode, source_ref: str, params: dict[str, Any], actions: Sequence[str],
            employee_id: str = "", bank_account: str = "", display_name: str = "",
            message_key: str | None = None) -> ExceptionItem:
        self._counter[code] += 1
        item = ExceptionItem(
            exception_id=f"{code.value}-{self._counter[code]:04d}", code=code, severity=SEVERITY[code],
            source_ref=source_ref, employee_id=employee_id, bank_account=bank_account, display_name=display_name,
            message_key=message_key or f"exception.{code.value}", message_params=params,
            allowed_actions=[] if code is ExceptionCode.X8_DUPLICATE_KEY else list(actions),
        )
        self.items.append(item)
        return item


def _resolve_account(line: PayLine, emp: Employee | None, master_on: bool, id_is_account: bool,
                     label: str, issues_by_row: dict[int, RowIssue], exc: _Exceptions) -> None:
    rec = line.record
    ref, name = _src_ref(label, rec), rec.normalized_name_unicode
    base = {"employee_id": rec.employee_id, "name": name, "detail": ""}
    src_acc = rec.source_bank_account or (rec.employee_id if id_is_account and _is_account_digits(rec.employee_id) else "")
    if src_acc:
        line.account, line.account_origin = src_acc, ACCOUNT_FROM_SOURCE
    elif emp is not None and emp.bank_account:
        line.account, line.account_origin = emp.bank_account, ACCOUNT_FROM_MASTER
    line.transfer_name = rec.source_ascii_name or (emp.transfer_name_ascii if emp else "") \
        or unicode_to_ascii_upper(name)
    if master_on and emp is None:
        actions = [CONFIRM, SKIP] if line.account else [SKIP]
        line.exception_ids.append(exc.add(ExceptionCode.X1_NEW_EMPLOYEE, ref, base, actions, rec.employee_id,
                                          line.account, name).exception_id)
        if not line.account:
            return
    if emp is not None and not emp.is_active:
        actions = [CONFIRM, SKIP] if line.account else [SKIP]
        line.exception_ids.append(exc.add(
            ExceptionCode.X1_NEW_EMPLOYEE, ref, {"employee_id": rec.employee_id, "name": name},
            actions, rec.employee_id, line.account, name, message_key="exception.X1_inactive",
        ).exception_id)
    if emp is not None and emp.bank_account and line.account_origin == ACCOUNT_FROM_SOURCE \
            and emp.bank_account != line.account:
        line.exception_ids.append(exc.add(
            ExceptionCode.X2_ACCOUNT_MISMATCH, ref,
            {"source_account": line.account, "directory_account": emp.bank_account},
            [CONFIRM, SKIP], rec.employee_id, line.account, name).exception_id)
    if not line.account:
        issue = issues_by_row.get(rec.row_index)
        params = {**base, "detail": f" — {issue.detail}" if issue else ""}
        line.exception_ids.append(exc.add(ExceptionCode.X3_MISSING_ACCOUNT, ref, params, [SKIP], rec.employee_id,
                                          "", name).exception_id)


def _match_target(line: PayLine, index: dict[str, list[tuple[str, TargetBankRow]]], targets: dict[str, BankTarget],
                  options: TextSyncOptions, label: str, exc: _Exceptions) -> None:
    rec = line.record
    ref, name = _src_ref(label, rec), rec.normalized_name_unicode
    hits = index.get(line.account, [])
    if not hits:
        line.exception_ids.append(exc.add(ExceptionCode.X4_MISSING_IN_BANK_FILE, ref,
                                          {"account": line.account, "employee_id": rec.employee_id},
                                          [SKIP], rec.employee_id, line.account, name).exception_id)
        return
    if len(hits) > 1:
        return  # Đã có X8 BLOCKER cho STK trùng — không chọn dòng nào
    line.target_id, line.target_row = hits[0]
    row, target = line.target_row, targets[hits[0][0]]
    bank_ref = _bank_ref(target, row)
    bank_ascii = unicode_to_ascii_upper(row.beneficiary_name)
    if bank_ascii and line.transfer_name and bank_ascii != line.transfer_name:
        line.exception_ids.append(exc.add(ExceptionCode.X6_NAME_MISMATCH, bank_ref,
                                          {"source_name": line.transfer_name, "bank_name": row.beneficiary_name},
                                          [CONFIRM, SKIP], rec.employee_id, line.account, name).exception_id)
    if violations := validate_beneficiary_name(row.beneficiary_name):
        fixed = unicode_to_ascii_upper(row.beneficiary_name) or line.transfer_name
        item = exc.add(ExceptionCode.X10_BANK_RULE_VIOLATION, bank_ref,
                       {"field": "beneficiary_name", "violations": violations, "value": row.beneficiary_name},
                       [FIX, SKIP] if fixed else [SKIP], rec.employee_id, line.account, name)
        line.exception_ids.append(item.exception_id)
        line.name_fix_value, line.name_fix_exception_id = fixed or None, item.exception_id
    if not (options.update_description and target.layout.col("description")) and target.layout.col("description"):
        if violations := validate_description(row.current_description):
            line.exception_ids.append(exc.add(
                ExceptionCode.X10_BANK_RULE_VIOLATION, bank_ref,
                {"field": "description", "violations": violations, "value": row.current_description},
                [SKIP], rec.employee_id, line.account, name).exception_id)
    if target.bank_type is BankType.THONG_THUONG and not row.bank_code.isdigit():
        line.exception_ids.append(exc.add(
            ExceptionCode.X10_BANK_RULE_VIOLATION, bank_ref,
            {"field": "bank_code", "violations": ["BANK_CODE_MISSING"], "value": row.bank_code},
            [SKIP], rec.employee_id, line.account, name).exception_id)


def reconcile_disbursement(source_records: list[SourceRecord], master: MasterStore | None,
                           targets: Sequence[BankTarget], mode: DisbursementMode, period: tuple[int, int],
                           options: TextSyncOptions | None = None, source_issues: Sequence[RowIssue] = (),
                           source_label: str = "SOURCE", source_period: tuple[int, int] | None = None,
                           target_issues: Mapping[str, Sequence[RowIssue]] | None = None,
                           source_totals: SourceTotalScan | None = None) -> BankSession:
    """Phân tích (CHỈ ĐỌC) → phiên đối chiếu với đầy đủ ngoại lệ, chưa có lựa chọn nào được điền sẵn."""
    opts = options or TextSyncOptions()
    check_sync_texts(opts.update_title, opts.title_text, opts.update_description, opts.description_text)
    employees = {e.employee_id: e for e in master.list_employees(active_only=False)} if master else {}
    has_source_account = any(r.source_bank_account for r in source_records) or any(
        i.code == ISSUE_INVALID_ACCOUNT for i in source_issues
    )
    id_is_account = _detect_id_as_account(source_records, targets, employees)
    use_source_accounts = has_source_account or id_is_account
    if mode is DisbursementMode.SALARY_ADVANCE and not employees and not use_source_accounts:
        raise ReconcileError(tr("bank.err.advance_requires_directory"))
    master_on = bool(employees)
    if master is not None and not master_on:
        _log.warning("Master Dataset rỗng — bỏ qua kiểm tra X1/X2 (dùng STK trực tiếp từ nguồn)")
    target_map = {t.target_id: t for t in targets}
    exc = _Exceptions()
    master_dups = {acc for kind, acc in master.find_duplicates() if kind == "bank_account"} if master_on and master else set()
    index = collect_key_exceptions(
        source_records, list(source_issues), target_map, master_dups, source_label, exc.add, has_source_account, target_issues,
    )
    issues_by_row = {i.row_index: i for i in source_issues if i.code == ISSUE_INVALID_ACCOUNT and i.employee_id}
    lines: list[PayLine] = []
    for record in source_records:
        line = PayLine(record)
        lines.append(line)
        emp = employees.get(record.employee_id)
        if record.amount is None:
            # A-04: X7 chỉ hiển thị STK tham khảo trên dòng nguồn, KHÔNG đưa vào present để dòng NH thành X5.
            src_acc = record.source_bank_account or (
                record.employee_id if id_is_account and _is_account_digits(record.employee_id) else ""
            )
            line.account = src_acc or (emp.bank_account if emp else "")
            err_label = tr(f"amount_err.{record.amount_error}") if record.amount_error else tr("amount_err.AMOUNT")
            raw_disp = tr("common.empty_value") if record.raw_amount in (None, "") else record.raw_amount
            line.exception_ids.append(exc.add(
                ExceptionCode.X7_INVALID_AMOUNT, _src_ref(source_label, record),
                {"raw_amount": raw_disp, "error": err_label}, [SKIP], record.employee_id,
                line.account, record.normalized_name_unicode).exception_id)
            continue
        _resolve_account(line, emp, master_on, id_is_account, source_label, issues_by_row, exc)
        if line.account:
            _match_target(line, index, target_map, opts, source_label, exc)
    present = {line.account for line in lines if line.account and line.record.amount is not None}
    x7_accounts = {line.account for line in lines if line.account and line.record.amount is None}
    x5_rows: dict[str, tuple[str, TargetBankRow]] = {}
    for target in targets:
        for row in target.rows:
            if row.bank_account in present:
                continue
            from_x7 = row.bank_account in x7_accounts
            cur_amt = tr("common.empty_value") if row.current_amount in (None, "") else row.current_amount
            params: dict[str, Any] = {
                "name": row.beneficiary_name, "account": row.bank_account, "target": target.target_id,
                "row": row.row_index, "current_amount": cur_amt,
            }
            if from_x7:
                params["reason"] = "X7"
            item = exc.add(
                ExceptionCode.X5_MISSING_IN_PAYROLL, _bank_ref(target, row), params,
                X5_ALLOWED_ACTIONS, bank_account=row.bank_account, display_name=row.beneficiary_name,
                message_key="exception.X5_from_X7" if from_x7 else None,
            )
            x5_rows[item.exception_id] = (target.target_id, row)
    collect_period_exceptions(period, source_period, source_label, target_map, opts, exc.add, CONFIRM)
    session = ReconciliationSession(
        mode, period[0], period[1], list(source_records), exc.items, {},
        Decimal(0), Decimal(0), Decimal(0),
        source_independent_total=source_totals.independent_total if source_totals else None,
        source_grand_total=source_totals.grand_total if source_totals else None,
        x7_numeric_total=source_totals.x7_numeric_total if source_totals else Decimal(0),
        excluded_source_rows=list(source_totals.excluded_rows) if source_totals else [],
    )
    bs = BankSession(session, lines, target_map, opts, x5_rows, source_label, source_period)
    rebuild_plans(bs)
    _log.info("Đối chiếu %s kỳ %s: %d dòng nguồn, %d file NH, %d ngoại lệ %s", mode.value, _period_label(period),
              len(source_records), len(target_map), len(exc.items),
              dict(Counter(item.code.value for item in exc.items)))
    return bs
