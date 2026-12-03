"""Hạ tầng luồng chạy nền ``QThread`` an toàn Windows Excel COM & khóa bận toàn cục đa tab (M7B-1).

- Gọi ``pythoncom.CoInitialize()`` ở đầu ``run()`` và ``pythoncom.CoUninitialize()`` trong ``finally``.
- ``exc.__traceback__ = None`` trước khi gửi lỗi sang luồng UI (A-15, chống rò rỉ proxy COM).
- ``TaskRunner`` tích hợp khóa bận toàn cục trên ``MainWindow`` (A-09, chống chạy chồng đa tab).
"""

from __future__ import annotations

import gc
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal

from core.logger import get_logger
from gui.i18n import t

_log = get_logger(__name__)

ProgressFn = Callable[[int | None, str], None]


def _co_initialize() -> bool:
    try:
        import pythoncom  # type: ignore[import-untyped]
    except ImportError:
        return False
    pythoncom.CoInitialize()
    return True


def _co_uninitialize() -> None:
    try:
        import pythoncom  # type: ignore[import-untyped]

        pythoncom.CoUninitialize()
    except Exception:  # noqa: BLE001
        _log.exception("Lỗi khi gọi pythoncom.CoUninitialize()")


class ComTaskWorker(QThread):
    """Luồng nền thực thi tác vụ nặng (đọc Excel, đối chiếu, ghi/hậu kiểm Excel COM)."""

    progress_changed = Signal(object, str)  # (value: int | None, status_text: str)
    succeeded = Signal(object)
    failed = Signal(object)  # Exception

    def __init__(
        self,
        fn: Callable[..., Any],
        args: tuple[Any, ...] = (),
        kwargs: dict[str, Any] | None = None,
        *,
        use_com: bool = True,
        pass_progress: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._fn = fn
        self._args = args
        self._kwargs = dict(kwargs or {})
        self._use_com = use_com
        self._pass_progress = pass_progress

    def report_progress(self, value: int | None, message: str) -> None:
        self.progress_changed.emit(value, message)

    def run(self) -> None:  # noqa: D401 — Qt override
        com_initialized = False
        try:
            if self._use_com:
                com_initialized = _co_initialize()
            kwargs = dict(self._kwargs)
            if self._pass_progress:
                kwargs["on_progress"] = self.report_progress
            result = self._fn(*self._args, **kwargs)
            self.succeeded.emit(result)
        except Exception as exc:  # noqa: BLE001 — chuyển lỗi về luồng UI, xóa traceback tránh giữ proxy COM
            _log.exception("Tác vụ nền thất bại: %s", exc)
            exc.__traceback__ = None
            self.failed.emit(exc)
        finally:
            if com_initialized:
                gc.collect()
                _co_uninitialize()


def friendly_error(exc: Exception) -> tuple[str, str]:
    """Chuyển ngoại lệ thành cặp ``(nguyên nhân, hướng dẫn xử lý)`` dễ hiểu cho kế toán."""
    name = type(exc).__name__
    detail = str(exc).strip() or name
    if name == "SafetyGateError":
        return detail, t("worker.err.safety_guidance")
    if name == "ReconcileError":
        clean = str(exc).strip().removeprefix("ReconcileError:").strip()
        if not clean or "ReconcileError" in clean:
            clean = t("worker.err.reconcile_cause")
        return clean, t("worker.err.reconcile_guidance")
    if name == "InPlaceRollbackError":
        return detail, t("worker.err.rollback_guidance")
    if name == "VerificationError":
        return detail, t("worker.err.verify_guidance")
    if name == "CalendarConfigError":
        return detail, t("worker.err.calendar_guidance")
    if name == "LayoutDetectionError":
        return detail, t("worker.err.layout_guidance")
    if name in ("MasterWorkflowError", "MasterStoreError"):
        return detail, t("directory.err.guidance")
    if name == "ReportsBackupError":
        err_key = getattr(exc, "error_key", "")
        cause = t(err_key, **getattr(exc, "params", {})) if err_key else detail
        return cause, t("reports.err.guidance")
    if name in ("BankWorkflowError", "TimesheetWorkflowError", "BccotGenerationError", "ExcelWriteError"):
        return detail, t("worker.err.workflow_guidance")
    if isinstance(exc, PermissionError):
        return t("worker.err.locked_cause", detail=detail), t("worker.err.locked_guidance")
    if isinstance(exc, OSError):
        return t("worker.err.io_cause", detail=detail), t("worker.err.io_guidance")
    return t("worker.err.generic_cause", error=name, detail=detail), t("error.unexpected.guidance")


class TaskRunner(QObject):
    """Điều phối luồng nền và đồng bộ khóa bận toàn cục trên ``MainWindow`` (A-09)."""

    running_changed = Signal(bool)

    def __init__(self, host: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._host = host
        self._worker: ComTaskWorker | None = None
        self._running = False
        busy_sig = getattr(host, "busy_changed", None)
        if busy_sig is not None and hasattr(busy_sig, "connect"):
            busy_sig.connect(self._on_host_busy_changed)

    def is_running(self) -> bool:
        return self._running or (self._worker is not None and self._worker.isRunning())

    def is_host_busy(self) -> bool:
        checker = getattr(self._host, "is_busy", None)
        return bool(checker()) if callable(checker) else False

    def start(
        self,
        fn: Callable[..., Any],
        *,
        on_success: Callable[[Any], None],
        on_error: Callable[[Exception], None] | None = None,
        args: tuple[Any, ...] = (),
        kwargs: dict[str, Any] | None = None,
        use_com: bool = True,
        pass_progress: bool = False,
        initial_status: str = "",
        indeterminate: bool = True,
    ) -> bool:
        if self.is_running():
            return False
        acquire = getattr(self._host, "try_acquire_busy", None)
        if callable(acquire) and not acquire(self):
            self._call_host("show_toast", t("worker.busy_toast"), "warning")
            return False
        worker = ComTaskWorker(
            fn, args=args, kwargs=kwargs, use_com=use_com, pass_progress=pass_progress, parent=self,
        )
        self._worker = worker
        self._running = True
        self.running_changed.emit(True)
        self._call_host("show_progress", None if indeterminate else 0)
        self._call_host("set_status", initial_status or t("status.working"))

        worker.progress_changed.connect(self._on_progress)
        worker.succeeded.connect(lambda res: self._on_succeeded(res, on_success))
        worker.failed.connect(lambda exc: self._on_failed(exc, on_error))
        worker.finished.connect(lambda w=worker: self._on_finished(w))
        worker.start()
        return True

    def wait_finished(self, timeout_ms: int = 5000) -> bool:
        worker = self._worker
        return True if worker is None else worker.wait(timeout_ms)

    def _on_host_busy_changed(self, _busy: bool) -> None:
        self.running_changed.emit(self.is_running() or self.is_host_busy())

    def _call_host(self, method: str, *args: Any) -> None:
        func = getattr(self._host, method, None)
        if callable(func):
            func(*args)

    def _on_progress(self, value: Any, message: str) -> None:
        self._call_host("show_progress", value if isinstance(value, int) else None)
        if message:
            self._call_host("set_status", message)

    def _on_succeeded(self, result: Any, callback: Callable[[Any], None]) -> None:
        self._call_host("hide_progress")
        self._call_host("set_ready")
        callback(result)

    def _on_failed(self, exc: Exception, callback: Callable[[Exception], None] | None) -> None:
        self._call_host("hide_progress")
        self._call_host("set_ready")
        if callback is not None:
            callback(exc)
        else:
            cause, guidance = friendly_error(exc)
            self._call_host("show_error", cause, guidance)

    def _on_finished(self, worker: ComTaskWorker) -> None:
        if self._worker is worker:
            self._worker = None
            self._running = False
        self._call_host("release_busy", self)
        self._call_host("hide_progress")
        self.running_changed.emit(self.is_running() or self.is_host_busy())
        worker.deleteLater()
