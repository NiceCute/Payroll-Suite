"""Chốt chặn an toàn trước khi ghi (Safety Gate) + xử lý ngoại lệ TƯỜNG MINH của người dùng.

- ``can_execute`` luôn TÍNH ĐỘNG từ trạng thái ``resolved`` thực tế (không cờ cache) → không bao giờ
  kẹt ở "CẦN XÁC NHẬN" sau khi người dùng đã chọn phương án.
- Mặc định CHẶN ghi khi còn bất kỳ ngoại lệ chưa xác nhận (đặc biệt X5) hoặc còn X8.
- ``bulk_resolve`` chỉ chạy khi người dùng CHỦ ĐỘNG chọn 1 phương án và ``confirmed=True``.
- Kiểm tra độc lập: trùng khóa, cân đối R9 (tiền + số dòng), phạm vi ô ghi, sheet bảo vệ, file bị khóa.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from core.bank_session import LINE_PENDING, LINE_SKIP, LINE_WRITE, BankSession, line_status, rebuild_plans
from core.file_guard import file_sha256, is_file_locked
from core.i18n_catalog import tr
from core.logger import get_logger
from core.models import ExceptionCode

_log = get_logger(__name__)


class SafetyError(Exception):
    """Thao tác xử lý ngoại lệ không hợp lệ (chưa xác nhận, phương án không cho phép, X8...)."""


@dataclass(frozen=True, slots=True)
class GateReason:
    code: str
    message_key: str
    params: dict[str, Any] = field(default_factory=dict)

    def message(self, lang: str = "vi") -> str:
        return tr(self.message_key, lang, **self.params)


@dataclass(slots=True)
class GateResult:
    allowed: bool
    reasons: list[GateReason]

    def messages(self, lang: str = "vi") -> list[str]:
        return [reason.message(lang) for reason in self.reasons]

    def as_tuple(self) -> tuple[bool, list[str]]:
        return self.allowed, self.messages()


# ----------------------------------------------------------------------------- Xử lý ngoại lệ
def resolve_exception(bs: BankSession, exception_id: str, action: str) -> None:
    """Ghi nhận 1 lựa chọn của người dùng rồi dựng lại WritePlan ngay lập tức."""
    item = bs.exception(exception_id)
    try:
        item.resolve(action)
    except ValueError as exc:
        raise SafetyError(str(exc)) from exc
    rebuild_plans(bs)
    _log.info("Người dùng xử lý %s → %s", exception_id, action)


def reset_exception(bs: BankSession, exception_id: str) -> None:
    bs.exception(exception_id).reset()
    rebuild_plans(bs)


def apply_exception_resolution(bs: BankSession, exception_ids: Sequence[str], action: str) -> int:
    """Áp 1 phương án cho danh sách ngoại lệ người dùng đã tích chọn (nguyên tử: lỗi 1 → không đổi gì)."""
    items = [bs.exception(eid) for eid in exception_ids]
    bad = [item.exception_id for item in items if item.is_blocker or action not in item.allowed_actions]
    if bad:
        raise SafetyError(tr("safety.err.invalid_bulk_action", action=action, ids=", ".join(bad)))
    for item in items:
        item.resolve(action)
    rebuild_plans(bs)
    _log.info("Người dùng áp '%s' cho %d ngoại lệ", action, len(items))
    return len(items)


def bulk_resolve(bs: BankSession, code: ExceptionCode | str, explicit_action: str | None, *,
                 confirmed: bool, only_unresolved: bool = True) -> int:
    """Áp dụng hàng loạt cho cả nhóm mã ngoại lệ — CHỈ khi người dùng chọn phương án và bấm xác nhận."""
    if not confirmed:
        raise SafetyError(tr("safety.err.bulk_not_confirmed"))
    if not explicit_action:
        raise SafetyError(tr("safety.err.bulk_no_action"))
    exception_code = ExceptionCode(code)
    if exception_code is ExceptionCode.X8_DUPLICATE_KEY:
        raise SafetyError(tr("safety.err.x8_cannot_bulk"))
    ids = [item.exception_id for item in bs.session.exceptions
           if item.code is exception_code and not (only_unresolved and item.is_resolved())]
    return apply_exception_resolution(bs, ids, explicit_action) if ids else 0


# ----------------------------------------------------------------------------- Các kiểm tra
def check_exceptions(bs: BankSession) -> list[GateReason]:
    unresolved: Counter[str] = Counter()
    blockers: Counter[str] = Counter()
    for item in bs.session.exceptions:
        if item.is_blocker:
            blockers[item.code.value] += 1
        elif not item.is_resolved():
            unresolved[item.code.value] += 1
    reasons = [GateReason(f"BLOCKER:{code}", "safety.blocker", {"count": n, "code": code})
               for code, n in sorted(blockers.items(), key=lambda kv: int(kv[0][1:]))]
    reasons += [GateReason(f"UNRESOLVED:{code}", "safety.unresolved", {"count": n, "code": code})
                for code, n in sorted(unresolved.items(), key=lambda kv: int(kv[0][1:]))]
    return reasons


def check_duplicate_keys(bs: BankSession) -> list[GateReason]:
    """Kiểm tra lại độc lập (không tin vào danh sách ngoại lệ): khóa nguồn & STK file NH là duy nhất."""
    reasons: list[GateReason] = []
    for key_type, keys in (("employee_id", [line.record.employee_id for line in bs.lines]),
                           ("bank_account", [row.bank_account for t in bs.targets.values() for row in t.rows])):
        for key, count in Counter(keys).items():
            if count > 1:
                reasons.append(GateReason("X8_DUPLICATE", "safety.duplicate_key",
                                          {"key_type": key_type, "key": key, "detail": f"x{count}"}))
    written = Counter((line.target_id, line.target_row.row_index) for line in bs.lines
                      if line.target_row is not None and line_status(bs, line) == LINE_WRITE)
    for (target_id, row), count in written.items():
        if count > 1:
            reasons.append(GateReason("X8_DUPLICATE", "safety.duplicate_key",
                                      {"key_type": "target_row", "key": f"{target_id}!R{row}", "detail": f"x{count}"}))
    return reasons


def check_balance(bs: BankSession) -> list[GateReason]:
    """R9: Tổng nguồn = Ghi + Bỏ qua (cả tiền lẫn số dòng), đối soát lại trực tiếp từ các ô trong WritePlan."""
    session = bs.session
    reasons: list[GateReason] = []
    valid = sum((r.amount for r in session.source_records if r.amount is not None), Decimal(0))
    planned, skipped = session.total_planned_write_amount, session.total_skipped_exception_amount
    if valid != planned + skipped or valid != session.total_valid_source_amount:
        reasons.append(GateReason("R9_UNBALANCED", "safety.r9_amount",
                                  {"source": valid, "planned": planned, "skipped": skipped}))
    statuses = [line_status(bs, line) for line in bs.lines]
    n_valid_records = sum(1 for r in session.source_records if r.amount is not None)
    n_written = statuses.count(LINE_WRITE)
    n_skipped = statuses.count(LINE_SKIP) + statuses.count(LINE_PENDING)
    if n_valid_records != n_written + n_skipped or len(statuses) != len(session.source_records):
        reasons.append(GateReason("R9_ROWS", "safety.r9_rows",
                                  {"valid": n_valid_records, "written": n_written, "skipped": n_skipped}))
    op_amounts: dict[tuple[str, int], Any] = {}
    for target_id, plan in session.plans.items():
        amount_col = bs.targets[target_id].layout.col("amount")
        for op in plan.ops:
            if op.col == amount_col:
                op_amounts[(target_id, op.row)] = op.new_value
    plan_total = Decimal(0)
    for line, status in zip(bs.lines, statuses):
        if status != LINE_WRITE:
            continue
        value = op_amounts.get((str(line.target_id), line.target_row.row_index if line.target_row else -1))
        if value is None or Decimal(value) != line.record.amount:
            reasons.append(GateReason(
                "PLAN_MISMATCH", "safety.plan_mismatch",
                {"detail": f"{line.record.employee_id}: {value} ({tr('common.differs_from')} {line.record.amount})"},
            ))
        else:
            plan_total += Decimal(value)
    if plan_total != planned:
        reasons.append(GateReason(
            "PLAN_MISMATCH", "safety.plan_mismatch",
            {"detail": tr("safety.plan_total_diff", actual=plan_total, expected=planned)},
        ))
    accounted = valid + session.x7_numeric_total
    indep = session.source_independent_total
    grand = session.source_grand_total
    if session.excluded_source_rows or (indep is not None and indep != accounted) or (
        grand is not None and grand != accounted
    ):
        excluded_txt = "; ".join(
            tr("safety.r9_excluded_row", row=r.row_index, code=r.raw_employee_id or "?", amount=r.amount)
            for r in session.excluded_source_rows
        ) or (
            tr("safety.r9_grand_mismatch", grand=grand)
            if grand is not None and grand != accounted
            else tr("safety.r9_column_mismatch")
        )
        shown_total = indep if indep is not None else (grand if grand is not None else Decimal(0))
        reasons.append(GateReason(
            "R9_SOURCE_TOTAL", "safety.r9_source_total",
            {"source_total": shown_total, "accounted": accounted, "excluded": excluded_txt},
        ))
    return reasons


def check_write_scope(bs: BankSession) -> list[GateReason]:
    """Mọi ô ghi phải nằm trên sheet đích của layout, trong cột Số tiền / Nội dung / Tên hoặc ô Tiêu đề."""
    reasons: list[GateReason] = []
    for target_id, plan in bs.session.plans.items():
        target = bs.targets[target_id]
        layout = target.layout
        allowed_cols = {layout.col(name) for name in ("amount", "description", "beneficiary_name")} - {None}
        data_rows = {row.row_index for row in target.rows}
        for op in plan.ops:
            if op.sheet_name in plan.protected_sheets:
                reasons.append(GateReason("PROTECTED_SHEET", "safety.protected_sheet", {"sheet": op.sheet_name}))
            elif op.sheet_name != target.sheet_name or not (
                    (op.row, op.col) == layout.title_cell or (op.row in data_rows and op.col in allowed_cols)):
                reasons.append(GateReason("OP_OUT_OF_SCOPE", "safety.op_out_of_scope",
                                          {"sheet": op.sheet_name, "row": op.row, "col": op.col}))
    return reasons


def check_files(bs: BankSession) -> list[GateReason]:
    reasons: list[GateReason] = []
    if bs.source_path is not None and bs.source_sha256:
        src = Path(bs.source_path)
        if not src.is_file():
            reasons.append(GateReason("SOURCE_MISSING", "safety.source_missing", {"path": str(src)}))
        elif file_sha256(src) != bs.source_sha256:
            reasons.append(GateReason("SOURCE_CHANGED", "safety.source_changed", {"path": src.name}))
    for target_id, plan in bs.session.plans.items():
        if not plan.ops:
            continue
        template, output = Path(plan.source_template_path), Path(plan.target_output_path)
        if not template.is_file():
            reasons.append(GateReason("FILE_MISSING", "safety.file_missing", {"path": str(template)}))
        elif is_file_locked(template):
            reasons.append(GateReason("FILE_LOCKED", "safety.file_locked", {"path": str(template)}))
        elif plan.expected_source_sha256 and file_sha256(template) != plan.expected_source_sha256:
            reasons.append(GateReason("TEMPLATE_CHANGED", "safety.template_changed", {"path": str(template)}))
        if output.exists():
            reasons.append(GateReason("OUTPUT_EXISTS", "safety.output_exists", {"path": str(output)}))
        if template.exists() and output.resolve() == template.resolve():
            reasons.append(GateReason("OUTPUT_IS_TEMPLATE", "safety.output_is_template", {"path": str(output)}))
    return reasons


def can_execute(bs: BankSession, check_file_locks: bool = True) -> GateResult:
    """Nguồn sự thật DUY NHẤT cho nút "Thực thi": ``GateResult(allowed, lý_do_chi_tiết[])``."""
    reasons = check_exceptions(bs) + check_duplicate_keys(bs) + check_balance(bs) + check_write_scope(bs)
    if check_file_locks:
        reasons += check_files(bs)
    if not any(plan.ops for plan in bs.session.plans.values()):
        reasons.append(GateReason("NOTHING_TO_WRITE", "safety.nothing_to_write"))
    return GateResult(not reasons, reasons)


def run_pre_write_safety_gate(bs: BankSession) -> tuple[bool, list[str]]:
    """Chữ ký theo ``docs/PLAN.md`` Mục 2.2."""
    return can_execute(bs).as_tuple()
