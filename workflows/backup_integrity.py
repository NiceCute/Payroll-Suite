"""Phân tích tên bản sao lưu & kiểm tra toàn vẹn tệp (.db / .xlsx / .xls) cho Tab 4."""

from __future__ import annotations

import re
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

import xlrd

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP_MAGIC = b"PK\x03\x04"
_STRIP_SUFFIX_TAGS: tuple[str, ...] = ("_pre_restore", "_mau")
_BACKUP_NAME_RE = re.compile(
    r"^(?P<stem>.+?)_(?P<ymd>\d{8})_(?P<hms>\d{6})(?:_(?P<us>\d{6}))?(?:_(?P<seq>\d+))?$",
)

CATEGORY_DIRECTORY_DB = "directory_db"
CATEGORY_BANK = "bank"
CATEGORY_TIMESHEET = "timesheet"
CATEGORY_OTHER = "other"


def parse_backup_timestamp(stem: str) -> tuple[str, datetime | None]:
    """Tách tên file gốc và dấu thời gian từ tên bản sao lưu ``<STEM>_YYYYMMDD_HHMMSS...``."""
    match = _BACKUP_NAME_RE.match(stem)
    if not match:
        return stem, None
    raw_stem = match.group("stem")
    for tag in _STRIP_SUFFIX_TAGS:
        if raw_stem.endswith(tag) and len(raw_stem) > len(tag):
            raw_stem = raw_stem[: -len(tag)]
    ymd, hms, us = match.group("ymd"), match.group("hms"), match.group("us")
    try:
        dt = datetime.strptime(f"{ymd}_{hms}", "%Y%m%d_%H%M%S")
        return raw_stem, (dt.replace(microsecond=int(us)) if us else dt)
    except ValueError:
        return stem, None


def classify_backup(rel_dir: str, source_stem: str, ext: str) -> str:
    ext_low = ext.lower()
    if ext_low == ".db" and source_stem.lower() == "master":
        return CATEGORY_DIRECTORY_DB
    if rel_dir.lower().split("/", 1)[0] == "bank":
        return CATEGORY_BANK
    if ext_low in (".xls", ".xlsx"):
        return CATEGORY_TIMESHEET
    return CATEGORY_OTHER


def safe_age_days(parsed_ts: datetime | None, mtime: datetime, now: datetime) -> float:
    """Tuổi bảo thủ: lấy mốc MỚI hơn giữa dấu thời gian tên file (không vượt ``now``) và ``mtime``."""
    effective_time = max(parsed_ts, mtime) if (parsed_ts is not None and parsed_ts <= now) else mtime
    return max(0.0, (now - effective_time).total_seconds() / 86400.0)


def verify_backup_integrity(backup_path: Path) -> tuple[bool, str]:
    """Kiểm tra bản sao lưu còn đọc được và nguyên vẹn cấu trúc trước khi khôi phục."""
    path = Path(backup_path)
    if not path.is_file():
        return False, "reports.integrity.missing"
    try:
        if path.stat().st_size <= 0:
            return False, "reports.integrity.empty"
    except OSError:
        return False, "reports.integrity.unreadable"
    ext = path.suffix.lower()
    if ext == ".db":
        return _verify_sqlite_db(path)
    if ext == ".xlsx":
        return _verify_xlsx(path)
    if ext == ".xls":
        return _verify_xls(path)
    return True, ""


def _verify_sqlite_db(path: Path) -> tuple[bool, str]:
    try:
        with closing(sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)) as conn:
            check = conn.execute("PRAGMA integrity_check").fetchone()
            table = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='employees'",
            ).fetchone()
        if not check or str(check[0]).lower() != "ok" or table is None:
            return False, "reports.integrity.corrupt_db"
        return True, ""
    except sqlite3.Error:
        return False, "reports.integrity.corrupt_db"


def _verify_xlsx(path: Path) -> tuple[bool, str]:
    try:
        with path.open("rb") as fh:
            if fh.read(4) != _ZIP_MAGIC:
                return False, "reports.integrity.corrupt_xlsx"
        with zipfile.ZipFile(path, "r") as zf:
            if zf.testzip() is not None or "xl/workbook.xml" not in zf.namelist():
                return False, "reports.integrity.corrupt_xlsx"
        return True, ""
    except (OSError, zipfile.BadZipFile):
        return False, "reports.integrity.corrupt_xlsx"


def _verify_xls(path: Path) -> tuple[bool, str]:
    try:
        with path.open("rb") as fh:
            if fh.read(8) != _OLE2_MAGIC:
                return False, "reports.integrity.corrupt_xls"
        book = xlrd.open_workbook(str(path), on_demand=False)
        try:
            ok = book.nsheets >= 1 and book.sheet_by_index(0) is not None
        finally:
            book.release_resources()
        return (True, "") if ok else (False, "reports.integrity.corrupt_xls")
    except Exception:  # noqa: BLE001 — xlrd có thể ném XLRDError/OSError/struct.error
        return False, "reports.integrity.corrupt_xls"
