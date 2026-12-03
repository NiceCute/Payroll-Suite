"""Tầng điều phối Tab 4 — Báo cáo đối chiếu, quản lý & khôi phục bản sao lưu, dọn bản sao lưu cũ.

Quy tắc an toàn bất khả xâm phạm:
- ``backup_retention_days`` luôn khóa tối thiểu ``7`` ngày (không bao giờ xóa bản sao lưu mới hơn 7 ngày).
- Luôn giữ lại **ít nhất 1 bản sao lưu gần nhất của mỗi file gốc**, bất kể tuổi tệp.
- Khôi phục bản sao lưu bắt buộc kiểm tra toàn vẹn trước khi chạm đích, chặn nếu file đích đang mở,
  tạo bản sao lưu dự phòng của file đích (nếu đang tồn tại), ghi nguyên tử và xác minh ``SHA-256``.
- Mọi hành động xóa/khôi phục đều bắt buộc ``confirmed=True``.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from core.file_guard import backup_file, file_sha256, is_file_locked, is_file_readonly
from core.i18n_catalog import tr
from core.logger import get_logger
from core.master_store import MasterStore
from core.paths import BACKUP_DIR, DATA_DIR, LOG_DIR, MASTER_DB_PATH
from core.write_guards import clear_inprogress_marker, read_inprogress_marker
from workflows.backup_integrity import (
    CATEGORY_BANK,
    CATEGORY_DIRECTORY_DB,
    CATEGORY_OTHER,
    CATEGORY_TIMESHEET,
    classify_backup,
    parse_backup_timestamp,
    safe_age_days,
    verify_backup_integrity,
)

__all__ = [
    "CATEGORY_BANK", "CATEGORY_DIRECTORY_DB", "CATEGORY_OTHER", "CATEGORY_TIMESHEET",
    "DEFAULT_OUTPUT_DIR", "MIN_BACKUP_RETENTION_DAYS", "BackupFileItem", "CleanupPlan",
    "CleanupResult", "ReportFileItem", "ReportsBackupError", "RestoreResult",
    "default_backup_dir", "default_log_dir", "default_master_db_path", "default_output_dir",
    "effective_retention_days", "execute_backup_cleanup", "get_incomplete_write_marker",
    "clear_incomplete_write_marker", "list_backups", "list_recent_reports",
    "plan_backup_cleanup", "restore_backup", "verify_backup_integrity",
]

_log = get_logger(__name__)
MIN_BACKUP_RETENTION_DAYS = 7
DEFAULT_OUTPUT_DIR = DATA_DIR / "output"
_MAX_REPORT_SCAN_DEPTH = 3


class ReportsBackupError(Exception):
    """Lỗi thao tác báo cáo / sao lưu / khôi phục (có thể kèm khóa i18n)."""

    def __init__(self, message: str, error_key: str = "", params: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.error_key = error_key
        self.params = dict(params or {})


@dataclass(frozen=True, slots=True)
class ReportFileItem:
    path: Path
    name: str
    relative_dir: str
    modified_at: datetime
    size_bytes: int


@dataclass(frozen=True, slots=True)
class BackupFileItem:
    path: Path
    name: str
    source_name: str
    source_stem: str
    source_ext: str
    group_key: str
    category: str
    backup_time: datetime
    mtime: datetime
    size_bytes: int
    age_days: float
    restore_target_hint: Path | None = None


@dataclass(frozen=True, slots=True)
class CleanupPlan:
    backup_dir: Path
    requested_days: int
    effective_days: int
    deletable: tuple[BackupFileItem, ...]
    kept_recent_count: int
    kept_latest_guard_count: int
    total_bytes_to_free: int


@dataclass(frozen=True, slots=True)
class CleanupResult:
    deleted_paths: tuple[Path, ...]
    failed_paths: tuple[tuple[Path, str], ...]
    freed_bytes: int


@dataclass(frozen=True, slots=True)
class RestoreResult:
    backup_path: Path
    destination_path: Path
    pre_restore_backup: Path | None
    sha256: str


# ------------------------------------------------------------------ Đường dẫn chuẩn cho GUI
def default_output_dir() -> Path:
    return DEFAULT_OUTPUT_DIR


def default_backup_dir() -> Path:
    return BACKUP_DIR


def default_log_dir() -> Path:
    return LOG_DIR


def default_master_db_path() -> Path:
    return MASTER_DB_PATH


def get_incomplete_write_marker(backup_dir: Path = BACKUP_DIR) -> dict[str, str] | None:
    """A-26: Kiểm tra xem có dấu giao dịch ghi tại chỗ dở dang ``.inprogress.json`` còn sót không."""
    return read_inprogress_marker(backup_dir)


def clear_incomplete_write_marker(backup_dir: Path = BACKUP_DIR) -> None:
    """A-26: Xóa dấu giao dịch dở dang sau khi người dùng đã kiểm tra/xác nhận."""
    clear_inprogress_marker(backup_dir)


def effective_retention_days(requested_days: int) -> int:
    return max(MIN_BACKUP_RETENTION_DAYS, int(requested_days))


# ------------------------------------------------------------------ Liệt kê báo cáo & sao lưu
def _is_temp_name(name: str) -> bool:
    return name.startswith("~$") or name.startswith(".")


def _is_report_workbook(path: Path) -> bool:
    if path.suffix.lower() != ".xlsx" or _is_temp_name(path.name):
        return False
    lower = path.stem.lower()
    return lower.startswith(("baocao", "bao_cao", "report")) or "doichieu" in lower


def list_recent_reports(output_dir: Path = DEFAULT_OUTPUT_DIR, limit: int = 200) -> list[ReportFileItem]:
    """Liệt kê các báo cáo đối chiếu ``.xlsx`` gần đây (mới nhất trước)."""
    root = Path(output_dir)
    if not root.is_dir():
        return []
    items: list[ReportFileItem] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        depth = 0 if rel == Path(".") else len(rel.parts)
        dirnames[:] = [] if depth >= _MAX_REPORT_SCAN_DEPTH else [d for d in dirnames if not d.startswith(".")]
        rel_label = "" if rel == Path(".") else str(rel).replace("\\", "/")
        for fname in filenames:
            path = Path(dirpath) / fname
            if not _is_report_workbook(path):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            items.append(ReportFileItem(path, fname, rel_label, datetime.fromtimestamp(stat.st_mtime), stat.st_size))
    items.sort(key=lambda item: (item.modified_at, item.name), reverse=True)
    return items[:max(1, limit)]


def list_backups(
    backup_dir: Path = BACKUP_DIR,
    master_db_path: Path = MASTER_DB_PATH,
    *,
    now: datetime | None = None,
) -> list[BackupFileItem]:
    """Liệt kê tất cả bản sao lưu theo thứ tự mới nhất trước, gắn kèm file gốc tương ứng."""
    root = Path(backup_dir)
    if not root.is_dir():
        return []
    ref_now = now or datetime.now()
    items: list[BackupFileItem] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        rel = Path(dirpath).relative_to(root)
        rel_dir = "" if rel == Path(".") else str(rel).replace("\\", "/")
        for fname in filenames:
            if _is_temp_name(fname):
                continue
            path = Path(dirpath) / fname
            try:
                stat = path.stat()
            except OSError:
                continue
            mtime = datetime.fromtimestamp(stat.st_mtime)
            source_stem, parsed_ts = parse_backup_timestamp(path.stem)
            ext = path.suffix
            category = classify_backup(rel_dir, source_stem, ext)
            group_key = (
                "directory_db/master.db"
                if category == CATEGORY_DIRECTORY_DB
                else f"{rel_dir.lower()}/{source_stem.lower()}{ext.lower()}"
            )
            items.append(BackupFileItem(
                path=path, name=fname, source_name=f"{source_stem}{ext}", source_stem=source_stem,
                source_ext=ext, group_key=group_key, category=category, backup_time=parsed_ts or mtime,
                mtime=mtime, size_bytes=stat.st_size, age_days=safe_age_days(parsed_ts, mtime, ref_now),
                restore_target_hint=Path(master_db_path) if category == CATEGORY_DIRECTORY_DB else None,
            ))
    items.sort(key=lambda item: (item.backup_time, item.mtime, item.name), reverse=True)
    return items


# ------------------------------------------------------------------ Khôi phục & Dọn sao lưu cũ
def restore_backup(
    backup_path: Path,
    destination: Path,
    *,
    confirmed: bool = False,
    safety_backup_dir: Path | None = None,
) -> RestoreResult:
    """Khôi phục bản sao lưu sang ``destination``: kiểm toàn vẹn → backup file đích → ghi nguyên tử → kiểm SHA-256."""
    if not confirmed:
        raise ReportsBackupError(tr("reports.err.not_confirmed"), "reports.err.not_confirmed")
    src, dst = Path(backup_path), Path(destination)
    if src.suffix.lower() != dst.suffix.lower():
        params = {"src_ext": src.suffix or "?", "dst_ext": dst.suffix or "?"}
        raise ReportsBackupError(tr("reports.err.ext_mismatch", **params), "reports.err.ext_mismatch", params)
    ok, reason_key = verify_backup_integrity(src)
    if not ok:
        raise ReportsBackupError(tr(reason_key), reason_key, {"name": src.name})
    if dst.exists() and dst.resolve() == src.resolve():
        raise ReportsBackupError(tr("reports.err.same_path"), "reports.err.same_path")
    if dst.exists() and is_file_locked(dst):
        raise ReportsBackupError(tr("reports.err.dest_locked", name=dst.name), "reports.err.dest_locked", {"name": dst.name})
    if dst.exists() and is_file_readonly(dst):
        raise ReportsBackupError(tr("reports.err.dest_readonly", name=dst.name), "reports.err.dest_readonly", {"name": dst.name})

    pre_backup: Path | None = None
    safe_dir = Path(safety_backup_dir) if safety_backup_dir else src.parent
    if dst.exists():
        if dst.suffix.lower() == ".db":
            try:
                pre_backup = MasterStore(dst, safe_dir).backup_db(safe_dir)
            except Exception:  # noqa: BLE001 — nếu DB hiện tại hỏng vẫn chép thô giữ bằng chứng
                pre_backup = backup_file(dst, safe_dir, tag="pre_restore")
        else:
            pre_backup = backup_file(dst, safe_dir, tag="pre_restore")

    dst.parent.mkdir(parents=True, exist_ok=True)
    source_sha = file_sha256(src)
    fd, tmp_name = tempfile.mkstemp(prefix=".restore_", suffix=dst.suffix, dir=dst.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copy2(src, tmp_path)
        if file_sha256(tmp_path) != source_sha:
            raise ReportsBackupError(tr("reports.err.verify_failed"), "reports.err.verify_failed")
        os.replace(tmp_path, dst)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    final_sha = file_sha256(dst)
    if final_sha != source_sha:
        raise ReportsBackupError(tr("reports.err.verify_failed"), "reports.err.verify_failed")
    _log.info("Đã khôi phục %s → %s (dự phòng: %s)", src.name, dst, pre_backup)
    return RestoreResult(src, dst, pre_backup, final_sha)


def plan_backup_cleanup(
    backup_dir: Path = BACKUP_DIR,
    retention_days: int = 30,
    *,
    now: datetime | None = None,
) -> CleanupPlan:
    """Lập kế hoạch dọn bản sao lưu cũ: bảo vệ tuyệt đối dưới 7 ngày và ít nhất 1 bản gần nhất mỗi file gốc."""
    ref_now = now or datetime.now()
    eff_days = effective_retention_days(retention_days)
    grouped: dict[str, list[BackupFileItem]] = defaultdict(list)
    for item in list_backups(backup_dir=backup_dir, now=ref_now):
        grouped[item.group_key].append(item)

    deletable: list[BackupFileItem] = []
    kept_latest = kept_recent = 0
    for group_items in grouped.values():
        group_items.sort(
            key=lambda b: (b.backup_time if b.backup_time <= ref_now else b.mtime, b.mtime, b.name),
            reverse=True,
        )
        kept_latest += 1  # phần tử 0 (gần nhất) luôn được bảo vệ tuyệt đối
        for older in group_items[1:]:
            if older.age_days >= eff_days and older.age_days >= MIN_BACKUP_RETENTION_DAYS:
                deletable.append(older)
            else:
                kept_recent += 1

    deletable.sort(key=lambda b: (b.backup_time, b.name))
    return CleanupPlan(
        Path(backup_dir), int(retention_days), eff_days, tuple(deletable),
        kept_recent, kept_latest, sum(item.size_bytes for item in deletable),
    )


def execute_backup_cleanup(
    plan: CleanupPlan,
    *,
    confirmed: bool = False,
    now: datetime | None = None,
) -> CleanupResult:
    """Thực thi xóa các bản sao lưu cũ trong ``plan`` sau khi xác minh lại toàn bộ quy tắc an toàn."""
    if not confirmed:
        raise ReportsBackupError(tr("reports.err.not_confirmed"), "reports.err.not_confirmed")
    rechecked = plan_backup_cleanup(plan.backup_dir, plan.effective_days, now=now)
    allowed = {item.path.resolve() for item in rechecked.deletable}
    deleted: list[Path] = []
    failed: list[tuple[Path, str]] = []
    freed = 0
    for item in plan.deletable:
        if item.path.resolve() not in allowed:
            continue
        try:
            item.path.unlink()
            deleted.append(item.path)
            freed += item.size_bytes
        except OSError as exc:
            failed.append((item.path, str(exc)))
    _log.info("Dọn bản sao lưu cũ: đã xóa %d tệp (%d bytes), giữ %d bản gần nhất",
              len(deleted), freed, rechecked.kept_latest_guard_count)
    return CleanupResult(tuple(deleted), tuple(failed), freed)
