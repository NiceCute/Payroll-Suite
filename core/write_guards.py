"""Chốt chặn CHỈ ĐỌC / KIỂM TRA / DỌN DẸP & dấu giao dịch hỗ trợ ``excel_com_writer`` & ``verifier``.

TUYỆT ĐỐI KHÔNG ghi hay sửa nội dung file Excel tại module này (giữ nguyên luật duy nhất
``core/excel_com_writer.py`` được phép ghi Excel). Không import ``PySide6`` hay ``gui/``.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from core.file_guard import ensure_writable_copy, file_sha256, is_file_locked, is_file_readonly
from core.formula_snapshot import is_formula
from core.i18n_catalog import tr
from core.logger import get_logger
from core.models import WriteCellOp, WritePlan, WritePolicy
from core.normalize import NormalizationError, normalize_bank_account
from core.paths import BACKUP_DIR

_log = get_logger(__name__)

DANGEROUS_TEXT_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@")
INPROGRESS_FILENAME = ".inprogress.json"


def has_dangerous_text_prefix(value: Any) -> bool:
    """A-25: Chuỗi bắt đầu bằng ``=``, ``+``, ``-``, ``@`` có thể bị Excel diễn giải sai thành công thức."""
    return isinstance(value, str) and bool(value) and value.startswith(DANGEROUS_TEXT_PREFIXES)


def unlink_with_retry(path: Path | None, attempts: int = 5, delay: float = 0.2) -> bool:
    """Xóa file có thử lại khi Windows/Excel vừa nhả khóa chậm; không ném ngoại lệ ra ngoài."""
    if path is None:
        return True
    target = Path(path)
    total = max(1, int(attempts))
    for attempt in range(total):
        try:
            if target.exists():
                ensure_writable_copy(target)
            target.unlink(missing_ok=True)
            if not target.exists():
                return True
        except OSError as exc:
            _log.warning("Xóa file %s lần %d/%d gặp lỗi: %s", target, attempt + 1, total, exc)
        if attempt + 1 < total:
            time.sleep(delay)
    if target.exists():
        _log.critical("KHÔNG XÓA ĐƯỢC file dở dang sau %d lần thử: %s", total, target)
        return False
    return True


def verify_template_sha(path: Path, expected_sha256: str | None, error_cls: type[Exception]) -> str:
    """Đo SHA-256 hiện tại của file mẫu; nếu ``expected_sha256`` khác rỗng và lệch → ném ``error_cls``."""
    actual = file_sha256(path)
    if expected_sha256 and actual != expected_sha256:
        raise error_cls(tr("safety.template_changed", path=Path(path).name))
    return actual


def require_in_place_sha(path: Path, expected_sha256: str | None, error_cls: type[Exception]) -> str:
    """``IN_PLACE_ATOMIC`` bắt buộc có ``expected_source_sha256`` và phải khớp file hiện tại."""
    if not expected_sha256:
        raise error_cls(tr("safety.missing_source_sha", path=Path(path).name))
    actual = file_sha256(path)
    if actual != expected_sha256:
        raise error_cls(tr("safety.template_changed", path=Path(path).name))
    return actual


def check_new_file_preconditions(plan: WritePlan, error_cls: type[Exception]) -> tuple[Path, Path, str]:
    """Kiểm tra tiền điều kiện chỉ đọc cho ``WritePolicy.NEW_FILE`` (trả ``(template, output, sha_before)``)."""
    template, output = Path(plan.source_template_path), Path(plan.target_output_path)
    if plan.policy is not WritePolicy.NEW_FILE:
        raise error_cls(tr("writer.err.unsupported_policy", policy=plan.policy.value))
    if not template.is_file():
        raise error_cls(tr("safety.file_missing", path=str(template)))
    if output.exists():
        raise error_cls(tr("safety.output_exists", path=str(output)))
    if output.resolve() == template.resolve() or output.suffix.lower() != template.suffix.lower():
        raise error_cls(tr("writer.err.output_must_be_new"))
    if is_file_locked(template):
        raise error_cls(tr("safety.file_locked", path=template.name))
    sha_before = verify_template_sha(template, plan.expected_source_sha256, error_cls)
    for op in plan.ops:
        where = f"{op.sheet_name}!R{op.row}C{op.col}"
        if op.sheet_name in plan.protected_sheets:
            raise error_cls(tr("safety.protected_sheet", sheet=op.sheet_name))
        if has_dangerous_text_prefix(op.new_value):
            raise error_cls(tr("writer.err.dangerous_text", where=where))
    return template, output, sha_before


def check_in_place_preconditions(plan: WritePlan, error_cls: type[Exception]) -> Path:
    """Kiểm tra tiền điều kiện & whitelist vùng ghi cho ``WritePolicy.IN_PLACE_ATOMIC``."""
    target = Path(plan.target_output_path)
    if plan.policy is not WritePolicy.IN_PLACE_ATOMIC:
        raise error_cls(tr("writer.err.not_in_place", policy=plan.policy.value))
    if not target.is_file():
        raise error_cls(tr("safety.file_missing", path=str(target)))
    if Path(plan.source_template_path).resolve() != target.resolve():
        raise error_cls(tr("writer.err.in_place_same_file"))
    if not plan.allowed_zones:
        raise error_cls(tr("writer.err.missing_zones"))
    if is_file_locked(target):
        raise error_cls(tr("safety.file_locked", path=target.name))
    if is_file_readonly(target):
        raise error_cls(tr("safety.file_readonly", path=target.name))
    for op in plan.ops:
        where = f"{op.sheet_name}!R{op.row}C{op.col}"
        if op.sheet_name in plan.protected_sheets:
            raise error_cls(tr("safety.protected_sheet", sheet=op.sheet_name))
        zones = [zone for zone in plan.allowed_zones if zone.contains(op.sheet_name, op.row, op.col)]
        if not zones:
            raise error_cls(tr("writer.err.outside_zone", where=where))
        formula_zone = any(zone.allow_formula for zone in zones)
        if formula_zone and not is_formula(op.new_value):
            raise error_cls(tr("writer.err.formula_zone_only", where=where))
        if not formula_zone and has_dangerous_text_prefix(op.new_value):
            raise error_cls(tr("writer.err.dangerous_text", where=where))
    return target


def guard_before_open_for_write(
    path: Path,
    expected_sha256: str,
    error_cls: type[Exception],
    *,
    require_writable: bool = False,
) -> None:
    """Kiểm lại khóa file, thuộc tính chỉ đọc & SHA-256 sát thời điểm mở ghi."""
    target = Path(path)
    if is_file_locked(target):
        raise error_cls(tr("safety.file_locked", path=target.name))
    if require_writable and is_file_readonly(target):
        raise error_cls(tr("safety.file_readonly", path=target.name))
    if file_sha256(target) != expected_sha256:
        raise error_cls(tr("safety.template_changed", path=target.name))


def ensure_workbook_writable(workbook: Any, path: Path, error_cls: type[Exception]) -> None:
    """Từ chối ngay nếu Excel mở workbook ở chế độ ``ReadOnly``."""
    if bool(getattr(workbook, "ReadOnly", False)):
        raise error_cls(tr("safety.workbook_readonly", path=Path(path).name))


def verify_row_anchor(sheet: Any, op: WriteCellOp, error_cls: type[Exception]) -> None:
    """Neo định danh người nhận: kiểm ô Số tài khoản trên cùng dòng khớp ``op.anchor`` trước khi ghi."""
    if op.anchor is None:
        return
    anchor_col, expected_account = op.anchor
    cell: Any = None
    try:
        cell = sheet.Cells(op.row, anchor_col)
        raw_value = cell.Value2
    finally:
        cell = None
    try:
        actual_account = normalize_bank_account(raw_value)
    except NormalizationError:
        actual_account = repr(raw_value)
    if actual_account != expected_account:
        raise error_cls(tr(
            "safety.anchor_mismatch", sheet=op.sheet_name, row=op.row, col=anchor_col,
            actual=actual_account, expected=expected_account,
        ))


# ------------------------------------------------------------------ Nhật ký giao dịch dở dang (A-26)
def inprogress_marker_path(backup_dir: Path = BACKUP_DIR) -> Path:
    return Path(backup_dir) / INPROGRESS_FILENAME


def write_inprogress_marker(backup_dir: Path, target: Path, backup: Path, sha_before: str) -> Path:
    """Ghi dấu giao dịch đang chạy (nguyên tử) trước khi mở ghi tại chỗ."""
    marker = inprogress_marker_path(backup_dir)
    marker.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "target_path": str(Path(target)),
        "target_name": Path(target).name,
        "backup_path": str(Path(backup)),
        "backup_name": Path(backup).name,
        "sha256_before": sha_before,
        "started_at": datetime.now().isoformat(timespec="seconds"),
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".inprog_", suffix=".tmp", dir=marker.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp_name, marker)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return marker


def clear_inprogress_marker(backup_dir: Path = BACKUP_DIR) -> None:
    """Xóa dấu giao dịch khi hoàn tất hoặc đã khôi phục thành công."""
    unlink_with_retry(inprogress_marker_path(backup_dir), attempts=3, delay=0.1)


def read_inprogress_marker(backup_dir: Path = BACKUP_DIR) -> dict[str, str] | None:
    """Đọc dấu giao dịch còn sót sau sự cố (mất điện / tắt đột ngột). Không có → ``None``."""
    marker = inprogress_marker_path(backup_dir)
    if not marker.is_file():
        return None
    try:
        raw = json.loads(marker.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items()}
    except (OSError, ValueError):
        pass
    return {"marker_path": str(marker), "target_name": "?", "backup_name": "?"}
