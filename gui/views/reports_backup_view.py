"""Tab 4 — Báo cáo đối chiếu & Bản sao lưu.

- Khu 1: Báo cáo đối chiếu ``.xlsx`` đã xuất gần đây + "Mở bằng Excel" & "Mở thư mục".
- Khu 2: Bản sao lưu theo thời gian + "Khôi phục" (kiểm tra toàn vẹn + xác nhận mặc định Hủy),
  "Dọn bản sao lưu cũ" (áp ``backup_retention_days`` tối thiểu 7 ngày & giữ bản gần nhất mỗi file gốc),
  và "Mở thư mục sao lưu".
- Khu 3: Thanh đáy gọn có nút "Mở thư mục nhật ký" (tuyệt đối KHÔNG hiển thị nội dung log trên UI).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from gui.formatting import TablePreferences
from gui.i18n import i18n, t, t_button
from gui.theme import active_palette
from gui.views.reports_view_helpers import (
    BACKUP_COLUMNS,
    BACKUP_FILTERS,
    REPORT_COLUMNS,
    REPORTS_KPI_SPECS,
    build_backup_rows,
    build_report_rows,
    filter_backups,
    format_size,
    make_backup_filter_bar,
    make_cleanup_confirm_box,
    make_restore_confirm_box,
    make_section_card,
    restore_file_filter,
    update_reports_kpi,
)
from gui.widgets.accounting_table import AccountingTable
from gui.widgets.kpi_strip import KpiStrip
from gui.widgets.toast import open_folder
from gui.workers import TaskRunner
from workflows.reports_backup_workflow import (
    CATEGORY_DIRECTORY_DB, BackupFileItem, CleanupPlan, CleanupResult, ReportFileItem, RestoreResult,
    default_backup_dir, default_log_dir, default_master_db_path, default_output_dir, effective_retention_days,
    execute_backup_cleanup, list_backups, list_recent_reports, plan_backup_cleanup, restore_backup,
    verify_backup_integrity,
)


class ReportsBackupView(QWidget):
    """Màn hình nghiệp vụ Tab 4 — Báo cáo & Sao lưu."""

    master_restored = Signal()

    def __init__(
        self,
        host: Any,
        *,
        output_dir: Path | None = None,
        backup_dir: Path | None = None,
        log_dir: Path | None = None,
        master_db_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._host = host
        self._output_dir = Path(output_dir) if output_dir else default_output_dir()
        self._backup_dir = Path(backup_dir) if backup_dir else default_backup_dir()
        self._log_dir = Path(log_dir) if log_dir else default_log_dir()
        self._master_db_path = Path(master_db_path) if master_db_path else default_master_db_path()
        self._reports: list[ReportFileItem] = []
        self._backups: list[BackupFileItem] = []
        self._filtered_backups: list[BackupFileItem] = []
        self._backup_filter, self._busy = "ALL", False
        self._cleanup_plan = CleanupPlan(self._backup_dir, 30, 30, (), 0, 0, 0)
        self._preferences = host.table_preferences() if hasattr(host, "table_preferences") else TablePreferences()
        self._runner = TaskRunner(host, self)
        self._runner.running_changed.connect(self._on_running_changed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 0)
        layout.setSpacing(8)
        self.kpi_strip = KpiStrip(REPORTS_KPI_SPECS, self)
        layout.addWidget(self.kpi_strip)
        self.splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._build_reports_section())
        self.splitter.addWidget(self._build_backups_section())
        self.splitter.setSizes([240, 340])
        layout.addWidget(self.splitter, 1)
        layout.addWidget(self._build_footer())

        if hasattr(host, "preferences_changed"):
            host.preferences_changed.connect(self.apply_preferences)
        i18n.language_changed.connect(self.retranslate_ui)
        self.retranslate_ui()
        self.reload_data()

    # ------------------------------------------------------------------ build
    def _build_reports_section(self) -> QFrame:
        card, layout, header, self.reports_title = make_section_card(self)
        header.addStretch(1)
        self.open_excel_btn, self.open_report_folder_btn = QPushButton(card), QPushButton(card)
        self.open_excel_btn.setProperty("primary", True)
        self.open_excel_btn.setEnabled(False)
        self.open_excel_btn.clicked.connect(self.open_selected_report)
        self.open_report_folder_btn.clicked.connect(self.open_reports_folder)
        header.addWidget(self.open_excel_btn)
        header.addWidget(self.open_report_folder_btn)
        self.reports_table = AccountingTable(card, identity_columns=1)
        self.reports_table.apply_preferences(self._preferences)
        self.reports_table.selectionModel().selectionChanged.connect(self._sync_action_buttons)
        self.reports_table.doubleClicked.connect(lambda _idx: self.open_selected_report())
        layout.addWidget(self.reports_table, 1)
        return card

    def _build_backups_section(self) -> QFrame:
        card, layout, header, self.backups_title = make_section_card(self)
        header.addStretch(1)
        self.restore_btn = QPushButton(card)
        self.restore_btn.setProperty("primary", True)
        self.restore_btn.setEnabled(False)
        self.cleanup_btn, self.open_backup_folder_btn = QPushButton(card), QPushButton(card)
        self.restore_btn.clicked.connect(self.restore_selected_backup)
        self.cleanup_btn.clicked.connect(self.cleanup_old_backups)
        self.open_backup_folder_btn.clicked.connect(self.open_backups_folder)
        for btn in (self.restore_btn, self.cleanup_btn, self.open_backup_folder_btn):
            header.addWidget(btn)
        bar, self._filter_group, self.filter_buttons = make_backup_filter_bar(card, self._set_backup_filter)
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.addWidget(bar)
        filter_row.addStretch(1)
        layout.addLayout(filter_row)
        self.backups_table = AccountingTable(card, identity_columns=2)
        self.backups_table.apply_preferences(self._preferences)
        self.backups_table.selectionModel().selectionChanged.connect(self._sync_action_buttons)
        layout.addWidget(self.backups_table, 1)
        return card

    def _build_footer(self) -> QFrame:
        footer = QFrame(self)
        footer.setObjectName("ActionFooter")
        row = QHBoxLayout(footer)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)
        self.footer_note = QLabel(footer)
        self.footer_note.setProperty("role", "muted")
        self.refresh_btn, self.open_logs_btn = QPushButton(footer), QPushButton(footer)
        self.refresh_btn.clicked.connect(self.reload_data)
        self.open_logs_btn.clicked.connect(self.open_log_folder)
        row.addWidget(self.footer_note, 1)
        row.addWidget(self.refresh_btn)
        row.addWidget(self.open_logs_btn)
        return footer

    # ------------------------------------------------------------------- data
    def retention_days(self) -> int:
        getter = getattr(self._host, "setting_value", None)
        raw = getter("accounting.backup_retention_days", 30) if callable(getter) else 30
        try:
            return effective_retention_days(int(raw or 30))
        except (TypeError, ValueError):
            return effective_retention_days(30)

    def reload_data(self) -> None:
        self._reports = list_recent_reports(self._output_dir)
        self._backups = list_backups(self._backup_dir, self._master_db_path)
        self._cleanup_plan = plan_backup_cleanup(self._backup_dir, self.retention_days())
        self._render_tables_and_kpi()

    def _set_backup_filter(self, code: str) -> None:
        self._backup_filter = code
        self._render_backups_table()

    def _render_tables_and_kpi(self) -> None:
        style = self._preferences.number_style
        self.reports_table.set_data(REPORT_COLUMNS, build_report_rows(self._reports, style))
        self._render_backups_table()
        update_reports_kpi(self.kpi_strip, self._reports, self._backups, self._cleanup_plan, style)

    def _render_backups_table(self) -> None:
        self._filtered_backups = filter_backups(self._backups, self._backup_filter)
        self.backups_table.set_data(BACKUP_COLUMNS, build_backup_rows(self._filtered_backups, self._preferences.number_style))
        self._sync_action_buttons()

    def _selected_report(self) -> ReportFileItem | None:
        idx = self.reports_table.currentIndex()
        row = idx.row() if idx.isValid() else -1
        return self._reports[row] if 0 <= row < len(self._reports) else None

    def _selected_backup(self) -> BackupFileItem | None:
        idx = self.backups_table.currentIndex()
        row = idx.row() if idx.isValid() else -1
        return self._filtered_backups[row] if 0 <= row < len(self._filtered_backups) else None

    def _sync_action_buttons(self, *_args: object) -> None:
        idle = not self.has_running_task()
        self.open_excel_btn.setEnabled(idle and self._selected_report() is not None)
        self.restore_btn.setEnabled(idle and self._selected_backup() is not None)
        self.cleanup_btn.setEnabled(idle)
        self.refresh_btn.setEnabled(idle)

    # ---------------------------------------------------------------- actions
    def _open_dir(self, folder: Path) -> bool:
        if not open_folder(folder):
            self._call_host("show_toast", t("error.open_folder_failed", path=str(folder)), "error")
            return False
        return True

    def open_selected_report(self) -> bool:
        item = self._selected_report()
        if item is None:
            return False
        ok = bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(item.path))))
        if not ok:
            self._call_host("show_toast", t("reports.open_excel_failed", path=str(item.path)), "error")
        return ok

    def open_reports_folder(self) -> bool:
        selected = self._selected_report()
        return self._open_dir(selected.path.parent if selected is not None else self._output_dir)

    def open_backups_folder(self) -> bool:
        return self._open_dir(self._backup_dir)

    def open_log_folder(self) -> bool:
        return self._open_dir(self._log_dir)

    def build_restore_confirm_box(self, item: BackupFileItem, destination: Path) -> tuple[QMessageBox, QPushButton]:
        return make_restore_confirm_box(self, item, destination)

    def build_cleanup_confirm_box(self, plan: CleanupPlan) -> tuple[QMessageBox, QPushButton]:
        return make_cleanup_confirm_box(self, plan, self._preferences.number_style)

    def _pick_restore_dest(self, item: BackupFileItem, override: Path | None) -> Path | None:
        if override is not None:
            return Path(override)
        if item.restore_target_hint is not None:
            return item.restore_target_hint
        picked, _ = QFileDialog.getSaveFileName(
            self, t("reports.restore.pick_dest"), item.source_name, restore_file_filter(item.source_ext),
        )
        return Path(picked) if picked else None

    def restore_selected_backup(self, destination_override: Path | None = None) -> bool:
        item = self._selected_backup()
        if item is None or self.has_running_task():
            return False
        ok, reason_key = verify_backup_integrity(item.path)
        if not ok:
            self._call_host("show_error", t(reason_key), t("reports.err.guidance"))
            return False
        destination = self._pick_restore_dest(item, destination_override)
        if destination is None:
            return False
        box, ok_btn = self.build_restore_confirm_box(item, destination)
        box.exec()
        if box.clickedButton() is not ok_btn:
            return False
        is_db = item.category == CATEGORY_DIRECTORY_DB
        self._runner.start(
            restore_backup, args=(item.path, destination),
            kwargs={"confirmed": True, "safety_backup_dir": self._backup_dir},
            use_com=False, initial_status=t("reports.restore.progress"),
            on_success=lambda res: self._on_restore_done(res, is_db),
        )
        return True

    def _on_restore_done(self, result: RestoreResult, is_db: bool) -> None:
        self._call_host("set_ready")
        shown = t("reports.source.directory_db") if is_db else result.destination_path.name
        self._call_host("show_toast", t("reports.restore.toast_ok", name=shown), "success")
        self.reload_data()
        if is_db:
            self.master_restored.emit()

    def cleanup_old_backups(self) -> bool:
        if self.has_running_task():
            return False
        plan = plan_backup_cleanup(self._backup_dir, self.retention_days())
        self._cleanup_plan = plan
        update_reports_kpi(self.kpi_strip, self._reports, self._backups, plan, self._preferences.number_style)
        if not plan.deletable:
            QMessageBox.information(self, t("reports.cleanup.none_title"), t("reports.cleanup.none_text", days=plan.effective_days))
            return False
        box, ok_btn = self.build_cleanup_confirm_box(plan)
        box.exec()
        if box.clickedButton() is not ok_btn:
            return False
        self._runner.start(
            execute_backup_cleanup, args=(plan,), kwargs={"confirmed": True},
            use_com=False, initial_status=t("reports.cleanup.progress"), on_success=self._on_cleanup_done,
        )
        return True

    def _on_cleanup_done(self, result: CleanupResult) -> None:
        self._call_host("set_ready")
        size_text = format_size(result.freed_bytes, self._preferences.number_style)
        self._call_host("show_toast", t("reports.cleanup.toast_ok", count=len(result.deleted_paths), size=size_text), "success")
        self.reload_data()

    # -------------------------------------------------------------------- API
    def has_running_task(self) -> bool:
        return self._busy or self._runner.is_running()

    def _on_running_changed(self, running: bool) -> None:
        self._busy = running
        self._sync_action_buttons()

    def apply_preferences(self, prefs: TablePreferences) -> None:
        style_changed = prefs.number_style != self._preferences.number_style
        self._preferences = prefs
        self.reports_table.apply_preferences(prefs)
        self.backups_table.apply_preferences(prefs)
        self._cleanup_plan = plan_backup_cleanup(self._backup_dir, self.retention_days())
        if style_changed:
            self._render_tables_and_kpi()
        else:
            update_reports_kpi(self.kpi_strip, self._reports, self._backups, self._cleanup_plan, prefs.number_style)

    def refresh_icons(self, _color: str) -> None:
        muted = active_palette().text_disabled
        self.reports_table.set_muted_color(muted)
        self.backups_table.set_muted_color(muted)

    def _call_host(self, method: str, *args: Any) -> None:
        fn = getattr(self._host, method, None)
        if callable(fn):
            fn(*args)

    def retranslate_ui(self, *_args: object) -> None:
        self.reports_title.setText(t("reports.section.reports"))
        self.backups_title.setText(t("reports.section.backups"))
        self.open_excel_btn.setText(t_button("reports.btn.open_excel"))
        self.open_report_folder_btn.setText(t_button("reports.btn.open_folder"))
        for code, key in BACKUP_FILTERS:
            self.filter_buttons[code].setText(t_button(key))
        self.restore_btn.setText(t_button("reports.btn.restore"))
        self.cleanup_btn.setText(t_button("reports.btn.cleanup"))
        self.open_backup_folder_btn.setText(t_button("reports.btn.open_backup_folder"))
        self.footer_note.setText(t("reports.footer.note"))
        self.refresh_btn.setText(t_button("reports.btn.refresh"))
        self.open_logs_btn.setText(t_button("reports.btn.open_logs"))
        self._render_tables_and_kpi()
