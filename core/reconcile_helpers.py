"""Hàm phụ trợ đối chiếu khóa X8, kỳ lương X9 và tự nhận diện Mã NV kiêm Số tài khoản."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from core.bank_session import BankTarget, TextSyncOptions
from core.i18n_catalog import tr
from core.models import Employee, ExceptionCode, ExceptionItem, SourceRecord, TargetBankRow
from core.record_extractor import (
    ISSUE_INVALID_ACCOUNT,
    ISSUE_INVALID_EMPLOYEE_ID,
    RowIssue,
    detect_period_text,
)

AddExcFn = Callable[..., ExceptionItem]


def period_label(period: tuple[int, int] | None) -> str:
    return f"{period[0]:02d}/{period[1]}" if period else "?"


def src_ref(label: str, record: SourceRecord | RowIssue) -> str:
    return f"{label}!R{record.row_index}"


def bank_ref(target: BankTarget, row: TargetBankRow) -> str:
    return f"{target.target_id}:{target.sheet_name}!R{row.row_index}"


def is_account_digits(value: str) -> bool:
    return value.isdigit() and 6 <= len(value) <= 20


def detect_id_as_account(records: Sequence[SourceRecord], targets: Sequence[BankTarget],
                         employees: Mapping[str, Employee]) -> bool:
    """Tự nhận diện Mã NV kiêm Số tài khoản khi khớp mạnh với file NH đích và không xung đột Nhân sự gốc."""
    if any(r.source_bank_account for r in records):
        return False
    valid = [r for r in records if r.amount is not None]
    if not valid:
        return False
    if any((e := employees.get(r.employee_id)) is not None and e.bank_account and e.bank_account != r.employee_id
           for r in records):
        return False
    target_accounts = {row.bank_account for t in targets for row in t.rows if row.bank_account}
    if not target_accounts:
        return False
    matched = sum(1 for r in valid if is_account_digits(r.employee_id) and r.employee_id in target_accounts)
    threshold = 1 if len(valid) == 1 else max(2, math.ceil(0.5 * len(valid)))
    return matched >= threshold


def collect_key_exceptions(
    records: list[SourceRecord],
    issues: list[RowIssue],
    targets: dict[str, BankTarget],
    master_dups: set[str],
    label: str,
    add_exc: AddExcFn,
    use_source_accounts: bool,
    target_issues: Mapping[str, Sequence[RowIssue]] | None = None,
) -> dict[str, list[tuple[str, TargetBankRow]]]:
    """X8: mã/STK lỗi ở nguồn hoặc file NH, trùng Số thẻ / STK trong nguồn, file NH hoặc Nhân sự gốc."""
    for issue in issues:
        if issue.code == ISSUE_INVALID_EMPLOYEE_ID or (issue.code == ISSUE_INVALID_ACCOUNT and not issue.employee_id):
            ktype = "employee_id" if issue.code == ISSUE_INVALID_EMPLOYEE_ID else "bank_account"
            add_exc(ExceptionCode.X8_DUPLICATE_KEY, src_ref(label, issue),
                    {"key_type": ktype, "key": issue.detail, "refs": src_ref(label, issue)}, [],
                    display_name=issue.display_name)
    for tid, target in targets.items():
        provided = list(target_issues.get(tid, ())) if target_issues is not None else [
            i for i in target.issues if isinstance(i, RowIssue)
        ]
        seen_rows: set[int] = set()
        for issue in provided:
            if issue.code == ISSUE_INVALID_ACCOUNT and issue.row_index not in seen_rows:
                seen_rows.add(issue.row_index)
                ref = f"{tid}:{target.sheet_name}!R{issue.row_index}"
                add_exc(ExceptionCode.X8_DUPLICATE_KEY, ref,
                        {"key_type": "bank_account", "key": issue.detail, "refs": ref}, [],
                        display_name=issue.display_name)
    source_accounts = [(r.source_bank_account, r) for r in records if r.source_bank_account and use_source_accounts]
    seen_dup_refs: set[tuple[str, str]] = set()
    for key_type, values in (("employee_id", [(r.employee_id, r) for r in records]),
                             ("bank_account", source_accounts)):
        groups: dict[str, list[SourceRecord]] = defaultdict(list)
        for key, record in values:
            groups[key].append(record)
        for key, group in groups.items():
            if len(group) > 1:
                refs = ", ".join(src_ref(label, r) for r in group)
                if (refs, key) in seen_dup_refs:
                    continue
                seen_dup_refs.add((refs, key))
                add_exc(ExceptionCode.X8_DUPLICATE_KEY, refs, {"key_type": key_type, "key": key, "refs": refs}, [],
                        employee_id=group[0].employee_id, bank_account=group[0].source_bank_account)
    index: dict[str, list[tuple[str, TargetBankRow]]] = defaultdict(list)
    for target in targets.values():
        for row in target.rows:
            index[row.bank_account].append((target.target_id, row))
    for account, hits in index.items():
        if len(hits) > 1:
            refs = ", ".join(bank_ref(targets[t], r) for t, r in hits)
            add_exc(ExceptionCode.X8_DUPLICATE_KEY, refs, {"key_type": "bank_account", "key": account, "refs": refs},
                    [], bank_account=account)
    for account in sorted(master_dups):
        dir_label = tr("common.employee_directory")
        add_exc(ExceptionCode.X8_DUPLICATE_KEY, dir_label,
                {"key_type": "bank_account", "key": account, "refs": dir_label}, [], bank_account=account)
    return index


def collect_period_exceptions(period: tuple[int, int], source_period: tuple[int, int] | None, label: str,
                              targets: dict[str, BankTarget], options: TextSyncOptions,
                              add_exc: AddExcFn, confirm_action: str) -> None:
    expected = period_label(period)
    if source_period and source_period != period:
        add_exc(ExceptionCode.X9_PERIOD_CONFLICT, label,
                {"where": label, "detected": period_label(source_period), "expected": expected}, [confirm_action])
    for target in targets.values():
        places: list[tuple[str, tuple[int, int] | None]] = []
        if not options.update_title:
            places.append((f"{target.target_id}:A1", detect_period_text(target.layout.title_text)))
        if not options.update_description:
            found = {p for p in (detect_period_text(r.current_description) for r in target.rows) if p}
            places.extend((f"{target.target_id}:description", p) for p in sorted(found))
        for where, detected in places:
            if detected and detected != period:
                add_exc(ExceptionCode.X9_PERIOD_CONFLICT, where,
                        {"where": where, "detected": period_label(detected), "expected": expected}, [confirm_action])
