"""Điều phối luồng Chi hộ lương & Tạm ứng: Analyze → Preview/Resolve → Execute (``WritePolicy.NEW_FILE``).

- ``analyze``: CHỈ ĐỌC file nguồn + file NH + Master → ``BankAnalysis`` (chưa có lựa chọn nào điền sẵn).
- ``resolve_exception`` / ``bulk_resolve``: ghi nhận lựa chọn TƯỜNG MINH của người dùng.
- ``execute``: Safety Gate → backup Master → mỗi file NH: backup + copy + COM ghi + hậu kiểm diff 100%
  → báo cáo đối chiếu. Một file lỗi → xóa TẤT CẢ file xuất của lần chạy (không để bộ file dở dang).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from core.bank_session import LINE_SKIP, BankSession, BankTarget, TextSyncOptions, line_status
from core.excel_reader import read_sheet_grid
from core.excel_com_writer import WriteExecutionResult, execute_write_plan
from core.file_guard import file_sha256
from core.i18n_catalog import get_active_language, tr
from core.layout_detector import LayoutDetectionResult, detect_bank_target_layout, detect_source_layout
from core.logger import get_logger
from core.master_store import MasterStore
from core.models import BankType, DisbursementMode, ExceptionCode, ReconciliationSession
from core.output_reconcile import target_expected_output_total
from core.paths import BACKUP_DIR, DATA_DIR, MASTER_DB_PATH
from core.reconciler import reconcile_disbursement
from core.record_extractor import detect_period, extract_bank_rows, extract_source_records, scan_source_totals
from core.reporter import export_reconciliation_report
from core.safety import (
    GateResult,
    bulk_resolve as _bulk_resolve,
    can_execute,
    reset_exception as _reset_exception,
    resolve_exception as _resolve,
)
from core.sheet_selector import SheetCandidate, protected_sheet_names, rank_bank_sheets, rank_source_sheets
from core.template_store import TemplateStore
from core.verifier import VerificationError, VerificationReport, verify_new_bank_file
from core.write_guards import unlink_with_retry
from workflows.bank_mapping import (
    ColumnChoice,
    FieldMappingInfo,
    KIND_BANK,
    KIND_SOURCE,
    MappingInspection,
    inspect_file_mapping,
    save_mapping_profile,
    suggest_bank_sheets,
)

_log = get_logger(__name__)

DEFAULT_OUTPUT_DIR = DATA_DIR / "output"
_MODE_TAG = {DisbursementMode.MONTHLY_SALARY: "LUONG", DisbursementMode.SALARY_ADVANCE: "TAMUNG"}


class BankWorkflowError(Exception):
    """Không thể phân tích (thiếu sheet/kỳ lương) hoặc thực thi."""


class SafetyGateError(BankWorkflowError):
    def __init__(self, gate: GateResult) -> None:
        lang = get_active_language()
        super().__init__(tr("safety.gate_blocked", lang, reasons="; ".join(gate.messages(lang))))
        self.gate = gate


@dataclass(slots=True)
class BankFileInput:
    path: Path
    bank_type: BankType | None = None  # None → tự nhận diện (có cột Mã NH = Thông thường)
    sheet_name: str | None = None
    overrides: dict[str, int] | None = None


@dataclass(slots=True)
class AnalyzeRequest:
    source_path: Path
    mode: DisbursementMode
    bank_files: list[BankFileInput]
    period: tuple[int, int] | None = None  # None → lấy theo tiêu đề file nguồn
    source_sheet: str | None = None  # None → gợi ý sheet sạch nhất
    source_overrides: dict[str, int] | None = None
    options: TextSyncOptions = field(default_factory=TextSyncOptions)
    output_dir: Path = DEFAULT_OUTPUT_DIR
    template_store: TemplateStore | None = None


@dataclass(slots=True)
class BankAnalysis:
    bank_session: BankSession
    source_layout: LayoutDetectionResult
    source_candidates: list[SheetCandidate]
    bank_layouts: dict[str, LayoutDetectionResult]

    @property
    def session(self) -> ReconciliationSession:
        return self.bank_session.session


@dataclass(slots=True)
class DisbursementResult:
    outputs: dict[str, Path]
    writes: dict[str, WriteExecutionResult]
    verifications: dict[str, VerificationReport]
    report_path: Path
    master_backup: Path | None = None


def suggest_source_sheets(path: Path, mode: DisbursementMode,
                          store: TemplateStore | None = None) -> list[SheetCandidate]:
    return rank_source_sheets(path, mode, store)


def _load_target(item: BankFileInput, counters: Counter[BankType], output_dir: Path, tag: str,
                 store: TemplateStore | None) -> BankTarget:
    path = Path(item.path)
    sha = file_sha256(path)
    sheet = item.sheet_name
    if sheet is None:
        usable = [c for c in rank_bank_sheets(path, store) if c.usable]
        if not usable:
            raise BankWorkflowError(tr("bank.err.no_bank_sheet", file=path.name))
        sheet = usable[0].sheet_name
    grid = read_sheet_grid(path, sheet)
    layout = detect_bank_target_layout(grid, store, item.overrides, item.bank_type)
    bank_type = item.bank_type or layout.bank_type or BankType.ACB
    rows, issues = extract_bank_rows(grid, layout, bank_type, path)
    layout.warnings.extend(f"{issue.code}:R{issue.row_index}:{issue.detail}" for issue in issues)
    counters[bank_type] += 1
    target_id = f"{bank_type.value}-{counters[bank_type]}"
    output = output_dir / f"{path.stem}__{tag}_{datetime.now():%Y%m%d_%H%M%S}_{target_id}{path.suffix}"
    return BankTarget(
        target_id, bank_type, path, grid.sheet_name, layout, rows, protected_sheet_names(path), output,
        source_sha256=sha, issues=list(issues),
    )


def analyze(request: AnalyzeRequest, master: MasterStore | None) -> BankAnalysis:
    """Phân tích CHỈ ĐỌC — không ghi bất kỳ file nào."""
    store = request.template_store
    source_path = Path(request.source_path)
    source_sha = file_sha256(source_path)
    candidates = rank_source_sheets(source_path, request.mode, store)
    sheet = request.source_sheet or next((c.sheet_name for c in candidates if c.usable), None)
    if sheet is None:
        raise BankWorkflowError(tr("bank.err.no_source_sheet", file=source_path.name))
    grid = read_sheet_grid(source_path, sheet)
    layout = detect_source_layout(grid, store, request.source_overrides)
    records, issues = extract_source_records(grid, layout)
    source_totals = scan_source_totals(grid, layout, records)
    source_period = detect_period(grid)
    period = request.period or source_period
    if period is None:
        raise BankWorkflowError(tr("bank.err.no_period"))
    tag = f"{_MODE_TAG[request.mode]}_{period[0]:02d}{period[1]}"
    counters: Counter[BankType] = Counter()
    targets = [_load_target(item, counters, Path(request.output_dir), tag, store) for item in request.bank_files]
    label = f"{source_path.name}/{grid.sheet_name}"
    target_issues = {t.target_id: [i for i in t.issues] for t in targets}  # type: ignore[misc]
    bs = reconcile_disbursement(
        records, master, targets, request.mode, period, request.options, issues, label,
        source_period, target_issues=target_issues, source_totals=source_totals,
    )
    bs.source_path = source_path
    bs.source_sha256 = source_sha
    return BankAnalysis(bs, layout, candidates, {t.target_id: t.layout for t in targets})


def resolve_exception(analysis: BankAnalysis, exception_id: str, action: str) -> GateResult:
    _resolve(analysis.bank_session, exception_id, action)
    return can_execute(analysis.bank_session)


def reset_exception(analysis: BankAnalysis, exception_id: str) -> GateResult:
    """Đưa ngoại lệ về trạng thái chưa chọn (khi người dùng đưa dropdown về '— Chọn phương án —')."""
    _reset_exception(analysis.bank_session, exception_id)
    return can_execute(analysis.bank_session)


def bulk_resolve(analysis: BankAnalysis, code: ExceptionCode | str, explicit_action: str | None,
                 confirmed: bool, only_unresolved: bool = True) -> GateResult:
    _bulk_resolve(analysis.bank_session, code, explicit_action, confirmed=confirmed, only_unresolved=only_unresolved)
    return can_execute(analysis.bank_session)


def check_can_execute(analysis: BankAnalysis, check_file_locks: bool = True) -> GateResult:
    return can_execute(analysis.bank_session, check_file_locks=check_file_locks)


def analyze_with_defaults(request: AnalyzeRequest) -> BankAnalysis:
    """Facade cho GUI: tự mở ``MasterStore`` & ``TemplateStore`` mặc định ở tầng workflow."""
    req = AnalyzeRequest(
        request.source_path, request.mode, list(request.bank_files), request.period,
        request.source_sheet, request.source_overrides, request.options, request.output_dir,
        request.template_store or TemplateStore(),
    )
    master = MasterStore(MASTER_DB_PATH, BACKUP_DIR)
    return analyze(req, master)


def execute(analysis: BankAnalysis, master: MasterStore | None, backup_dir: Path | None = None,
            report_dir: Path | None = None,
            on_stage: Callable[[str], None] | None = None) -> DisbursementResult:
    """Ghi file NH mới sau khi Safety Gate cho phép. Mọi lỗi → không để lại file xuất hay báo cáo dở dang."""
    bs = analysis.bank_session
    gate = can_execute(bs)
    if not gate.allowed:
        raise SafetyGateError(gate)
    bdir = Path(backup_dir) if backup_dir is not None else (BACKUP_DIR / "bank")
    master_backup = master.backup_db(bdir) if master is not None else None
    outputs: dict[str, Path] = {}
    writes: dict[str, WriteExecutionResult] = {}
    verifications: dict[str, VerificationReport] = {}
    first_output = next(iter(bs.session.plans.values())).target_output_path
    folder = Path(report_dir) if report_dir else Path(first_output).parent
    s = bs.session
    report_path = (
        folder
        / f"BaoCao_DoiChieu_{_MODE_TAG[s.mode]}_{s.period_month:02d}{s.period_year}_"
          f"{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    )
    try:
        for target_id, plan in bs.session.plans.items():
            if not plan.ops:
                continue
            res = execute_write_plan(plan, bdir, on_stage=on_stage)
            assert isinstance(res, WriteExecutionResult)
            writes[target_id] = res
            outputs[target_id] = res.output_path
            if on_stage is not None:
                on_stage("verify")
            target = bs.targets[target_id]
            last_hdr = target.layout.header_row + max(1, target.layout.header_depth) - 1
            report = verify_new_bank_file(
                res.backup_path,
                res.output_path,
                plan,
                amount_col=target.layout.col("amount"),
                header_row=last_hdr,
                target_sheet=target.sheet_name,
                expected_output_total=target_expected_output_total(bs, target_id),
            )
            verifications[target_id] = report
            if not report.ok:
                raise VerificationError(report)
        export_reconciliation_report(bs, report_path, gate, outputs, lang=get_active_language())
    except BaseException as original:
        to_clean = [*outputs.values(), report_path]
        for path in to_clean:
            unlink_with_retry(Path(path))
        _log.error("Thực thi chi hộ thất bại → đã dọn %d file xuất/báo cáo của lần chạy", len(to_clean))
        raise original from None
    _log.info("Hoàn tất chi hộ %s: %d file, báo cáo %s", s.mode.value, len(outputs), report_path.name)
    return DisbursementResult(outputs, writes, verifications, report_path, master_backup)


def execute_with_defaults(analysis: BankAnalysis, backup_dir: Path | None = None,
                          report_dir: Path | None = None,
                          on_stage: Callable[[str], None] | None = None) -> DisbursementResult:
    """Facade cho GUI: tự mở ``MasterStore`` để backup DB rồi thực thi ghi file NH mới."""
    master = MasterStore(MASTER_DB_PATH, BACKUP_DIR)
    return execute(analysis, master, backup_dir=backup_dir, report_dir=report_dir, on_stage=on_stage)


def has_nonzero_old_amount(value: Any) -> bool:
    """True nếu ô số tiền cũ trên file NH đích không rỗng và ≠ 0."""
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)) != 0
    text = str(value).strip().replace(",", "").replace(".", "")
    if not text:
        return False
    try:
        return Decimal(text) != 0
    except Exception:  # noqa: BLE001
        return True


def expected_output_amount_for_ui(analysis: BankAnalysis) -> tuple[Decimal, Decimal]:
    """Trả ``(tổng_tiền_thực_tế_file_xuất, tổng_tiền_cũ_X5_giữ_lại)`` để hiển thị trên Preview Tab 1."""
    bs = analysis.bank_session
    planned = bs.session.total_planned_write_amount
    actual = sum((target_expected_output_total(bs, tid) for tid in bs.targets), Decimal(0))
    return actual, actual - planned


def preview_rows_for_ui(analysis: BankAnalysis, vni_preview: bool = True) -> tuple[list[dict[str, Any]], int]:
    """Chuẩn bị dữ liệu dòng Preview cho Tab 1 + đếm dòng bị 'Bỏ qua' nhưng file NH còn số tiền cũ."""
    bs = analysis.bank_session
    rows: list[dict[str, Any]] = []
    old_amount_warnings = 0
    for idx, line in enumerate(bs.lines, start=1):
        status = line_status(bs, line)
        codes = [bs.exception(eid).code.value for eid in line.exception_ids]
        old_val = line.target_row.current_amount if line.target_row is not None else None
        warn_old = status == LINE_SKIP and has_nonzero_old_amount(old_val)
        if warn_old:
            old_amount_warnings += 1
        rows.append({
            "stt": idx,
            "employee_id": line.record.employee_id,
            "name": line.record.normalized_name_unicode if vni_preview else line.record.raw_name,
            "account": line.account,
            "amount": line.record.amount if line.record.amount is not None else line.record.raw_amount,
            "target": line.target_id or "",
            "status": status,
            "codes": ", ".join(dict.fromkeys(codes)),
            "old_amount": old_val,
            "warn_old_amount": warn_old,
            "_row_tone": "warning" if warn_old else "",
        })
    for eid, (_target_id, target_row) in bs.x5_rows.items():
        item = bs.exception(eid)
        if item.selected_action in ("SKIP", "KEEP") and has_nonzero_old_amount(target_row.current_amount):
            old_amount_warnings += 1
    return rows, old_amount_warnings
