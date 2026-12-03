"""Mô hình kết quả và ngoại lệ cho module ghi Excel ``core/excel_com_writer.py`` (CHỈ dữ liệu, KHÔNG ghi file)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.formula_snapshot import FormulaSnapshot
from core.i18n_catalog import tr


class ExcelWriteError(Exception):
    """Ghi file thất bại — file xuất (nếu đã tạo) đã bị xóa, file mẫu gốc không bị chạm."""


class InPlaceRollbackError(ExcelWriteError):
    """Ghi tại chỗ thất bại ở bước ghi hoặc đối chiếu → đã tự động khôi phục file từ backup."""

    def __init__(self, message: str, backup_path: Path, restored: bool, report: Any = None) -> None:
        state = (
            tr("writer.rollback.restored")
            if restored
            else tr("writer.rollback.failed", backup=str(backup_path))
        )
        super().__init__(f"{message} — {state}")
        self.backup_path = backup_path
        self.restored = restored
        self.report = report


@dataclass(slots=True)
class WriteExecutionResult:
    output_path: Path
    backup_path: Path
    template_sha256: str
    cells_written: int
    seconds: float


@dataclass(slots=True)
class InPlaceExecutionResult:
    target_path: Path
    backup_path: Path
    sha256_before: str
    sha256_after: str
    cells_written: int
    seconds: float
    verification: Any


PostVerify = Callable[[FormulaSnapshot, Path], Any]
StageCallback = Callable[[str], None]
