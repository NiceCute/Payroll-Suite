"""Tự điền Số tài khoản 1-đối-1 an toàn từ file Ngân hàng đích khi nguồn thiếu STK (Zero-Guessing)."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace

from core.i18n_catalog import tr
from core.master_import import ISSUE_MISSING_ACCOUNT, BankRoutingRow, ImportIssue
from core.models import BankType, Employee, ExceptionSeverity
from core.normalize import unicode_to_ascii_upper

ISSUE_AMBIGUOUS_NAME_FOR_BANK_ACCOUNT = "AMBIGUOUS_NAME_FOR_BANK_ACCOUNT"


def _valid_ascii_name(raw_ascii: str, fallback_unicode: str = "") -> str:
    text = unicode_to_ascii_upper(raw_ascii or fallback_unicode)
    return text if text and all(part.isalpha() for part in text.split()) else ""


def enrich_missing_accounts_from_routing(
    candidates: dict[str, Employee],
    existing: Mapping[str, Employee],
    incoming_refs: Mapping[str, str],
    routing: Sequence[BankRoutingRow],
    issues: list[ImportIssue],
) -> set[str]:
    """Bù ``bank_account`` 1-đối-1 từ ``routing`` cho NV còn trống STK.

    Tuyệt đối không ghi đè STK đã có trong nguồn hoặc ``MasterStore``, không tự đoán khi trùng tên
    ở phía danh sách NV đang hoạt động/mới nạp hoặc phía file NH đích.
    """
    if not routing:
        return set()
    pool_ids = set(incoming_refs.keys()) | {eid for eid, emp in existing.items() if emp.is_active}
    emp_name_counts: Counter[str] = Counter()
    for eid in pool_ids:
        emp = candidates.get(eid)
        if emp is None:
            continue
        emp_ascii = _valid_ascii_name(emp.transfer_name_ascii, emp.full_name_unicode)
        if emp_ascii:
            emp_name_counts[emp_ascii] += 1

    bank_acc_counts = Counter(row.bank_account for row in routing if row.bank_account)
    bank_types_by_acc: dict[str, set[BankType]] = defaultdict(set)
    bank_rows_by_name: dict[str, list[BankRoutingRow]] = defaultdict(list)
    for row in routing:
        bank_types_by_acc[row.bank_account].add(row.bank_type)
        row_ascii = _valid_ascii_name(row.beneficiary_name)
        if row_ascii:
            bank_rows_by_name[row_ascii].append(row)

    owned_accounts = {emp.bank_account for emp in candidates.values() if emp.bank_account}
    target_ids = list(incoming_refs.keys()) if incoming_refs else [
        eid for eid, emp in candidates.items() if emp.is_active
    ]
    enriched_ids: set[str] = set()

    for eid in target_ids:
        emp = candidates.get(eid)
        if emp is None or emp.bank_account:
            continue
        name_ascii = _valid_ascii_name(emp.transfer_name_ascii, emp.full_name_unicode)
        if not name_ascii:
            continue
        matched_rows = bank_rows_by_name.get(name_ascii, [])
        if not matched_rows:
            continue
        ref = incoming_refs.get(eid, "MASTER")
        if emp_name_counts[name_ascii] != 1 or len(matched_rows) != 1:
            issues.append(ImportIssue(
                ISSUE_AMBIGUOUS_NAME_FOR_BANK_ACCOUNT,
                ExceptionSeverity.WARNING,
                ref,
                employee_id=eid,
                detail=f"{name_ascii} — {tr('directory.sync.issue.AMBIGUOUS_NAME_FOR_BANK_ACCOUNT')}",
            ))
            continue
        bank_row = matched_rows[0]
        acc = bank_row.bank_account
        if bank_acc_counts[acc] > 1 or len(bank_types_by_acc[acc]) > 1 or acc in owned_accounts:
            continue
        owned_accounts.add(acc)
        enriched_ids.add(eid)
        candidates[eid] = replace(
            emp,
            bank_account=acc,
            target_bank_type=bank_row.bank_type,
            bank_code="" if bank_row.bank_type is BankType.ACB else (bank_row.bank_code or emp.bank_code),
            transfer_name_ascii=emp.transfer_name_ascii or name_ascii,
        )

    if enriched_ids:
        issues[:] = [
            item for item in issues
            if not (item.code == ISSUE_MISSING_ACCOUNT and item.employee_id in enriched_ids)
        ]
    return enriched_ids
