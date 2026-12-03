"""Phiên chi hộ lương: trạng thái đối chiếu + bộ dựng ``WritePlan`` tính lại tức thì theo lựa chọn người dùng.

``rebuild_plans`` là HÀM THUẦN theo trạng thái ``resolved`` thực tế của từng ``ExceptionItem``:
- Dòng nguồn chỉ được ghi khi MỌI ngoại lệ của nó đã được xử lý và không có phương án ``SKIP``.
- Dòng X5 chỉ sinh thao tác ghi khi người dùng chọn ``SET_ZERO`` (ghi 0) hoặc ``CLEAR`` (xóa ô);
  ``SKIP`` / ``KEEP`` / chưa chọn → KHÔNG đụng ô nào (không bao giờ tự sửa).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from core.i18n_catalog import tr
from core.layout_detector import LayoutDetectionResult
from core.models import (
    BankType,
    DisbursementMode,
    ExceptionItem,
    ReconciliationSession,
    ResolutionAction,
    SourceRecord,
    TargetBankRow,
    WriteCellOp,
    WritePlan,
    WritePolicy,
)
from core.normalize import normalize_nfc

LINE_WRITE = "WRITE"
LINE_SKIP = "SKIP"
LINE_PENDING = "PENDING"
LINE_INVALID = "INVALID"
ACCOUNT_FROM_SOURCE = "SOURCE"
ACCOUNT_FROM_MASTER = "MASTER"


@dataclass(slots=True)
class TextSyncOptions:
    """Công tắc cập nhật đồng bộ Tiêu đề A1 & Nội dung giao dịch (Quyết định M1 #5) — mặc định TẮT."""

    update_title: bool = False
    title_text: str = ""
    update_description: bool = False
    description_text: str = ""


@dataclass(slots=True)
class BankTarget:
    target_id: str
    bank_type: BankType
    path: Path
    sheet_name: str
    layout: LayoutDetectionResult
    rows: list[TargetBankRow]
    protected_sheets: list[str]
    output_path: Path
    source_sha256: str | None = None
    issues: list[object] = field(default_factory=list)


@dataclass(slots=True)
class PayLine:
    record: SourceRecord
    account: str = ""
    account_origin: str = ""
    transfer_name: str = ""
    target_id: str | None = None
    target_row: TargetBankRow | None = None
    exception_ids: list[str] = field(default_factory=list)
    name_fix_value: str | None = None  # Giá trị tên chuẩn NH nếu người dùng chọn FIX cho X10 tên
    name_fix_exception_id: str | None = None


@dataclass(slots=True)
class BankSession:
    session: ReconciliationSession
    lines: list[PayLine]
    targets: dict[str, BankTarget]
    options: TextSyncOptions
    x5_rows: dict[str, tuple[str, TargetBankRow]]  # exception_id -> (target_id, dòng NH)
    source_label: str = ""
    source_period: tuple[int, int] | None = None
    source_path: Path | None = None
    source_sha256: str | None = None
    _index: dict[str, ExceptionItem] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._index = {item.exception_id: item for item in self.session.exceptions}

    @property
    def mode(self) -> DisbursementMode:
        return self.session.mode

    def exception(self, exception_id: str) -> ExceptionItem:
        try:
            return self._index[exception_id]
        except KeyError:
            raise KeyError(tr("safety.err.unknown_exception", exception_id=exception_id)) from None


def line_status(bs: BankSession, line: PayLine) -> str:
    """Trạng thái ĐỘNG của 1 dòng nguồn, luôn tính lại từ trạng thái ngoại lệ hiện tại."""
    if line.record.amount is None:
        return LINE_INVALID
    pending = False
    for exception_id in line.exception_ids:
        item = bs.exception(exception_id)
        if not item.is_resolved():
            pending = True
        elif item.selected_action == ResolutionAction.SKIP.value:
            return LINE_SKIP
    if pending:
        return LINE_PENDING
    return LINE_WRITE if line.target_row is not None and line.target_id else LINE_SKIP


def _same_text(left: object, right: str) -> bool:
    return normalize_nfc(left if left is not None else "") == right


def _line_ops(bs: BankSession, line: PayLine) -> list[WriteCellOp]:
    target = bs.targets[str(line.target_id)]
    row = line.target_row
    assert row is not None and line.record.amount is not None
    layout = target.layout
    acc_col = layout.col("bank_account")
    anchor = (acc_col, row.bank_account) if acc_col else None
    int_amount = int(line.record.amount)
    com_amount: int | float = float(int_amount) if int_amount >= 2**31 else int_amount
    ops = [WriteCellOp(target.sheet_name, row.row_index, int(layout.col("amount") or 0), row.current_amount,
                       com_amount, anchor=anchor)]
    desc_col = layout.col("description")
    if bs.options.update_description and desc_col and not _same_text(row.current_description,
                                                                      bs.options.description_text):
        ops.append(WriteCellOp(target.sheet_name, row.row_index, desc_col, row.current_description or None,
                               bs.options.description_text, anchor=anchor))
    name_col = layout.col("beneficiary_name")
    if line.name_fix_exception_id and line.name_fix_value and name_col:
        item = bs.exception(line.name_fix_exception_id)
        if item.is_resolved() and item.selected_action == ResolutionAction.FIX.value:
            ops.append(WriteCellOp(target.sheet_name, row.row_index, name_col, row.beneficiary_name or None,
                                   line.name_fix_value, anchor=anchor))
    return ops


def _x5_op(bs: BankSession, exception_id: str, target_id: str, row: TargetBankRow) -> WriteCellOp | None:
    item = bs.exception(exception_id)
    if not item.is_resolved():
        return None  # Chưa chọn → tuyệt đối không đụng ô
    target = bs.targets[target_id]
    col = int(target.layout.col("amount") or 0)
    acc_col = target.layout.col("bank_account")
    anchor = (acc_col, row.bank_account) if acc_col else None
    if item.selected_action == ResolutionAction.SET_ZERO.value:
        return WriteCellOp(target.sheet_name, row.row_index, col, row.current_amount, 0, anchor=anchor)
    if item.selected_action == ResolutionAction.CLEAR.value and row.current_amount not in (None, ""):
        return WriteCellOp(target.sheet_name, row.row_index, col, row.current_amount, None, anchor=anchor)
    return None  # SKIP / KEEP / CLEAR trên ô vốn trống → giữ nguyên ô gốc


def _title_op(bs: BankSession, target: BankTarget) -> WriteCellOp | None:
    cell = target.layout.title_cell
    if not bs.options.update_title or cell is None or _same_text(target.layout.title_text, bs.options.title_text):
        return None
    return WriteCellOp(target.sheet_name, cell[0], cell[1], target.layout.title_text or None, bs.options.title_text)


def rebuild_plans(bs: BankSession) -> None:
    """Dựng lại toàn bộ WritePlan + 3 tổng tiền của phiên (gọi sau MỖI lần người dùng chọn phương án)."""
    ops: dict[str, list[WriteCellOp]] = {target_id: [] for target_id in bs.targets}
    valid = planned = skipped = Decimal(0)
    for line in bs.lines:
        amount = line.record.amount
        if amount is None:
            continue
        valid += amount
        if line_status(bs, line) == LINE_WRITE:
            ops[str(line.target_id)].extend(_line_ops(bs, line))
            planned += amount
        else:
            skipped += amount
    for exception_id, (target_id, row) in bs.x5_rows.items():
        op = _x5_op(bs, exception_id, target_id, row)
        if op is not None:
            ops[target_id].append(op)
    plans: dict[str, WritePlan] = {}
    for target_id, target in bs.targets.items():
        title = _title_op(bs, target)
        target_ops = ([title] if title else []) + sorted(ops[target_id], key=lambda o: (o.row, o.col))
        plans[target_id] = WritePlan(WritePolicy.NEW_FILE, target.path, target.output_path, None, target_ops,
                                     list(target.protected_sheets), expected_source_sha256=target.source_sha256)
    session = bs.session
    session.plans = plans
    session.total_valid_source_amount = valid
    session.total_planned_write_amount = planned
    session.total_skipped_exception_amount = skipped
