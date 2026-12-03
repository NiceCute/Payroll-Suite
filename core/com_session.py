"""Phiên Excel COM ẩn dùng chung (ghi: ``excel_com_writer``; đọc kiểm chứng: ``verifier``).

- ``DispatchEx`` → luôn là tiến trình Excel RIÊNG, không đụng cửa sổ Excel người dùng đang mở.
- Bọc ``_ExcelProxy`` để ngắt tham chiếu ``PyIDispatch`` thật trước ``gc.collect()`` & ``CoUninitialize()`` (A-15).
"""

from __future__ import annotations

import gc
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from core.logger import get_logger

_log = get_logger(__name__)

MSO_AUTOMATION_SECURITY_FORCE_DISABLE = 3


class ExcelComUnavailableError(RuntimeError):
    """Máy không có Microsoft Excel / pywin32 — không thể ghi hoặc kiểm chứng file."""


class _ExcelProxy:
    """Bọc ``Excel.Application`` để giải phóng proxy COM gốc ngay cả khi caller còn giữ biến ``as excel``."""

    __slots__ = ("_app",)

    def __init__(self, app: Any) -> None:
        object.__setattr__(self, "_app", app)

    def _detach(self) -> Any:
        app = object.__getattribute__(self, "_app")
        object.__setattr__(self, "_app", None)
        return app

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_app"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(object.__getattribute__(self, "_app"), name, value)


def excel_available() -> bool:
    try:
        import pythoncom  # noqa: F401
        import win32com.client  # noqa: F401
    except ImportError:
        return False
    try:
        with excel_application():
            return True
    except Exception:  # noqa: BLE001
        return False


def _excel_pid(excel: Any) -> int | None:
    """Lấy PID tiến trình ``EXCEL.EXE`` riêng vừa tạo qua ``DispatchEx`` (``None`` nếu mock/không hỗ trợ)."""
    try:
        import win32process
        hwnd = getattr(excel, "Hwnd", None)
        if not isinstance(hwnd, int) or hwnd <= 0:
            return None
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return int(pid) if pid and pid > 0 else None
    except Exception:  # noqa: BLE001
        return None


def _wait_pid_exit(pid: int | None, timeout_ms: int = 3000) -> None:
    """Chờ tối đa ``timeout_ms`` để tiến trình ``EXCEL.EXE`` riêng tự thoát hẳn sau ``Quit()``."""
    if not pid or pid <= 0:
        return
    handle = None
    try:
        import win32api
        import win32con
        import win32event
        handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
        if handle:
            win32event.WaitForSingleObject(handle, max(0, int(timeout_ms)))
    except Exception:  # noqa: BLE001
        pass
    finally:
        if handle:
            try:
                import win32api
                win32api.CloseHandle(handle)
            except Exception:  # noqa: BLE001
                pass


@contextmanager
def excel_application() -> Iterator[Any]:
    try:
        import pythoncom
        import win32com.client
    except ImportError as exc:
        raise ExcelComUnavailableError("Chưa cài pywin32 — không thể điều khiển Excel") from exc
    pythoncom.CoInitialize()
    excel: Any = None
    proxy: _ExcelProxy | None = None
    excel_pid: int | None = None
    try:
        try:
            excel = win32com.client.DispatchEx("Excel.Application")
        except Exception as exc:  # noqa: BLE001
            raise ExcelComUnavailableError(f"Không khởi động được Microsoft Excel: {exc}") from exc
        excel_pid = _excel_pid(excel)
        for attr, value in (("Visible", False), ("DisplayAlerts", False), ("ScreenUpdating", False),
                            ("EnableEvents", False), ("AskToUpdateLinks", False),
                            ("AutomationSecurity", MSO_AUTOMATION_SECURITY_FORCE_DISABLE)):
            try:
                setattr(excel, attr, value)
            except Exception:  # noqa: BLE001
                _log.debug("Excel không hỗ trợ thuộc tính %s", attr)
        proxy = _ExcelProxy(excel)
        excel = None
        yield proxy
    except BaseException as exc:
        if exc.__traceback__ is not None:
            traceback.clear_frames(exc.__traceback__)
        raise
    finally:
        raw_excel = proxy._detach() if proxy is not None else excel
        proxy = excel = None
        if raw_excel is not None:
            wb: Any = None
            try:
                for index in range(raw_excel.Workbooks.Count, 0, -1):
                    wb = raw_excel.Workbooks(index)
                    wb.Close(SaveChanges=False)
                    wb = None
            except Exception:  # noqa: BLE001
                _log.warning("Không đóng được workbook còn mở khi thoát Excel")
            finally:
                wb = None
            try:
                raw_excel.Quit()
            except Exception:  # noqa: BLE001
                _log.warning("Excel.Quit() lỗi")
        raw_excel = None
        gc.collect()
        pythoncom.CoUninitialize()
        _wait_pid_exit(excel_pid)


def open_workbook(excel: Any, path: Path, read_only: bool) -> Any:
    return excel.Workbooks.Open(str(Path(path).resolve()), UpdateLinks=0, ReadOnly=read_only,
                                IgnoreReadOnlyRecommended=True, AddToMru=False, Notify=False)


def used_extent(sheet: Any) -> tuple[int, int]:
    used: Any = None
    rows_obj: Any = None
    cols_obj: Any = None
    try:
        used = sheet.UsedRange
        rows_obj, cols_obj = used.Rows, used.Columns
        return used.Row + rows_obj.Count - 1, used.Column + cols_obj.Count - 1
    finally:
        rows_obj = cols_obj = used = None


def read_formulas(sheet: Any, n_rows: int, n_cols: int) -> list[list[Any]]:
    """Mảng ``Formula`` (công thức dạng chữ, hằng số dạng chuỗi) của vùng ``A1:(n_rows, n_cols)``."""
    if n_rows < 1 or n_cols < 1:
        return []
    c1: Any = None
    c2: Any = None
    rng: Any = None
    try:
        c1, c2 = sheet.Cells(1, 1), sheet.Cells(n_rows, n_cols)
        rng = sheet.Range(c1, c2)
        c1 = c2 = None
        data = rng.Formula
    finally:
        c1 = c2 = rng = None
    if not isinstance(data, tuple):
        return [[data]]
    return [list(row) for row in data]
