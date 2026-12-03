"""Tiện ích an toàn file (không phụ thuộc Excel): SHA-256, backup có kiểm chứng, tách file đang mở vs chỉ đọc."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
from datetime import datetime
from pathlib import Path

from core.i18n_catalog import tr
from core.logger import get_logger

_log = get_logger(__name__)
_CHUNK = 1024 * 1024
_WIN_SHARING_ERRORS = frozenset({32, 33})  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION


class FileGuardError(Exception):
    """Backup không khớp nội dung hoặc file không truy cập được."""


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def is_file_readonly(path: Path) -> bool:
    """``True`` nếu file tồn tại và đang mang thuộc tính chỉ đọc (Read-only)."""
    target = Path(path)
    if not target.exists():
        return False
    try:
        st = target.stat()
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    readonly_flag = getattr(stat, "FILE_ATTRIBUTE_READONLY", 0)
    if readonly_flag and (attrs & readonly_flag):
        return True
    return not bool(st.st_mode & stat.S_IWRITE)


def ensure_writable_copy(path: Path) -> None:
    """Gỡ thuộc tính chỉ đọc trên bản sao mới (không bao giờ gọi lên file mẫu gốc)."""
    target = Path(path)
    if target.exists():
        try:
            os.chmod(target, target.stat().st_mode | stat.S_IWRITE)
        except OSError:
            pass


def _has_excel_owner_file(path: Path) -> bool:
    owner_candidates = {path.with_name("~$" + path.name), path.with_name("~$" + path.name[2:])}
    return any(candidate.exists() for candidate in owner_candidates if candidate != path)


def _win32_is_shared_locked(path: Path) -> bool | None:
    """Trên Windows: thử mở ``GENERIC_READ`` độc quyền (share=0) để phân biệt đang mở vs Read-only."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        generic_read = 0x80000000
        open_existing = 3
        file_attr_normal = 0x80
        invalid_handle = ctypes.c_void_p(-1).value
        handle = kernel32.CreateFileW(str(path), generic_read, 0, None, open_existing, file_attr_normal, None)
        if handle == invalid_handle:
            err = kernel32.GetLastError()
            return err in _WIN_SHARING_ERRORS
        kernel32.CloseHandle(handle)
        return False
    except Exception:  # noqa: BLE001
        return None


def is_file_locked(path: Path) -> bool:
    """``True`` CHỈ khi file đang bị chương trình khác (thường là Excel) mở/khóa (A-24).

    File mang thuộc tính chỉ đọc (Read-only) nhưng KHÔNG mở trong Excel trả về ``False`` — dùng
    ``is_file_readonly()`` để kiểm tra riêng khi cần ghi tại chỗ.
    """
    target = Path(path)
    if not target.exists():
        return False
    if _has_excel_owner_file(target):
        return True
    if is_file_readonly(target):
        win_locked = _win32_is_shared_locked(target)
        if win_locked is not None:
            return win_locked
        try:
            with target.open("rb"):
                return False
        except PermissionError as exc:
            return getattr(exc, "winerror", None) in _WIN_SHARING_ERRORS
        except OSError:
            return False
    try:
        with target.open("r+b"):
            return False
    except PermissionError as exc:
        winerr = getattr(exc, "winerror", None)
        if winerr is not None:
            return winerr in _WIN_SHARING_ERRORS
        return True
    except OSError:
        return True


def _backup_target(source: Path, backup_dir: Path, tag: str, precise: bool) -> Path:
    suffix = f"_{tag}" if tag else ""
    stamp_format = "%Y%m%d_%H%M%S_%f" if precise else "%Y%m%d_%H%M%S"
    target = backup_dir / f"{source.stem}{suffix}_{datetime.now():{stamp_format}}{source.suffix}"
    counter = 2
    base = target
    while target.exists():  # Hai lần chạy trong cùng 1 giây → thêm số thứ tự, không bao giờ ghi đè backup
        target = base.with_name(f"{base.stem}_{counter}{base.suffix}")
        counter += 1
    return target


def backup_file(path: Path, backup_dir: Path, tag: str = "", precise: bool = True) -> Path:
    """Sao lưu có dấu thời gian, GIỮ NGUYÊN phần mở rộng gốc, xác minh SHA-256 trùng khớp.

    ``precise=False`` → tên đúng chuẩn ``<STEM>_YYYYMMDD_HHMMSS.<ext>`` (luồng ``IN_PLACE_ATOMIC``).
    """
    source = Path(path)
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = _backup_target(source, backup_dir, tag, precise)
    shutil.copy2(source, target)
    ensure_writable_copy(target)
    if file_sha256(source) != file_sha256(target):
        target.unlink(missing_ok=True)
        raise FileGuardError(tr("file_guard.err.backup_mismatch", name=source.name))
    _log.info("Đã backup %s → %s", source.name, target)
    return target
