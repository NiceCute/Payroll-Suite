"""Logger ghi file xoay vòng theo ngày: ``data/logs/app_YYYY-MM-DD.log`` (UTF-8).

Luật UI: KHÔNG có panel log trên giao diện — mọi log chỉ đi vào file.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import TextIO

from core.paths import LOG_DIR

APP_LOGGER_NAME = "payroll"
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DEFAULT_RETENTION_DAYS = 60
_LOG_NAME_PATTERN = re.compile(r"^app_(\d{4})-(\d{2})-(\d{2})\.log$")


class DailyFileHandler(logging.Handler):
    """Mỗi ngày 1 file ``app_YYYY-MM-DD.log``; tự đổi file khi qua ngày và dọn file quá hạn."""

    def __init__(
        self,
        log_dir: Path,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        clock: Callable[[], date] = date.today,
    ) -> None:
        super().__init__()
        self.log_dir = Path(log_dir)
        self.retention_days = retention_days
        self._clock = clock
        self._current_date: date | None = None
        self._stream: TextIO | None = None

    def path_for(self, day: date) -> Path:
        return self.log_dir / f"app_{day:%Y-%m-%d}.log"

    def current_path(self) -> Path:
        return self.path_for(self._clock())

    def _ensure_stream(self) -> TextIO:
        today = self._clock()
        if self._stream is None or today != self._current_date:
            self._close_stream()
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self._stream = open(self.path_for(today), "a", encoding="utf-8")  # noqa: SIM115
            self._current_date = today
            self._purge_expired(today)
        return self._stream

    def _close_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.close()
            finally:
                self._stream = None

    def _purge_expired(self, today: date) -> None:
        for log_file in self.log_dir.glob("app_*.log"):
            match = _LOG_NAME_PATTERN.match(log_file.name)
            if not match:
                continue
            try:
                file_day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
                if (today - file_day).days > self.retention_days:
                    log_file.unlink()
            except (ValueError, OSError):
                continue

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.format(record)
            stream = self._ensure_stream()
            stream.write(message + "\n")
            stream.flush()
        except Exception:  # noqa: BLE001 — chuẩn logging: không để lỗi log làm sập ứng dụng
            self.handleError(record)

    def close(self) -> None:
        self.acquire()
        try:
            self._close_stream()
        finally:
            self.release()
        super().close()


def setup_logging(
    log_dir: Path | None = None,
    level: int = logging.INFO,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    clock: Callable[[], date] = date.today,
) -> Path:
    """Cấu hình logger gốc ``payroll`` (gọi lại nhiều lần an toàn). Trả về đường dẫn file log hôm nay."""
    logger = logging.getLogger(APP_LOGGER_NAME)
    for handler in list(logger.handlers):
        if isinstance(handler, DailyFileHandler):
            logger.removeHandler(handler)
            handler.close()
    handler = DailyFileHandler(log_dir or LOG_DIR, retention_days=retention_days, clock=clock)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return handler.current_path()


def shutdown_logging() -> None:
    """Đóng toàn bộ file log (dùng khi thoát ứng dụng hoặc trong test)."""
    logger = logging.getLogger(APP_LOGGER_NAME)
    for handler in list(logger.handlers):
        if isinstance(handler, DailyFileHandler):
            logger.removeHandler(handler)
            handler.close()


def get_logger(name: str) -> logging.Logger:
    """Logger con dưới nhánh ``payroll`` (ví dụ ``get_logger(__name__)``)."""
    return logging.getLogger(f"{APP_LOGGER_NAME}.{name}")
