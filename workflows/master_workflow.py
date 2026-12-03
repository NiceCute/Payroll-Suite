"""Điều phối nạp / đồng bộ Master Dataset — quy trình 2 bước ``preview → commit``.

- ``preview_*``: chỉ ĐỌC file nguồn + Master hiện tại, tính trước thay đổi và danh sách vấn đề.
- ``commit_master_import``: chỉ ghi khi không còn vấn đề BLOCKER (X8 trùng khóa, xung đột loại NH);
  ghi qua ``MasterStore.upsert_many`` (tự backup ``master.db`` + 1 transaction + audit_log).
- Gộp dữ liệu: giá trị mới khác rỗng ghi đè; giá trị mới rỗng KHÔNG xóa dữ liệu Master đang có;
  ``is_active`` không bao giờ bị tự động thay đổi.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from core.excel_reader import ExcelReadError, read_sheet_grid, read_workbook_sheets
from core.i18n_catalog import tr
from core.logger import get_logger
from core.master_enrichment import (
    ISSUE_AMBIGUOUS_NAME_FOR_BANK_ACCOUNT,
    enrich_missing_accounts_from_routing,
)
from core.master_import import (
    ISSUE_ACCOUNT_NOT_IN_MASTER,
    ISSUE_BANK_TYPE_CONFLICT,
    ISSUE_DUPLICATE_BANK_ACCOUNT,
    ISSUE_NAME_MISMATCH,
    BankRoutingRow,
    EmployeeParseResult,
    ImportIssue,
    MasterImportError,
    parse_bank_routing,
    parse_employee_list,
    parse_payroll_identities,
)
from core.master_store import MasterStore, UpsertSummary
from core.models import BankType, Employee, ExceptionSeverity, SheetGrid, SheetMeta
from core.normalize import header_key, unicode_to_ascii_upper

_log = get_logger(__name__)

EMPLOYEE_LIST_SHEET_HINTS = ("DANH SACH CONG NHAN VIEN", "DS NLD", "DS CNV", "DANH SACH CNV")
PAYROLL_SHEET_HINTS = ("HLCK", "HONG LAM CHUYEN KHOAN", "CHUYEN KHOAN")
_MERGE_SKIP_FIELDS = frozenset({"employee_id", "is_active"})


class MasterWorkflowError(Exception):
    """Không thể hoàn tất nạp Master (không có sheet phù hợp hoặc còn vấn đề chặn ghi)."""


@dataclass(slots=True)
class MasterImportPreview:
    source_label: str
    to_write: list[Employee] = field(default_factory=list)  # Chỉ gồm NV mới + NV thay đổi
    issues: list[ImportIssue] = field(default_factory=list)
    new_ids: list[str] = field(default_factory=list)
    changed_ids: list[str] = field(default_factory=list)
    unchanged_ids: list[str] = field(default_factory=list)
    source_row_count: int = 0
    source_account_count: int = 0

    def blocking_issues(self) -> list[ImportIssue]:
        return [issue for issue in self.issues if issue.severity is ExceptionSeverity.BLOCKER]

    def can_commit(self) -> tuple[bool, list[str]]:
        reasons = [f"{issue.code}:{issue.row_ref}:{issue.employee_id or issue.bank_account}"
                   for issue in self.blocking_issues()]
        return (not reasons, reasons)


def merge_employee(existing: Employee | None, incoming: Employee) -> Employee:
    """Giá trị mới khác rỗng ghi đè; rỗng giữ nguyên dữ liệu cũ; không đụng ``is_active``."""
    if existing is None:
        return incoming
    merged = replace(existing)
    for item in fields(Employee):
        value = getattr(incoming, item.name)
        if item.name not in _MERGE_SKIP_FIELDS and value not in ("", None):
            setattr(merged, item.name, value)
    return merged


def _account_index_issues(candidates: dict[str, Employee]) -> list[ImportIssue]:
    owners: dict[str, list[str]] = defaultdict(list)
    for emp in candidates.values():
        if emp.bank_account:
            owners[emp.bank_account].append(emp.employee_id)
    return [
        ImportIssue(ISSUE_DUPLICATE_BANK_ACCOUNT, ExceptionSeverity.BLOCKER, "MASTER", ",".join(ids), account)
        for account, ids in sorted(owners.items()) if len(ids) > 1
    ]


def _apply_routing(candidates: dict[str, Employee], routing: list[BankRoutingRow], issues: list[ImportIssue]) -> None:
    by_account = {emp.bank_account: emp for emp in candidates.values() if emp.bank_account}
    types_by_account: dict[str, set[BankType]] = defaultdict(set)
    for item in routing:
        types_by_account[item.bank_account].add(item.bank_type)
    for item in routing:
        ref = f"{item.bank_type.value}:{item.sheet_name}!R{item.row_index}"
        if len(types_by_account[item.bank_account]) > 1:
            issues.append(ImportIssue(ISSUE_BANK_TYPE_CONFLICT, ExceptionSeverity.BLOCKER, ref,
                                      bank_account=item.bank_account))
            continue
        emp = by_account.get(item.bank_account)
        if emp is None:
            issues.append(ImportIssue(ISSUE_ACCOUNT_NOT_IN_MASTER, ExceptionSeverity.WARNING, ref,
                                      bank_account=item.bank_account, detail=item.beneficiary_name))
            continue
        bank_name_ascii = unicode_to_ascii_upper(item.beneficiary_name)
        if bank_name_ascii and emp.transfer_name_ascii and bank_name_ascii != emp.transfer_name_ascii:
            issues.append(ImportIssue(ISSUE_NAME_MISMATCH, ExceptionSeverity.WARNING, ref, emp.employee_id,
                                      item.bank_account, f"{bank_name_ascii} / {emp.transfer_name_ascii}"))
        candidates[emp.employee_id] = replace(
            emp,
            target_bank_type=item.bank_type,
            bank_code=item.bank_code,
            transfer_name_ascii=emp.transfer_name_ascii or bank_name_ascii,
        )


def _read_routing(acb_path: Path | None, non_acb_path: Path | None) -> tuple[list[BankRoutingRow], list[ImportIssue]]:
    routing: list[BankRoutingRow] = []
    issues: list[ImportIssue] = []
    for path, bank_type in ((acb_path, BankType.ACB), (non_acb_path, BankType.THONG_THUONG)):
        if path is None:
            continue
        sheet = _pick_sheet(path, lambda meta: not (meta.is_instruction or meta.is_protected or meta.is_hidden),
                            lambda grid: parse_bank_routing(grid, bank_type))
        rows, row_issues = parse_bank_routing(read_sheet_grid(path, sheet), bank_type)
        routing.extend(rows)
        issues.extend(row_issues)
    return routing, issues


def _score_sheet_probe(res: object, grid: SheetGrid, meta: SheetMeta, idx: int,
                       hints: tuple[str, ...]) -> tuple[int, ...]:
    hint_hit = int(any(hint in header_key(meta.name) for hint in hints))
    no_err = int(not grid.error_cells)
    if isinstance(res, EmployeeParseResult):
        rows_count = len(res.rows)
        acc_count = sum(1 for r in res.rows if r.employee.bank_account)
        no_blk = int(not any(i.severity is ExceptionSeverity.BLOCKER for i in res.issues))
        return (int(acc_count > 0), int(rows_count > 0), no_blk, no_err, hint_hit, acc_count, rows_count, -idx)
    if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], list):
        rows_count = len(res[0])
        acc_count = sum(1 for r in res[0] if getattr(r, "bank_account", ""))
        no_blk = int(not any(getattr(i, "severity", None) is ExceptionSeverity.BLOCKER for i in res[1]))
        return (int(acc_count > 0), int(rows_count > 0), no_blk, no_err, hint_hit, acc_count, rows_count, -idx)
    return (0, 1, 1, no_err, hint_hit, 0, 0, -idx)


def _rank_matching_sheets(path: Path, eligible: Callable[[SheetMeta], bool], probe: Callable[[SheetGrid], object],
                          hints: tuple[str, ...] = ()) -> list[str]:
    scored: list[tuple[tuple[int, ...], str]] = []
    for idx, meta in enumerate(read_workbook_sheets(path)):
        if not eligible(meta):
            continue
        try:
            grid = read_sheet_grid(path, meta.name, strict_formula_cache=False)
            res = probe(grid)
        except (MasterImportError, ExcelReadError):
            continue
        scored.append((_score_sheet_probe(res, grid, meta, idx, hints), meta.name))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [name for _, name in scored]


def _pick_sheet(path: Path, eligible: Callable[[SheetMeta], bool], probe: Callable[[SheetGrid], object],
                hints: tuple[str, ...] = ()) -> str:
    """Chọn sheet tốt nhất (ưu tiên có Số tài khoản > không lỗi công thức > khớp tên gợi ý)."""
    ranked = _rank_matching_sheets(path, eligible, probe, hints)
    if ranked:
        return ranked[0]
    raise MasterWorkflowError(tr("directory.err.no_matching_sheet", file=Path(path).name))


def suggest_sync_sheet(path: Path, mode: str = "employee_list") -> str | None:
    """Gợi ý sheet đồng bộ nhân sự tốt nhất cho Tab 3 (ưu tiên sheet có Số tài khoản)."""
    is_payroll = str(mode).strip().lower() in ("payroll_pair", "payroll")
    probe: Callable[[SheetGrid], object] = parse_payroll_identities if is_payroll else parse_employee_list
    hints = PAYROLL_SHEET_HINTS if is_payroll else EMPLOYEE_LIST_SHEET_HINTS
    ranked = _rank_matching_sheets(Path(path), lambda meta: not meta.is_instruction and not meta.is_very_hidden, probe, hints)
    return ranked[0] if ranked else None


def _build_preview(label: str, store: MasterStore, parsed: EmployeeParseResult | None,
                   routing: list[BankRoutingRow], routing_issues: list[ImportIssue]) -> MasterImportPreview:
    existing = {emp.employee_id: emp for emp in store.list_employees(active_only=False)}
    candidates = dict(existing)
    src_rows = len(parsed.rows) if parsed else 0
    src_accs = sum(1 for item in parsed.rows if item.employee.bank_account) if parsed else 0
    preview = MasterImportPreview(
        label, issues=list(parsed.issues) if parsed else [],
        source_row_count=src_rows, source_account_count=src_accs,
    )
    incoming_ids = [item.employee.employee_id for item in parsed.rows] if parsed else []
    incoming_refs = (
        {item.employee.employee_id: f"{parsed.sheet_name}!R{item.row_index}" for item in parsed.rows}
        if parsed else {}
    )
    for item in parsed.rows if parsed else []:
        candidates[item.employee.employee_id] = merge_employee(existing.get(item.employee.employee_id), item.employee)
    preview.issues.extend(routing_issues)
    enrich_missing_accounts_from_routing(candidates, existing, incoming_refs, routing, preview.issues)
    _apply_routing(candidates, routing, preview.issues)
    if parsed is not None and routing:
        preview.source_account_count = sum(
            1 for item in parsed.rows if candidates[item.employee.employee_id].bank_account
        )
    preview.issues.extend(_account_index_issues(candidates))
    for employee_id, emp in candidates.items():
        before = existing.get(employee_id)
        if before is None:
            preview.new_ids.append(employee_id)
            preview.to_write.append(emp)
        elif before != emp:
            preview.changed_ids.append(employee_id)
            preview.to_write.append(emp)
        elif employee_id in incoming_ids:
            preview.unchanged_ids.append(employee_id)
    _log.info("Preview Master '%s': +%d ~%d =%d, %d vấn đề (%d chặn)", label, len(preview.new_ids),
              len(preview.changed_ids), len(preview.unchanged_ids), len(preview.issues),
              len(preview.blocking_issues()))
    return preview


# ----------------------------------------------------------------------------- API công khai
def preview_import_from_employee_list(path: Path, store: MasterStore, sheet_name: str | None = None,
                                      acb_path: Path | None = None,
                                      non_acb_path: Path | None = None) -> MasterImportPreview:
    """Nạp từ sheet ``DANH SÁCH CÔNG NHÂN VIÊN`` (+ tùy chọn file NH để lấy Mã NH & Loại file đích)."""
    sheet = sheet_name or _pick_sheet(path, lambda meta: not meta.is_instruction, parse_employee_list,
                                      EMPLOYEE_LIST_SHEET_HINTS)
    parsed = parse_employee_list(read_sheet_grid(path, sheet))
    routing, routing_issues = _read_routing(acb_path, non_acb_path)
    return _build_preview(f"{Path(path).name}/{sheet}", store, parsed, routing, routing_issues)


def preview_import_from_payroll_pair(payroll_path: Path, store: MasterStore, payroll_sheet: str,
                                     acb_path: Path | None = None, non_acb_path: Path | None = None,
                                     column_overrides: dict[str, int] | None = None) -> MasterImportPreview:
    """Nạp từ cặp (Bảng lương HLCK + File NH ACB/Thông thường). Sheet lương do người dùng chọn."""
    parsed = parse_payroll_identities(read_sheet_grid(payroll_path, payroll_sheet), column_overrides)
    routing, routing_issues = _read_routing(acb_path, non_acb_path)
    return _build_preview(f"{Path(payroll_path).name}/{payroll_sheet}", store, parsed, routing, routing_issues)


def preview_sync_bank_routing(store: MasterStore, acb_path: Path | None = None,
                              non_acb_path: Path | None = None) -> MasterImportPreview:
    """Chỉ đồng bộ ``target_bank_type`` + ``bank_code`` cho Master hiện có từ các file NH."""
    routing, routing_issues = _read_routing(acb_path, non_acb_path)
    return _build_preview("bank_routing", store, None, routing, routing_issues)


def commit_master_import(preview: MasterImportPreview, store: MasterStore, actor: str, reason: str) -> UpsertSummary:
    """Ghi Master sau khi người dùng đã xem Preview. Còn BLOCKER → từ chối ghi."""
    allowed, reasons = preview.can_commit()
    if not allowed:
        raise MasterWorkflowError(
            tr("directory.err.commit_blocked", count=len(reasons), sample=", ".join(reasons[:5])),
        )
    return store.upsert_many(preview.to_write, actor=actor, reason=f"{reason} [{preview.source_label}]")


def import_master_from_excel(path: Path, store: MasterStore, actor: str, sheet_name: str | None = None,
                             acb_path: Path | None = None,
                             non_acb_path: Path | None = None) -> tuple[MasterImportPreview, UpsertSummary | None]:
    """Tiện ích theo ``docs/PLAN.md``: preview rồi commit nếu không có BLOCKER (ngược lại trả ``None``)."""
    preview = preview_import_from_employee_list(path, store, sheet_name, acb_path, non_acb_path)
    if not preview.can_commit()[0]:
        return preview, None
    return preview, commit_master_import(preview, store, actor, "import_master_from_excel")


def sync_bank_routing_from_templates(store: MasterStore, actor: str, acb_path: Path | None = None,
                                     non_acb_path: Path | None = None) -> tuple[MasterImportPreview, UpsertSummary | None]:
    preview = preview_sync_bank_routing(store, acb_path, non_acb_path)
    if not preview.can_commit()[0]:
        return preview, None
    return preview, commit_master_import(preview, store, actor, "sync_bank_routing_from_templates")


# ----------------------------------------------------------------------------- Facade Tab 3 (GUI → workflows)
from core.paths import BACKUP_DIR, MASTER_DB_PATH  # noqa: E402
from workflows.master_directory import (  # noqa: E402, F401
    DirectorySummary,
    DirectoryValidationError,
    EmployeeFormData,
    FieldChange,
    HistoryRecord,
    display_employee_name,
    filter_directory_employees,
    list_change_history,
    list_directory_employees,
    list_excel_sheet_names,
    save_directory_employee,
    set_directory_employee_active,
    suggest_transfer_name,
    validate_employee_form,
)


def preview_sync_employee_list(
    path: Path,
    sheet_name: str | None = None,
    acb_path: Path | None = None,
    non_acb_path: Path | None = None,
    db_path: Path = MASTER_DB_PATH,
    backup_dir: Path = BACKUP_DIR,
) -> MasterImportPreview:
    """Facade cho Tab 3: xem trước đồng bộ từ sheet Danh sách CNV."""
    return preview_import_from_employee_list(
        Path(path), MasterStore(db_path, backup_dir), sheet_name or None, acb_path, non_acb_path,
    )


def preview_sync_payroll_pair(
    payroll_path: Path,
    payroll_sheet: str,
    acb_path: Path | None = None,
    non_acb_path: Path | None = None,
    db_path: Path = MASTER_DB_PATH,
    backup_dir: Path = BACKUP_DIR,
) -> MasterImportPreview:
    """Facade cho Tab 3: xem trước đồng bộ từ cặp Bảng lương + File ngân hàng."""
    return preview_import_from_payroll_pair(
        Path(payroll_path), MasterStore(db_path, backup_dir), payroll_sheet, acb_path, non_acb_path,
    )


def commit_sync_preview(
    preview: MasterImportPreview,
    actor: str = "user",
    reason: str = "sync_from_excel",
    db_path: Path = MASTER_DB_PATH,
    backup_dir: Path = BACKUP_DIR,
) -> UpsertSummary:
    """Facade cho Tab 3: lưu kết quả đồng bộ sau khi người dùng xác nhận (tự backup DB)."""
    return commit_master_import(preview, MasterStore(db_path, backup_dir), actor=actor, reason=reason)
