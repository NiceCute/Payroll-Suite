"""SQLite Master Dataset + bảng ``audit_log`` + tự động backup ``master.db``.

- Khóa chính: ``employee_id`` dạng TEXT (giữ số 0 đầu, giữ ``"4/7/2012"``).
- Mọi thay đổi đều ghi ``audit_log`` trong CÙNG transaction với thay đổi dữ liệu.
- Thay đổi lớn (nạp hàng loạt, đổi trạng thái hoạt động) → backup ``master.db`` trước khi ghi,
  kiểm tra ``PRAGMA integrity_check`` của bản backup.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from core.i18n_catalog import tr
from core.logger import get_logger
from core.models import BankType, Employee
from core.normalize import (
    clean_text,
    normalize_bank_account,
    normalize_bank_code_or_account,
    normalize_employee_id,
    unicode_to_ascii_upper,
)

_log = get_logger(__name__)

SCHEMA_VERSION = "1"
_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS employees (
    employee_id TEXT PRIMARY KEY NOT NULL CHECK (length(employee_id) > 0),
    full_name_unicode TEXT NOT NULL DEFAULT '',
    full_name_vni TEXT NOT NULL DEFAULT '',
    transfer_name_ascii TEXT NOT NULL DEFAULT '',
    bank_account TEXT NOT NULL DEFAULT '',
    bank_code TEXT NOT NULL DEFAULT '',
    bank_name TEXT NOT NULL DEFAULT '',
    branch_name TEXT NOT NULL DEFAULT '',
    target_bank_type TEXT CHECK (target_bank_type IN ('ACB', 'THONG_THUONG')),
    department TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_employees_bank_account ON employees(bank_account);
CREATE TABLE IF NOT EXISTS audit_log (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    employee_id TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    before_json TEXT,
    after_json TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

_EMPLOYEE_COLUMNS: tuple[str, ...] = tuple(f.name for f in fields(Employee))

ACTION_INSERT = "INSERT"
ACTION_UPDATE = "UPDATE"
ACTION_UNCHANGED = "UNCHANGED"
ACTION_BACKUP = "BACKUP"
ACTION_SET_ACTIVE = "SET_ACTIVE"


class MasterStoreError(Exception):
    """Lỗi nghiệp vụ của Master Dataset (dữ liệu không hợp lệ, trùng khóa, backup hỏng)."""


@dataclass(frozen=True, slots=True)
class AuditEntry:
    audit_id: int
    ts: str
    actor: str
    action: str
    employee_id: str
    reason: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None


@dataclass(slots=True)
class UpsertSummary:
    inserted: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    backup_path: Path | None = None


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _employee_to_dict(emp: Employee) -> dict[str, Any]:
    data = asdict(emp)
    data["target_bank_type"] = emp.target_bank_type.value if emp.target_bank_type else None
    return data


def _row_to_employee(row: sqlite3.Row) -> Employee:
    bank_type = row["target_bank_type"]
    return Employee(
        employee_id=row["employee_id"],
        full_name_unicode=row["full_name_unicode"],
        full_name_vni=row["full_name_vni"],
        transfer_name_ascii=row["transfer_name_ascii"],
        bank_account=row["bank_account"],
        bank_code=row["bank_code"],
        bank_name=row["bank_name"],
        branch_name=row["branch_name"],
        target_bank_type=BankType(bank_type) if bank_type else None,
        department=row["department"],
        is_active=bool(row["is_active"]),
    )


def sanitize_employee(emp: Employee) -> Employee:
    """Chuẩn hóa định dạng trước khi lưu (không suy diễn dữ liệu mới)."""
    employee_id = normalize_employee_id(emp.employee_id)
    if not employee_id:
        raise MasterStoreError(tr("directory.err.empty_id"))
    return replace(
        emp,
        employee_id=employee_id,
        full_name_unicode=clean_text(emp.full_name_unicode),
        full_name_vni=clean_text(emp.full_name_vni),
        transfer_name_ascii=unicode_to_ascii_upper(emp.transfer_name_ascii),
        bank_account=normalize_bank_account(emp.bank_account),
        bank_code=normalize_bank_code_or_account(emp.bank_code),
        bank_name=clean_text(emp.bank_name),
        branch_name=clean_text(emp.branch_name),
        department=clean_text(emp.department),
        target_bank_type=BankType(emp.target_bank_type) if emp.target_bank_type else None,
    )


class MasterStore:
    """Kho Master Dataset trên SQLite (mỗi thao tác mở/đóng kết nối riêng — an toàn trên Windows)."""

    def __init__(self, db_path: Path, backup_dir: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.backup_dir = Path(backup_dir) if backup_dir else self.db_path.parent / "backup"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn, conn:
            conn.executescript(_SCHEMA_SQL)
            conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    # ------------------------------------------------------------------ Ghi
    def _audit(self, conn: sqlite3.Connection, actor: str, action: str, employee_id: str, reason: str,
               before: dict[str, Any] | None, after: dict[str, Any] | None) -> None:
        conn.execute(
            "INSERT INTO audit_log(ts, actor, action, employee_id, reason, before_json, after_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_now(), actor, action, employee_id, reason,
             json.dumps(before, ensure_ascii=False) if before is not None else None,
             json.dumps(after, ensure_ascii=False) if after is not None else None),
        )

    def _upsert_in_tx(self, conn: sqlite3.Connection, emp: Employee, actor: str, reason: str) -> str:
        clean = sanitize_employee(emp)
        row = conn.execute("SELECT * FROM employees WHERE employee_id = ?", (clean.employee_id,)).fetchone()
        after = _employee_to_dict(clean)
        values = [after[col] for col in _EMPLOYEE_COLUMNS]
        values[_EMPLOYEE_COLUMNS.index("is_active")] = int(clean.is_active)
        if row is None:
            now = _now()
            placeholders = ", ".join("?" for _ in range(len(_EMPLOYEE_COLUMNS) + 2))
            conn.execute(
                f"INSERT INTO employees({', '.join(_EMPLOYEE_COLUMNS)}, created_at, updated_at)"
                f" VALUES ({placeholders})",
                (*values, now, now),
            )
            self._audit(conn, actor, ACTION_INSERT, clean.employee_id, reason, None, after)
            return ACTION_INSERT
        before = _employee_to_dict(_row_to_employee(row))
        if before == after:
            return ACTION_UNCHANGED
        assignments = ", ".join(f"{col} = ?" for col in _EMPLOYEE_COLUMNS[1:])
        conn.execute(
            f"UPDATE employees SET {assignments}, updated_at = ? WHERE employee_id = ?",
            (*values[1:], _now(), clean.employee_id),
        )
        self._audit(conn, actor, ACTION_UPDATE, clean.employee_id, reason, before, after)
        return ACTION_UPDATE

    def upsert_employee(self, emp: Employee, actor: str, reason: str) -> str:
        """Thêm/cập nhật 1 nhân viên. Trả về ``INSERT`` / ``UPDATE`` / ``UNCHANGED``."""
        with self._connect() as conn, conn:
            result = self._upsert_in_tx(conn, emp, actor, reason)
        if result != ACTION_UNCHANGED:
            _log.info("Master %s employee_id=%s actor=%s reason=%s", result, emp.employee_id, actor, reason)
        return result

    def upsert_many(self, employees: Iterable[Employee], actor: str, reason: str) -> UpsertSummary:
        """Thay đổi lớn: backup trước → ghi toàn bộ trong 1 transaction (lỗi 1 dòng → hủy tất cả)."""
        batch = list(employees)
        ids = [normalize_employee_id(emp.employee_id) for emp in batch]
        duplicated = sorted({eid for eid in ids if ids.count(eid) > 1})
        if duplicated:
            raise MasterStoreError(f"Trùng employee_id trong lô nạp: {duplicated}")
        summary = UpsertSummary(backup_path=self.backup_db(self.backup_dir))
        with self._connect() as conn, conn:
            for emp in batch:
                result = self._upsert_in_tx(conn, emp, actor, reason)
                bucket = {ACTION_INSERT: summary.inserted, ACTION_UPDATE: summary.updated}
                bucket.get(result, summary.unchanged).append(normalize_employee_id(emp.employee_id))
        _log.info("Master upsert_many: +%d ~%d =%d (actor=%s, reason=%s)", len(summary.inserted),
                  len(summary.updated), len(summary.unchanged), actor, reason)
        return summary

    def set_active(self, employee_id: str, active: bool, actor: str, reason: str) -> Path:
        """Đổi trạng thái hoạt động (thay đổi lớn → backup trước). Trả về đường dẫn backup."""
        current = self.get_by_employee_id(employee_id)
        if current is None:
            raise MasterStoreError(f"Không tìm thấy employee_id={employee_id!r}")
        backup_path = self.backup_db(self.backup_dir)
        with self._connect() as conn, conn:
            conn.execute("UPDATE employees SET is_active = ?, updated_at = ? WHERE employee_id = ?",
                         (int(active), _now(), current.employee_id))
            self._audit(conn, actor, ACTION_SET_ACTIVE, current.employee_id, reason,
                        {"is_active": current.is_active}, {"is_active": active})
        return backup_path

    # ------------------------------------------------------------------ Đọc
    def get_by_employee_id(self, employee_id: str) -> Employee | None:
        key = normalize_employee_id(employee_id)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM employees WHERE employee_id = ?", (key,)).fetchone()
        return _row_to_employee(row) if row else None

    def get_by_bank_account(self, bank_account: str) -> Employee | None:
        """Tra theo Số TK. Nhiều người cùng 1 Số TK → lỗi (X8), tuyệt đối không tự chọn."""
        key = normalize_bank_account(bank_account)
        if not key:
            return None
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM employees WHERE bank_account = ?", (key,)).fetchall()
        if len(rows) > 1:
            owners = [row["employee_id"] for row in rows]
            raise MasterStoreError(f"Số TK bị trùng giữa nhiều nhân viên: {owners}")
        return _row_to_employee(rows[0]) if rows else None

    def list_employees(self, active_only: bool = True) -> list[Employee]:
        sql = "SELECT * FROM employees" + (" WHERE is_active = 1" if active_only else "") + " ORDER BY employee_id"
        with self._connect() as conn:
            return [_row_to_employee(row) for row in conn.execute(sql).fetchall()]

    def count(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0])

    def find_duplicates(self) -> list[tuple[str, str]]:
        """Phát hiện trùng khóa cho X8: ``[("bank_account", "<STK>"), ...]``.

        ``employee_id`` đã là PRIMARY KEY nên không thể trùng trong DB; trùng ``employee_id``
        trong file nguồn được phát hiện ở tầng nạp dữ liệu trước khi ghi.
        """
        sql = ("SELECT bank_account FROM employees WHERE bank_account <> ''"
               " GROUP BY bank_account HAVING COUNT(*) > 1 ORDER BY bank_account")
        with self._connect() as conn:
            return [("bank_account", row["bank_account"]) for row in conn.execute(sql).fetchall()]

    def get_audit_log(self, employee_id: str | None = None, limit: int = 1000) -> list[AuditEntry]:
        sql = "SELECT * FROM audit_log"
        params: tuple[Any, ...] = ()
        if employee_id is not None:
            sql += " WHERE employee_id = ?"
            params = (normalize_employee_id(employee_id),)
        sql += " ORDER BY audit_id LIMIT ?"
        with self._connect() as conn:
            rows = conn.execute(sql, (*params, limit)).fetchall()
        return [
            AuditEntry(row["audit_id"], row["ts"], row["actor"], row["action"], row["employee_id"], row["reason"],
                       json.loads(row["before_json"]) if row["before_json"] else None,
                       json.loads(row["after_json"]) if row["after_json"] else None)
            for row in rows
        ]

    # ------------------------------------------------------------------ Backup
    def backup_db(self, backup_dir: Path) -> Path:
        """Sao lưu nóng bằng SQLite Backup API + kiểm tra toàn vẹn. Trả về đường dẫn bản backup."""
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        target = backup_dir / f"master_{datetime.now():%Y%m%d_%H%M%S_%f}.db"
        with self._connect() as source, closing(sqlite3.connect(target)) as dest:
            source.backup(dest)
            source_count = source.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
        with closing(sqlite3.connect(target)) as check:
            integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
            backup_count = check.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
        if integrity != "ok" or backup_count != source_count:
            target.unlink(missing_ok=True)
            raise MasterStoreError(f"Backup master.db không hợp lệ (integrity={integrity}, "
                                   f"rows={backup_count}/{source_count})")
        with self._connect() as conn, conn:
            self._audit(conn, "system", ACTION_BACKUP, "", target.name, None, {"rows": source_count})
        _log.info("Đã backup master.db → %s (%d dòng)", target.name, source_count)
        return target
