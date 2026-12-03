"""Điểm khởi động PayrollSuite.

    python app.py                 # chạy ứng dụng
    python app.py --smoke-test    # mở cửa sổ rồi tự đóng sau 1,5 giây (kiểm tra khởi động sạch)
"""

from __future__ import annotations

import ctypes
import importlib
import sys
from pathlib import Path
from types import TracebackType

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from core.logger import get_logger, setup_logging, shutdown_logging
from core.paths import ASSETS_DIR, DEFAULT_HOLIDAYS_PATH, I18N_DIR
from core.settings_store import SettingsStore
from core.timesheet.vn_calendar_store import ensure_user_holidays_file
from gui.i18n import t, t_button
from gui.main_window import MainWindow
from gui.theme import ThemeManager
from gui.views.bank_transfer_view import BankTransferView
from gui.views.master_data_view import MasterDataView
from gui.views.reports_backup_view import ReportsBackupView
from gui.views.timesheet_view import TimesheetView
from gui.widgets.toast import show_error_dialog
from gui.widgets.wheel_guard import guard_wheel_tree
from workflows.reports_backup_workflow import (
    clear_incomplete_write_marker,
    default_backup_dir,
    get_incomplete_write_marker,
)

APP_NAME = "PayrollSuite"
SMOKE_FLAG = "--smoke-test"
SMOKE_QUIT_MS = 1500

_log = get_logger("app")


def _install_exception_hook(window: MainWindow) -> None:
    """Lỗi không lường trước → ghi log đầy đủ + hộp thoại thân thiện (không bao giờ hiện traceback trên UI)."""

    def hook(exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None) -> None:
        _log.critical("Lỗi không mong muốn", exc_info=(exc_type, exc, tb))
        if issubclass(exc_type, KeyboardInterrupt):
            QApplication.quit()
            return
        show_error_dialog(window, t("error.unexpected.cause", error=exc_type.__name__), t("error.unexpected.guidance"))

    sys.excepthook = hook


def attach_workflow_views(window: MainWindow) -> None:
    """Nối trọn bộ 4 Tab nghiệp vụ vào MainWindow (Chi hộ, Chấm công, Nhân sự gốc, Báo cáo & Sao lưu)."""
    bank_view = BankTransferView(window)
    timesheet_view = TimesheetView(window)
    master_view = MasterDataView(window)
    reports_view = ReportsBackupView(window)
    window.set_view(0, bank_view)
    window.set_view(1, timesheet_view)
    window.set_view(2, master_view)
    window.set_view(3, reports_view)
    reports_view.master_restored.connect(master_view.reload_data)
    reports_view.master_restored.connect(bank_view.invalidate_analysis)
    master_view.data_changed.connect(bank_view.invalidate_analysis)

    def _on_tab_switched(index: int) -> None:
        if index == 2:
            QTimer.singleShot(0, master_view, master_view.reload_data)
        elif index == 3:
            QTimer.singleShot(0, reports_view, reports_view.reload_data)

    window.sidebar.current_changed.connect(_on_tab_switched)
    guard_wheel_tree(window)


def check_incomplete_write_on_startup(
    window: MainWindow,
    backup_dir: Path | None = None,
    *,
    interactive: bool = True,
) -> dict[str, str] | None:
    """A-26: Phát hiện dấu giao dịch dở dang ``.inprogress.json`` khi khởi động và nhắc khôi phục."""
    bdir = Path(backup_dir) if backup_dir is not None else default_backup_dir()
    marker = get_incomplete_write_marker(bdir)
    if marker is None:
        return None
    _log.warning("Phát hiện giao dịch ghi dở dang còn sót tại %s: %s", bdir, marker)
    if interactive:
        box = QMessageBox(window)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(t("app.inprogress.title"))
        box.setText(t(
            "app.inprogress.text",
            file=marker.get("target_name", "?"),
            backup=marker.get("backup_name", "?"),
            started_at=marker.get("started_at", "?"),
        ))
        open_btn = box.addButton(t_button("app.inprogress.btn_open_backups"), QMessageBox.ButtonRole.AcceptRole)
        dismiss_btn = box.addButton(t_button("app.inprogress.btn_dismiss"), QMessageBox.ButtonRole.DestructiveRole)
        close_btn = box.addButton(t_button("common.close"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(close_btn)
        box.exec()
        if box.clickedButton() is open_btn:
            window.sidebar.set_current_index(3)
        elif box.clickedButton() is dismiss_btn:
            clear_incomplete_write_marker(bdir)
    return marker


_SMOKE_MODULES: tuple[str, ...] = (
    "sqlite3", "openpyxl", "xlrd", "pythoncom", "pywintypes",
    "win32com.client", "win32api", "win32con", "win32event", "win32process",
)


def _set_windows_app_id() -> None:
    """Gắn AppUserModelID trên Windows để thanh tác vụ hiển thị đúng biểu tượng PayrollSuite."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HongLam.PayrollSuite.App.2")
    except Exception:  # noqa: BLE001
        _log.debug("Không đặt được AppUserModelID trên Windows", exc_info=True)


def _load_app_icon() -> QIcon:
    """Tải biểu tượng ứng dụng ``app_icon.ico`` (fallback ``app_icon.png`` nếu cần)."""
    ico = ASSETS_DIR / "app_icon.ico"
    if ico.is_file():
        icon = QIcon(str(ico))
        if not icon.isNull():
            return icon
    png = ASSETS_DIR / "app_icon.png"
    return QIcon(str(png)) if png.is_file() else QIcon()


def _verify_runtime_bundle() -> None:
    """Kiểm tra đủ tài nguyên tĩnh & thư viện/DLL thiết yếu khi chạy ``--smoke-test``."""
    required_files = (
        I18N_DIR / "vi.json",
        I18N_DIR / "en.json",
        DEFAULT_HOLIDAYS_PATH,
        ASSETS_DIR / "check.svg",
        ASSETS_DIR / "app_icon.ico",
    )
    for required in required_files:
        if not required.is_file():
            raise FileNotFoundError(f"Thiếu tài nguyên ứng dụng: {required}")
    for mod in _SMOKE_MODULES:
        importlib.import_module(mod)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv if argv is None else argv)
    log_path = setup_logging()
    _log.info("Khởi động %s (log: %s)", APP_NAME, log_path.name)
    _set_windows_app_id()
    QApplication.setApplicationName(APP_NAME)
    app = QApplication.instance() or QApplication(args)
    assert isinstance(app, QApplication)
    app_icon = _load_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)
    app.setStyle("Fusion")
    settings = SettingsStore()
    if not settings.path.is_file():
        settings.save()
    ensure_user_holidays_file()
    if SMOKE_FLAG in args:
        _verify_runtime_bundle()
    window = MainWindow(settings, ThemeManager(app))
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    attach_workflow_views(window)
    guard_wheel_tree(window)
    _install_exception_hook(window)
    window.show()
    if SMOKE_FLAG in args:
        QTimer.singleShot(SMOKE_QUIT_MS, window.close)
    else:
        QTimer.singleShot(0, lambda: check_incomplete_write_on_startup(window))
    code = app.exec()
    _log.info("Thoát ứng dụng (mã %s)", code)
    shutdown_logging()
    return code


if __name__ == "__main__":
    sys.exit(main())
