"""Tab 2 — Chấm công ``B_CC+OT`` (``WritePolicy.IN_PLACE_ATOMIC``).

- Thanh đầu trang ``TimesheetConfigBar`` (đổi file tự hủy phiên cũ A-10) + ``MissingRefBar`` xác nhận tường minh
  NV ngoài bảng lương khi đổi kỳ ``C2/C3`` (A-14).
- 2 tab con đồng bộ: (1) Đối chiếu bảng lương và (2) Lưới chấm công 31 ngày (hỗ trợ ``vni_preview`` A-29,
  chỉnh tay trực tiếp chặn Ca 2/3 vào ngày lễ/CN và cảnh báo Ca 4 vào ngày thường A-21).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QModelIndex
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QTabWidget, QVBoxLayout, QWidget

from gui.dialogs.holiday_manager_dialog import HolidayManagerDialog
from gui.dialogs.timesheet_options_dialog import TimesheetOptionsDialog
from gui.formatting import TablePreferences
from gui.i18n import i18n, t, t_button
from gui.theme import active_palette
from gui.views.timesheet_view_helpers import (
    KPI_SPECS,
    RECONCILE_COLUMNS,
    build_action_footer,
    build_grid_page,
    build_reconcile_page,
    build_reconcile_rows,
    confirm_timesheet_update,
    update_timesheet_kpi,
)
from gui.widgets.kpi_strip import KpiStrip
from gui.widgets.missing_ref_bar import MissingRefBar
from gui.widgets.timesheet_config_bar import TimesheetConfigBar
from gui.widgets.toast import open_folder
from gui.workers import TaskRunner
from workflows.timesheet_workflow import (
    FLAG_CA4_ON_WORKDAY,
    BccotOptions,
    BccotSession,
    TimesheetResult,
    analyze,
    apply_manual_edit,
    bulk_resolve_missing_ref,
    execute,
    preview_month_change,
    reload_session_holidays,
    resolve_missing_ref,
)


class TimesheetView(QWidget):
    """Màn hình nghiệp vụ Tab 2 — Chấm công B_CC+OT."""

    def __init__(self, host: Any, parent: QWidget | None = None, holidays_path: Path | None = None) -> None:
        super().__init__(parent)
        self._host, self._holidays_path = host, holidays_path
        self._options = BccotOptions()
        self._session: BccotSession | None = None
        self._only_diff, self._busy = False, False
        self._visible_row_indices: list[int] = []
        self._preferences = host.table_preferences() if hasattr(host, "table_preferences") else TablePreferences()
        self._runner = TaskRunner(host, self)
        self._runner.running_changed.connect(self._on_running_changed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 0)
        layout.setSpacing(8)

        self.config_bar = TimesheetConfigBar(self)
        self.config_bar.file_changed.connect(self._on_file_changed)
        self.config_bar.period_changed.connect(self._on_period_changed)
        self.config_bar.holidays_requested.connect(self.open_holiday_manager)
        self.config_bar.options_requested.connect(self.open_options_dialog)
        layout.addWidget(self.config_bar)

        self.kpi_strip = KpiStrip(KPI_SPECS, self)
        layout.addWidget(self.kpi_strip)

        self.warn_banner = QFrame(self)
        self.warn_banner.setObjectName("WarnBanner")
        wb = QHBoxLayout(self.warn_banner)
        wb.setContentsMargins(10, 6, 10, 6)
        self.warn_label = QLabel(self.warn_banner)
        self.warn_label.setWordWrap(True)
        wb.addWidget(self.warn_label, 1)
        self.warn_banner.hide()
        layout.addWidget(self.warn_banner)

        self.missing_ref_bar = MissingRefBar(self)
        self.missing_ref_bar.employee_resolved.connect(self._on_missing_ref_resolved)
        self.missing_ref_bar.bulk_resolved.connect(self._on_missing_ref_bulk_resolved)
        layout.addWidget(self.missing_ref_bar)

        self.tabs = QTabWidget(self)
        rec_page, self._filter_group, self.filter_all_btn, self.filter_diff_btn, self.jump_hint_label, \
            self.reconcile_table = build_reconcile_page(
                self, self._preferences, self._set_diff_filter, self._on_reconcile_double_clicked,
            )
        grid_page, self.grid_hint_label, self.grid_view = build_grid_page(
            self, self._preferences, self._on_grid_cell_edited,
        )
        self.tabs.addTab(rec_page, "")
        self.tabs.addTab(grid_page, "")
        layout.addWidget(self.tabs, 1)

        footer, self.summary_label, self.analyze_btn, self.execute_btn = build_action_footer(
            self, self.run_analyze, self.run_execute,
        )
        layout.addWidget(footer)

        if hasattr(host, "preferences_changed"):
            host.preferences_changed.connect(self.apply_preferences)
        i18n.language_changed.connect(self.retranslate_ui)
        self.retranslate_ui()
        self._refresh_view()

    # -------------------------------------------------------------------- API
    def has_running_task(self) -> bool: return self._busy or self._runner.is_running()
    def session(self) -> BccotSession | None: return self._session

    def invalidate_session(self) -> None:
        """A-10: Hủy phiên chấm công cũ khi đổi file hoặc sau khi ghi xong."""
        if self._session is None:
            self._sync_action_buttons()
            return
        self._session = None
        self._refresh_view()

    def set_file_path(self, path: Path) -> None:
        self.config_bar.set_file_path(path)
        self._on_file_changed(Path(path))

    def load_session(self, session: BccotSession) -> None:
        """Nạp phiên chấm công đã phân tích vào cả 2 bảng Preview (dùng sau Analyze & trong test)."""
        self._session, self._options = session, session.options
        self.config_bar.set_file_path(session.state.path)
        self.config_bar.set_period(session.target_year, session.target_month)
        self._refresh_view()

    def apply_preferences(self, prefs: TablePreferences) -> None:
        vni_changed = prefs.vni_preview != self._preferences.vni_preview
        self._preferences = prefs
        self.reconcile_table.apply_preferences(prefs)
        self.grid_view.apply_preferences(prefs)
        if vni_changed and self._session is not None:
            self._refresh_reconcile_table()
            self.missing_ref_bar.set_session(self._session, prefs.vni_preview)

    def refresh_icons(self, _color: str) -> None:
        self.reconcile_table.set_muted_color(active_palette().text_disabled)
        self.reconcile_table.viewport().update()
        self.grid_view.viewport().update()

    # ---------------------------------------------------------------- dialogs
    def open_holiday_manager(self) -> int:
        year, _month = self.config_bar.period()
        dialog = HolidayManagerDialog(initial_year=year, holidays_path=self._holidays_path, parent=self)
        res = dialog.exec()
        if dialog.was_modified and self._session is not None:
            try:
                self._session = reload_session_holidays(self._session)
                self._refresh_view()
                self._call_host("show_toast", t("timesheet_ui.toast.holidays_reloaded"), "info")
            except Exception as exc:  # noqa: BLE001
                self._call_host("show_error", str(exc), t("worker.err.calendar_guidance"))
        return res

    def open_options_dialog(self) -> int:
        dialog = TimesheetOptionsDialog(self._options, self)
        res = dialog.exec()
        if res == QDialog.DialogCode.Accepted:
            self._options = dialog.options()
            self.config_bar.set_options_summary(self._options)
            if self._session is not None:
                year, month = self.config_bar.period()
                self._session = preview_month_change(self._session, year, month, self._options)
                self._refresh_view()
                self._call_host("show_toast", t("timesheet_ui.toast.options_applied"), "info")
        return res

    # ------------------------------------------------------------ run workers
    def run_analyze(self) -> None:
        path = self.config_bar.file_path()
        if self.has_running_task() or path is None:
            return
        year, month = self.config_bar.period()
        self._runner.start(
            analyze, args=(path, year, month, self._options, self._holidays_path),
            use_com=True, initial_status=t("timesheet_ui.progress.analyzing"), on_success=self._on_analyze_done,
        )

    def _on_analyze_done(self, session: BccotSession) -> None:
        self.load_session(session)
        period = f"{session.target_month:02d}/{session.target_year}"
        self._call_host("set_status", t("timesheet_ui.status.analyzed", period=period, cells=len(session.plan.ops)))
        self._call_host("show_toast", t("timesheet_ui.toast.analyzed", count=len(session.state.employees)), "success")

    def run_execute(self) -> None:
        if self.has_running_task() or self._session is None or not self._session.can_execute()[0]:
            return
        if self._setting_bool("accounting.confirm_before_execute", True) and not confirm_timesheet_update(self, self._session):
            return
        session = self._session

        def _task(on_progress: Any) -> TimesheetResult:
            stage_map = {
                "backup": (20, t("timesheet_ui.progress.backup")),
                "write": (55, t("timesheet_ui.progress.write")),
                "verify": (85, t("timesheet_ui.progress.verify")),
            }
            return execute(session, confirmed=True,
                           on_stage=lambda s: on_progress(*stage_map.get(s, (None, t("status.working")))))

        self._runner.start(
            _task, use_com=True, pass_progress=True, indeterminate=False,
            initial_status=t("timesheet_ui.progress.backup"), on_success=self._on_execute_done,
        )

    def _on_execute_done(self, result: TimesheetResult) -> None:
        self._call_host("set_status", t("timesheet_ui.status.updated", cells=result.cells_written, backup=result.backup_path.name))
        self._call_host("show_toast", t("timesheet_ui.toast.updated", cells=result.cells_written, backup=result.backup_path.name), "success")
        self.invalidate_session()
        if self._setting_bool("accounting.auto_open_output", False):
            open_folder(result.target_path.parent)

    # --------------------------------------------------------------- events
    def _on_file_changed(self, path: object) -> None:
        if self._session is None:
            self._sync_action_buttons()
            return
        new_path = Path(str(path)) if path is not None else None
        if new_path is None or new_path != self._session.state.path:
            self.invalidate_session()

    def _on_period_changed(self, year: int, month: int) -> None:
        if self._session is None or self.has_running_task():
            return
        try:
            self._session = preview_month_change(self._session, year, month, self._options)
            self._refresh_view()
        except Exception as exc:  # noqa: BLE001
            self._call_host("show_error", str(exc), t("worker.err.calendar_guidance"))

    def _on_missing_ref_resolved(self, emp_index: int, action: str) -> None:
        if self._session is None or self.has_running_task():
            return
        try:
            self._session = resolve_missing_ref(self._session, emp_index, action or None)
            self._refresh_view()
        except Exception as exc:  # noqa: BLE001
            self._call_host("show_error", str(exc), t("worker.err.workflow_guidance"))

    def _on_missing_ref_bulk_resolved(self, action: str) -> None:
        if self._session is None or self.has_running_task():
            return
        try:
            self._session = bulk_resolve_missing_ref(self._session, action, confirmed=True)
            self._refresh_view()
        except Exception as exc:  # noqa: BLE001
            self._call_host("show_error", str(exc), t("worker.err.workflow_guidance"))

    def _on_grid_cell_edited(self, emp_index: int, ca: int, day: int, raw_value: Any) -> bool:
        if self._session is None or self.has_running_task():
            return False
        try:
            self._session = apply_manual_edit(self._session, emp_index, ca, day, raw_value)
        except Exception as exc:  # noqa: BLE001
            self._call_host("show_toast", str(exc), "warning")
            return False
        if ca == 4 and FLAG_CA4_ON_WORKDAY in self._session.flags.get((emp_index, 4), []) and str(raw_value or "").strip():
            self._call_host("show_toast", t("timesheet_ui.toast.ca4_on_workday", day=day, month=self._session.target_month), "warning")
        self._refresh_view()
        return True

    def _on_reconcile_double_clicked(self, index: QModelIndex) -> None:
        if index.isValid() and 0 <= index.row() < len(self._visible_row_indices):
            self.tabs.setCurrentIndex(1)
            self.grid_view.select_row(self._visible_row_indices[index.row()])

    def _set_diff_filter(self, only_diff: bool) -> None:
        self._only_diff = only_diff
        self._refresh_reconcile_table()

    # --------------------------------------------------------------- refresh
    def _refresh_view(self) -> None:
        self.config_bar.set_options_summary(self._options)
        self._refresh_reconcile_table()
        self.grid_view.set_session(self._session)
        self.missing_ref_bar.set_session(self._session, self._preferences.vni_preview)
        warn_text, footer_text = update_timesheet_kpi(self.kpi_strip, self._session)
        self.warn_banner.setVisible(bool(warn_text))
        if warn_text:
            self.warn_label.setText(warn_text)
        self.summary_label.setText(footer_text)
        self._sync_action_buttons()

    def _refresh_reconcile_table(self) -> None:
        rows, self._visible_row_indices = build_reconcile_rows(self._session, self._only_diff, self._preferences.vni_preview)
        self.reconcile_table.set_data(RECONCILE_COLUMNS, rows)

    def _sync_action_buttons(self) -> None:
        busy = self.has_running_task()
        self.analyze_btn.setEnabled((not busy) and self.config_bar.file_path() is not None)
        self.execute_btn.setEnabled((not busy) and self._session is not None and self._session.can_execute()[0])

    def _on_running_changed(self, running: bool) -> None:
        self._busy = running
        self.config_bar.set_busy(running)
        self.missing_ref_bar.set_busy(running)
        self._sync_action_buttons()

    def _setting_bool(self, key: str, default: bool) -> bool:
        getter = getattr(self._host, "current_settings_values", None)
        values = getter() if callable(getter) else None
        return bool(values[key]) if isinstance(values, dict) and key in values else default

    def _call_host(self, method: str, *args: Any) -> None:
        if callable(func := getattr(self._host, method, None)):
            func(*args)

    def retranslate_ui(self) -> None:
        for idx, key in ((0, "timesheet_ui.tab.reconcile"), (1, "timesheet_ui.tab.grid")):
            self.tabs.setTabText(idx, t_button(key))
        self.filter_all_btn.setText(t_button("bank.filter.all"))
        self.filter_diff_btn.setText(t_button("timesheet_ui.filter.diff_only"))
        self.jump_hint_label.setText(t("timesheet_ui.hint.double_click"))
        self.grid_hint_label.setText(t("timesheet_ui.hint.grid_edit"))
        self.analyze_btn.setText(t_button("bank.btn.analyze"))
        self.execute_btn.setText(t_button("timesheet_ui.btn.update"))
        self._refresh_view()
